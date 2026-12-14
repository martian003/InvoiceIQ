"""Recover explicitly labeled trading parties and multi-line addresses."""

import re
from collections import defaultdict

from invoiceiq.extraction.models import Box, Line

from .aliases import FIELD_ALIASES, PARTY_ALIASES
from .candidates import evidence, match_label
from .models import Evidence
from .normalize import clean, identifier

_EMAIL = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)
_PHONE = re.compile(
    r"(?i)^(?:phone|tel(?:ephone)?|mobile|contact no)\s*[:.]?\s*(\+?[\d(). -]{7,})$"
)
_TAX = re.compile(
    r"(?i)^(?:GSTIN|VAT (?:no\.?|number|id)|tax (?:id|number|no\.?))\s*[:#]?\s*(.+)$"
)
_TAX_SHAPE = re.compile(r"^(?:\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]{3}|DEMO-[VC]-\d+)$")
_STOP = re.compile(
    r"(?i)^(?:document|invoice details|metadata|payment|ship to|bill to|tax[- ](?:inclusive|exclusive)|"
    r"(?:INR|USD|EUR|GBP)\b|items continue|description\b|item\b|qty\b|subtotal\b|total\b)"
)


def party_candidates(
    rows: list[list[Line]], page_width: float
) -> dict[str, list[Evidence]]:
    """Use heading columns and boundaries to separate vendor, billing and shipping evidence."""
    output = defaultdict(list)
    for index, row in enumerate(rows):
        anchors = [
            (line, matched)
            for line in row
            if (matched := match_label(line.raw_text, PARTY_ALIASES)) is not None
        ]
        for anchor, matched in anchors:
            region: list[Line] = []
            if matched.rest:
                region.append(anchor.model_copy(update={"raw_text": matched.rest}))
            # Headings in adjacent columns delimit the vertically related block.
            right = min(
                (
                    line.box.left
                    for line in row
                    if anchor.box and line.box and line.box.left > anchor.box.left + 10
                ),
                default=anchor.box.left + page_width * 0.43
                if anchor.box
                else page_width,
            )
            left = anchor.box.left - 14 if anchor.box else 0
            y = anchor.box.top if anchor.box else 0
            for following in rows[index + 1 : index + 8]:
                same = [
                    line
                    for line in following
                    if not anchor.box
                    or not line.box
                    or (left <= line.box.left < right - 5 and line.box.top - y < 125)
                ]
                if not same:
                    if region:
                        break
                    continue
                text = clean(same[0].raw_text)
                if (
                    _STOP.match(text)
                    or match_label(text, PARTY_ALIASES, fuzzy=False)
                    or (
                        not _TAX.fullmatch(text)
                        and match_label(text, FIELD_ALIASES, fuzzy=False)
                    )
                ):
                    break
                region.extend(same[:2])
            _collect(output, matched.key, matched.alias, region)
    return output


def _collect(output: dict, party: str, label: str, region: list[Line]) -> None:
    addresses = []
    has_name = False
    for line in region:
        raw = clean(line.raw_text)
        if matched := _EMAIL.search(raw):
            if party == "vendor":
                output["vendor_email"].append(
                    evidence(
                        line, matched.group(), 94, raw=matched.group(), label=label
                    )
                )
            continue
        if matched := _PHONE.fullmatch(raw):
            if party == "vendor":
                output["vendor_phone"].append(
                    evidence(line, matched[1].strip(), 94, raw=matched[1], label=label)
                )
            continue
        tax = _TAX.fullmatch(raw)
        if tax or _TAX_SHAPE.fullmatch(raw):
            tax_id = identifier(tax[1] if tax else raw)
            if tax_id and party in {"vendor", "customer"}:
                output[f"{party}_tax_id"].append(
                    evidence(line, tax_id, 94, label=label)
                )
            continue
        street_like = bool(
            re.match(r"^\d+[A-Za-z]?\s", raw)
            or re.search(r"(?i)\b(?:street|avenue|road|lane)\b", raw)
        )
        if party in {"vendor", "customer"} and not has_name and not street_like:
            output[f"{party}_name"].append(evidence(line, raw, 91, label=label))
            has_name = True
        else:
            addresses.append(line)
            if len(addresses) >= 5:
                break
    if not addresses:
        return
    text = "\n".join(clean(line.raw_text) for line in addresses)
    boxes = [line.box for line in addresses if line.box is not None]
    group = addresses[0].model_copy(
        update={
            "box": Box.enclosing(boxes) if boxes else None,
            "confidence": None if len(addresses) > 1 else addresses[0].confidence,
        }
    )
    result = evidence(group, text, 89, raw=text, label=label)
    if party in {"vendor", "customer"}:
        output[f"{party}_address"].append(result)
    if party in {"billing", "customer"}:
        output["billing_address"].append(result)
    if party == "shipping":
        output["shipping_address"].append(result)
