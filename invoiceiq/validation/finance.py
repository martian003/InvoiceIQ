"""Decimal reconciliation for displayed amounts and explicitly selected pricing conventions."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from invoiceiq.validation.models import CheckContext, Finding, Outcome, Severity

ZERO = Decimal(0)
HUNDRED = Decimal(100)
MINOR_UNITS = dict.fromkeys(("JPY", "KRW", "CLP", "VND"), 0) | dict.fromkeys(
    ("KWD", "BHD", "OMR", "JOD", "TND"), 3
)


def decimal_value(value: object) -> Decimal | None:
    """Read an extracted Decimal or a precision-preserving serialized value."""
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def amount(context: CheckContext, key: str) -> Decimal | None:
    """Return the stated amount, or zero only where the selected policy permits it."""
    field = context.field(key)
    value = decimal_value(field.value)
    base = key.rsplit(".", 1)[-1] if key.startswith("items.") else key
    allowed = f"line_{base}" if key.startswith("items.") else key
    if value is None and field.source is None and allowed in context.policy.absent_zero:
        return ZERO
    return value


def _precision(context: CheckContext) -> Decimal:
    places = MINOR_UNITS.get(context.field("currency").value, 2)
    return Decimal(1).scaleb(-places)


def compare(
    context: CheckContext,
    key: str,
    name: str,
    field: str,
    expected: Decimal | None,
    *,
    category: str = "financial",
    critical: bool = False,
    optional: bool = False,
) -> Finding:
    """Compare displayed and calculated amounts under the configured tolerance."""
    observed = amount(context, field)
    severity = Severity.CRITICAL if critical else Severity.ERROR
    if observed is None and optional and context.field(field).source is None:
        return context.result(
            key,
            name,
            category,
            field,
            Outcome.NOT_APPLICABLE,
            Severity.INFORMATION,
            "The invoice does not state this optional amount.",
            "No action.",
        )
    if expected is None or observed is None:
        return context.result(
            key,
            name,
            category,
            field,
            Outcome.UNABLE,
            Severity.WARNING,
            "The amount or one of the calculation inputs is unavailable.",
            "Check the source and supply the missing value or accounting convention.",
            observed=observed,
            expected=expected,
        )
    try:
        expected = expected.quantize(_precision(context), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return context.result(
            key,
            name,
            category,
            field,
            Outcome.UNABLE,
            Severity.ERROR,
            "The calculated amount exceeds supported Decimal precision.",
            "Verify the magnitude of the input amounts.",
            observed=observed,
        )
    delta = observed - expected
    tolerance = max(context.policy.rounding, _precision(context) / 2)
    if abs(delta) > tolerance:
        return context.result(
            key,
            name,
            category,
            field,
            Outcome.FAILED,
            severity,
            "The displayed amount differs from the calculated amount.",
            "Compare the source amounts and correct any extraction errors.",
            observed=observed,
            expected=expected,
            difference=delta,
        )
    return context.result(
        key,
        name,
        category,
        field,
        Outcome.PASSED,
        Severity.INFORMATION,
        "The displayed amount agrees with the calculation within tolerance.",
        "No action.",
        observed=observed,
        expected=expected,
        difference=delta,
    )


def _difference(base: Decimal | None, *adjustments: Decimal | None) -> Decimal | None:
    if base is None or any(value is None for value in adjustments):
        return None
    return base - sum(adjustments, ZERO)


def _discount(
    context: CheckContext, key: str, base: Decimal | None
) -> tuple[Decimal | None, Finding | None]:
    fixed = amount(context, key)
    rate = amount(context, f"{key}_rate")
    if rate is None or base is None:
        return fixed, None
    calculated = base * rate / HUNDRED if ZERO <= rate <= HUNDRED else None
    if fixed is None:
        return calculated, None
    return fixed, compare(
        context, "discount_amount", "Discount amount", key, calculated
    )


def line_reconciliation(context: CheckContext) -> list[Finding]:
    """Check quantity × unit price, discounts, rates and totals for each available item."""
    findings = []
    for index, _ in enumerate(context.invoice.items):
        prefix = f"items.{index}."
        quantity, price = (
            amount(context, prefix + key) for key in ("quantity", "unit_price")
        )
        base = quantity * price if quantity is not None and price is not None else None
        if context.field(prefix + "extended_price").value is not None:
            findings.append(
                compare(
                    context,
                    "line_extension",
                    "Quantity × unit price",
                    prefix + "extended_price",
                    base,
                )
            )
        discount, discount_check = _discount(context, prefix + "discount", base)
        if discount_check:
            findings.append(discount_check)
        net = _difference(base, discount)
        rate = amount(context, prefix + "tax_rate")
        tax = amount(context, prefix + "tax_amount")
        inclusive = context.policy.pricing
        computed_tax = None
        if net is not None and rate is not None and rate >= ZERO:
            if inclusive is False:
                computed_tax = net * rate / HUNDRED
            elif inclusive is True:
                computed_tax = net - net / (1 + rate / HUNDRED)
            elif rate == ZERO:
                computed_tax = ZERO
        if rate is not None or tax is not None:
            findings.append(
                compare(
                    context,
                    "line_tax",
                    "Line tax",
                    prefix + "tax_amount",
                    computed_tax,
                    category="tax",
                )
            )
        gross = net if inclusive is True or tax == ZERO else None
        if inclusive is False and net is not None and tax is not None:
            gross = net + tax
        net_total = (
            _difference(net, tax)
            if inclusive is True
            else net
            if inclusive is False or tax == ZERO
            else None
        )
        expected = (
            gross
            if context.policy.line_totals_include_tax
            else (
                net_total
                if context.policy.line_totals_include_tax is False or tax == ZERO
                else None
            )
        )
        findings.append(
            compare(context, "line_total", "Line total", prefix + "total", expected)
        )
    return findings


def _line_sum(context: CheckContext, key: str) -> Decimal | None:
    if not context.invoice.items:
        return None
    values = [
        amount(context, f"items.{index}.{key}")
        for index in range(len(context.invoice.items))
    ]
    return sum(values, ZERO) if None not in values else None


def invoice_reconciliation(context: CheckContext) -> list[Finding]:
    """Reconcile line rollups, taxable base, invoice gross total and the outstanding balance."""
    findings = []
    total_lines, tax_lines = (
        _line_sum(context, "total"),
        _line_sum(context, "tax_amount"),
    )
    line_subtotal = (
        _difference(total_lines, tax_lines)
        if context.policy.line_totals_include_tax
        else total_lines
        if context.policy.line_totals_include_tax is False or tax_lines == ZERO
        else None
    )
    if context.invoice.items:
        findings.append(
            compare(
                context,
                "item_subtotal",
                "Line-item subtotal",
                "subtotal",
                line_subtotal,
            )
        )
    if context.field("sum_line_amounts").value is not None:
        findings.append(
            compare(
                context,
                "sum_line_amounts",
                "Sum of line amounts",
                "sum_line_amounts",
                total_lines,
            )
        )
    subtotal, tax, shipping, charges = (
        amount(context, key)
        for key in ("subtotal", "total_tax", "shipping", "additional_charges")
    )
    discount_base = subtotal
    if context.policy.discount_basis == "gross":
        discount_base = None if subtotal is None or tax is None else subtotal + tax
    discount, discount_check = _discount(context, "discount", discount_base)
    if discount_check:
        findings.append(discount_check)
    taxable = subtotal
    if context.policy.discount_before_tax is True:
        taxable = _difference(taxable, discount)
    elif context.policy.discount_before_tax is None and discount != ZERO:
        taxable = None
    for key in context.policy.taxable_charges:
        charges_value = amount(context, key)
        taxable = (
            taxable + charges_value
            if taxable is not None and charges_value is not None
            else None
        )
    if context.field("taxable_amount").value is not None:
        findings.append(
            compare(
                context,
                "taxable_base",
                "Taxable base",
                "taxable_amount",
                taxable,
                category="tax",
            )
        )
    if context.invoice.items:
        line_tax_expected = (
            tax_lines
            if context.policy.discount_before_tax is False or discount == ZERO
            else None
        )
        if context.policy.taxable_charges:
            line_tax_expected = None
        findings.append(
            compare(
                context,
                "tax_rollup",
                "Sum of line taxes",
                "total_tax",
                line_tax_expected,
                category="tax",
            )
        )
    calculated = None
    if None not in (subtotal, tax, shipping, charges, discount):
        calculated = subtotal + tax + shipping + charges - discount
    findings.append(
        compare(
            context,
            "grand_total",
            "Grand total",
            "grand_total",
            calculated,
            critical=True,
        )
    )
    if (
        context.field("amount_due").value is not None
        or context.field("amount_paid").value is not None
    ):
        paid, grand = amount(context, "amount_paid"), amount(context, "grand_total")
        findings.append(
            compare(
                context,
                "balance",
                "Outstanding balance",
                "amount_due",
                _difference(grand, paid),
            )
        )
    return findings
