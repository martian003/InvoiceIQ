"""Compose configurable validation checks for single or batch review."""

from collections.abc import Callable, Iterable, Iterator

from invoiceiq.validation.finance import invoice_reconciliation, line_reconciliation
from invoiceiq.validation.models import (
    CheckContext,
    Finding,
    Outcome,
    Severity,
    ValidationReport,
)
from invoiceiq.validation.rules import (
    currencies,
    dates,
    extraction_quality,
    line_structure,
    required_fields,
    taxes,
)

Rule = Callable[[CheckContext], list[Finding]]
RULES: dict[str, Rule] = {
    "required": required_fields,
    "date": dates,
    "currency": currencies,
    "line_structure": line_structure,
    "line_finance": line_reconciliation,
    "invoice_finance": invoice_reconciliation,
    "tax": taxes,
    "quality": extraction_quality,
}


def validate(
    context: CheckContext, registry: dict[str, Rule] | None = None
) -> ValidationReport:
    """Validate evidence without changing the invoice."""
    configured = RULES if registry is None else registry
    findings = []
    currency_findings = currencies(context)
    mixed = any(result.rule_id == "mixed_currency" for result in currency_findings)
    for name, rule in configured.items():
        if mixed and name in {"line_finance", "invoice_finance", "tax"}:
            findings.append(
                context.result(
                    "currency_reconciliation",
                    "Currency reconciliation",
                    name,
                    None,
                    Outcome.UNABLE,
                    Severity.ERROR,
                    "Conflicting currencies prevent reconciliation.",
                    "Review currency evidence before calculating totals.",
                )
            )
        else:
            findings.extend(currency_findings if rule is currencies else rule(context))
    return ValidationReport(findings=findings, policy=context.policy)


def validate_batch(
    contexts: Iterable[CheckContext], registry: dict[str, Rule] | None = None
) -> Iterator[ValidationReport]:
    """Yield one independently evaluated report per input."""
    for context in contexts:
        yield validate(context, registry)
