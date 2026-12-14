"""Required fields, taxes, dates, currency and extraction evidence checks."""

import re
from datetime import date, timedelta
from decimal import Decimal

from invoiceiq.semantic.models import FieldStatus
from invoiceiq.semantic.normalize import currency, invoice_date
from invoiceiq.validation.finance import HUNDRED, ZERO, amount, compare
from invoiceiq.validation.models import CheckContext, Finding, Outcome, Severity

_TAXES = ("cgst", "sgst", "igst", "gst", "vat")
_GSTIN = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][A-Z0-9]{3}")


def required_fields(context: CheckContext) -> list[Finding]:
    """Apply configurable requirements without treating unknown absence as original absence."""
    policy = context.policy
    keys = list(policy.required)
    switches = {
        "customer_name": policy.require_customer,
        "subtotal": policy.require_subtotal,
        "total_tax": policy.require_tax,
        "vendor_tax_id": policy.require_vendor_tax_id,
        "items": policy.require_items,
    }
    keys.extend(key for key, enabled in switches.items() if enabled and key not in keys)
    results = []
    for key in keys:
        field = context.field(key)
        present = (
            bool(context.invoice.items)
            if key == "items"
            else field.value is not None and bool(str(field.value).strip())
        )
        ambiguous = field.status == FieldStatus.AMBIGUOUS
        cause = (
            "ambiguous_extraction"
            if ambiguous
            else "missing_from_document"
            if key in context.absent_confirmed
            else "missing_from_extraction"
            if key in context.extraction_missing
            else "unavailable"
            if context.document_failed
            else "unknown"
        )
        severity = (
            Severity.CRITICAL
            if key in {"invoice_number", "currency", "grand_total"}
            else Severity.ERROR
        )
        name = key.replace("_", " ").title()
        results.append(
            context.result(
                f"required_{key}",
                f"Required {name.lower()}",
                "required",
                key,
                Outcome.PASSED if present and not ambiguous else Outcome.FAILED,
                Severity.INFORMATION if present and not ambiguous else severity,
                "Required value is available."
                if present and not ambiguous
                else f"{name} is unresolved.",
                "No action."
                if present and not ambiguous
                else "Inspect the source and enter or confirm the value.",
                observed=field.value,
                cause=None if present and not ambiguous else cause,
            )
        )
    return results


def _date(value) -> date | None:
    if isinstance(value, date):
        return value
    return invoice_date(str(value))[0] if value else None


def dates(context: CheckContext) -> list[Finding]:
    """Check calendar evidence, chronology, payment terms and future dates."""
    results = []
    values = {}
    for key in ("invoice_date", "due_date"):
        field = context.field(key)
        value = _date(field.value)
        values[key] = value
        if value is not None:
            status, severity, reason = (
                Outcome.PASSED,
                Severity.INFORMATION,
                "A calendar date is available.",
            )
        elif field.status == FieldStatus.AMBIGUOUS:
            status, severity, reason = (
                Outcome.UNABLE,
                Severity.WARNING,
                "The date format or selected value is ambiguous.",
            )
        elif field.value or field.source:
            status, severity, reason = (
                Outcome.FAILED,
                Severity.ERROR,
                "The date could not be interpreted as a valid calendar date.",
            )
        else:
            status, severity, reason = (
                Outcome.UNABLE,
                Severity.INFORMATION,
                "No date evidence was available.",
            )
        results.append(
            context.result(
                key + "_format",
                "Calendar date",
                "date",
                key,
                status,
                severity,
                reason,
                "Verify the date in the source."
                if status != Outcome.PASSED
                else "No action.",
                observed=field.value,
            )
        )
    start, end = values.values()
    if start and start > context.policy.as_of + timedelta(
        days=context.policy.future_days
    ):
        results.append(
            context.result(
                "future_invoice",
                "Future invoice date",
                "date",
                "invoice_date",
                Outcome.WARNING,
                Severity.WARNING,
                "Issue date is beyond the configured grace period.",
                "Verify issue date.",
                observed=start,
                expected=context.policy.as_of,
            )
        )
    if start and end:
        valid = end >= start
        results.append(
            context.result(
                "date_order",
                "Date order",
                "date",
                "due_date",
                Outcome.PASSED if valid else Outcome.FAILED,
                Severity.INFORMATION if valid else Severity.ERROR,
                "Due date is on or after issue."
                if valid
                else "Due date precedes the issue date.",
                "No action." if valid else "Check issue and due dates.",
                observed=end,
                expected=start,
            )
        )
        terms = str(context.field("payment_terms").value or "")
        match = re.fullmatch(
            r"(?i)(?:net\s*|within\s+)?(\d{1,3})(?:\s+days)?", terms.strip()
        )
        days = (
            int(match[1]) if match else 0 if terms.lower() == "due on receipt" else None
        )
        if days is not None:
            try:
                expected = start + timedelta(days=days)
            except OverflowError:
                expected = None
            if expected and expected != end:
                results.append(
                    context.result(
                        "payment_terms",
                        "Payment terms",
                        "date",
                        "due_date",
                        Outcome.WARNING,
                        Severity.WARNING,
                        "Due date differs from the stated terms.",
                        "Verify any business-day or contract convention.",
                        observed=end,
                        expected=expected,
                    )
                )
    else:
        results.append(
            context.result(
                "date_order",
                "Date order",
                "date",
                "due_date",
                Outcome.UNABLE,
                Severity.INFORMATION,
                "Both dates are needed for chronology.",
                "Check available date evidence.",
            )
        )
    return results


def currencies(context: CheckContext) -> list[Finding]:
    """Check explicit currency evidence without converting or combining currencies."""
    field = context.field("currency")
    value = field.value
    alternatives = {
        candidate.value for candidate in field.alternatives if candidate.value
    }
    valid = value in context.policy.accepted_currencies
    conflict = field.status == FieldStatus.AMBIGUOUS or bool(
        value and alternatives - {value} and "currency" not in context.confirmed_fields
    )
    status = (
        Outcome.FAILED
        if conflict or (value and not valid)
        else Outcome.PASSED
        if valid
        else Outcome.UNABLE
    )
    findings = [
        context.result(
            "currency",
            "Currency code",
            "currency",
            "currency",
            status,
            Severity.INFORMATION if status == Outcome.PASSED else Severity.ERROR,
            "Currency is supported."
            if status == Outcome.PASSED
            else "Currency indicators conflict."
            if conflict
            else "Currency is missing or unsupported.",
            "No action."
            if status == Outcome.PASSED
            else "Confirm the currency from the source.",
            observed=value,
        )
    ]
    observed_codes = {str(value)} if value else set()
    if conflict:
        observed_codes.update(str(item) for item in alternatives)
    for name in (
        "subtotal",
        "total_tax",
        "grand_total",
        "discount",
        "shipping",
        "additional_charges",
        "amount_paid",
        "amount_due",
    ):
        part = context.field(name)
        if (
            part.source
            and name not in context.confirmed_fields
            and (code := currency(part.source.raw)[0])
        ):
            observed_codes.add(code)
    for index, item in enumerate(context.invoice.items):
        explicit = (
            {str(item.fields["currency"].value)}
            if item.fields.get("currency") and item.fields["currency"].value
            else set()
        )
        for name in ("unit_price", "tax_amount", "total", "discount"):
            evidence = item.fields.get(name)
            if (
                evidence
                and evidence.source
                and (code := currency(evidence.source.raw)[0])
            ):
                explicit.add(code)
        observed_codes.update(explicit)
        if len(explicit | ({str(value)} if value else set())) > 1:
            findings.append(
                context.result(
                    "mixed_currency",
                    "Mixed currency line item",
                    "currency",
                    f"items.{index}.currency",
                    Outcome.FAILED,
                    Severity.CRITICAL,
                    "Line-item currency differs from the invoice currency.",
                    "Confirm currency before aggregating any amounts.",
                    observed=", ".join(sorted(explicit)),
                    expected=value,
                )
            )
    if len(observed_codes) > 1 and not any(
        issue.rule_id == "mixed_currency" for issue in findings
    ):
        findings.append(
            context.result(
                "mixed_currency",
                "Mixed currency amounts",
                "currency",
                "currency",
                Outcome.FAILED,
                Severity.CRITICAL,
                "Amounts contain conflicting explicit currency indicators.",
                "Resolve each currency before calculating invoice totals.",
                observed=", ".join(sorted(observed_codes)),
                expected=value,
            )
        )
    return findings


def taxes(context: CheckContext) -> list[Finding]:
    """Check visible tax components, exempt status and GSTIN structure."""
    findings = []
    amounts = {
        key: amount(context, key)
        for key in _TAXES
        if context.field(key).value is not None
    }
    if amounts:
        if (
            "gst" in amounts
            and amounts.keys() & {"cgst", "sgst", "igst"}
            or any(
                context.field(key).source is not None
                and context.field(key).value is None
                for key in _TAXES
            )
        ):
            expected = None
        else:
            expected = sum(
                (value for value in amounts.values() if value is not None), ZERO
            )
        findings.append(
            compare(
                context,
                "tax_components",
                "Tax component sum",
                "total_tax",
                expected,
                category="tax",
            )
        )
    for key in (*_TAXES, "total_tax"):
        rate = amount(context, f"{key}_rate")
        taxable = amount(context, f"{key}_base")
        if taxable is None:
            taxable = amount(context, "taxable_amount")
        if rate is not None:
            expected = (
                taxable * rate / HUNDRED
                if taxable is not None and rate >= ZERO
                else None
            )
            findings.append(
                compare(
                    context,
                    "tax_base_rate",
                    "Taxable amount × rate",
                    key,
                    expected,
                    category="tax",
                )
            )
    if "tax exempt" in str(context.field("invoice_type").value or "").lower().replace(
        "-", " "
    ):
        findings.append(
            compare(
                context,
                "tax_exemption",
                "Tax exempt total",
                "total_tax",
                ZERO,
                category="tax",
            )
        )
    for key in ("vendor_tax_id", "customer_tax_id"):
        field = context.field(key)
        gst_context = (
            field.source
            and "gstin" in (field.source.source_text or field.source.raw).casefold()
        ) or (
            key == "vendor_tax_id"
            and context.policy.require_vendor_tax_id
            and context.field("currency").value == "INR"
        )
        if gst_context and field.value:
            valid = bool(_GSTIN.fullmatch(str(field.value).strip().upper()))
            findings.append(
                context.result(
                    "gstin_structure",
                    "GSTIN structure",
                    "tax",
                    key,
                    Outcome.PASSED if valid else Outcome.FAILED,
                    Severity.INFORMATION if valid else Severity.ERROR,
                    "The identifier matches the supported GSTIN pattern."
                    if valid
                    else "The identifier does not match the supported GSTIN pattern.",
                    "Check the source identifier." if not valid else "No action.",
                    observed=field.value,
                )
            )
    return findings


def extraction_quality(context: CheckContext) -> list[Finding]:
    """Surface uncertainty without producing a probability of correctness."""
    findings = []
    fields = dict(context.invoice.fields)
    fields.update(
        {
            f"items.{index}.{key}": field
            for index, item in enumerate(context.invoice.items)
            for key, field in item.fields.items()
        }
    )
    for key, field in fields.items():
        warnings = field.warnings
        confidence = field.source.ocr_confidence if field.source else None
        if (
            field.status
            in {
                FieldStatus.LOW_CONFIDENCE,
                FieldStatus.REQUIRES_REVIEW,
                FieldStatus.AMBIGUOUS,
            }
            or warnings
            or confidence is not None
            and confidence < 0.55
        ):
            findings.append(
                context.result(
                    "extraction_evidence",
                    "Extraction evidence",
                    "quality",
                    key,
                    Outcome.WARNING,
                    Severity.WARNING,
                    " ".join(warnings)
                    if warnings
                    else field.status.value.replace("_", " ").capitalize() + ".",
                    "Inspect the original source.",
                    observed=field.value,
                )
            )
    if not context.invoice.items or any(
        not (item.fields.get("description") and item.fields["description"].value)
        or not (item.fields.get("total") and item.fields["total"].value)
        for item in context.invoice.items
    ):
        findings.append(
            context.result(
                "incomplete_items",
                "Line-item coverage",
                "quality",
                None,
                Outcome.WARNING,
                Severity.WARNING,
                "Line items may be incomplete or unavailable.",
                "Compare the item rows with the invoice.",
            )
        )
    if context.partial or context.document_failed:
        findings.append(
            context.result(
                "partial_processing",
                "Document processing",
                "quality",
                None,
                Outcome.UNABLE,
                Severity.CRITICAL if context.document_failed else Severity.WARNING,
                "Some source content could not be processed.",
                "Check the processing diagnostics.",
            )
        )
    return findings


def line_structure(context: CheckContext) -> list[Finding]:
    """Check line quantity, discounts and rates under the credit-note sign policy."""
    credit = "credit note" in str(
        context.field("invoice_type").value or ""
    ).lower().replace("-", " ")
    findings = []
    for index, _ in enumerate(context.invoice.items):
        for key in ("quantity", "unit_price", "discount", "discount_rate", "tax_rate"):
            path = f"items.{index}.{key}"
            value = amount(context, path)
            if value is None:
                continue
            if (value < Decimal(0) and (not credit or key.endswith("rate"))) or (
                key.endswith("rate") and value > HUNDRED
            ):
                findings.append(
                    context.result(
                        "line_value",
                        "Line item bounds",
                        "item",
                        path,
                        Outcome.FAILED,
                        Severity.ERROR,
                        "The value is outside the configured line convention.",
                        "Verify the value and invoice type.",
                        observed=value,
                    )
                )
    return findings
