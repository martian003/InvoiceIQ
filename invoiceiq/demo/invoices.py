"""Build fictional invoices with internally reconciled monetary amounts."""

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from random import Random

from faker import Faker

from invoiceiq.core.models import (
    Address,
    Currency,
    Discount,
    Invoice,
    InvoiceMetadata,
    LineItem,
    Party,
    Payment,
    Tax,
)

CATEGORIES = (
    "indian_gst",
    "international_commercial",
    "service",
    "product_purchase",
    "wholesale",
    "retail_receipt",
    "tax_exempt",
    "discounted",
    "multi_page",
)
CURRENCIES = ("INR", "USD", "EUR", "GBP")
PRODUCTS = (
    "Archive box",
    "Desk organizer",
    "Packing rolls",
    "Label cartridges",
    "Cable tray",
)
SERVICES = (
    "Data preparation",
    "Equipment inspection",
    "Catalog updates",
    "Support hours",
)


def money(value: Decimal) -> Decimal:
    """Round a monetary value to cents using half-up rounding."""
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def invoice_currency(index: int, category: str) -> str:
    """Vary currency within each layout while keeping domestic GST invoices in INR."""
    return "INR" if category == "indian_gst" else CURRENCIES[(index + index // 8) % 4]


def make_invoice(index: int, rng: Random, fake: Faker, category: str) -> Invoice:
    """Create populated invoice fields using synthetic entities and a fixed date range."""
    currency = invoice_currency(index, category)
    inclusive = category == "retail_receipt" or index % 7 == 0
    if category == "tax_exempt" or currency == "USD":
        components = []
    elif currency == "INR":
        gst = Decimal(rng.choice([5, 12, 18]))
        components = {
            0: [("CGST", gst / 2), ("SGST", gst / 2)],
            1: [("IGST", gst)],
            2: [("GST", gst)],
        }[index % 3]
    else:
        components = [("VAT", Decimal(rng.choice([5, 10, 20])))]
    rate = sum((rate for _, rate in components), Decimal(0))
    subtotal = Decimal("0.00")
    taxes = [
        Tax(name=name, rate=rate, amount=Decimal("0.00")) for name, rate in components
    ]
    invoice_lines = []
    count = rng.randint(28, 43) if category == "multi_page" else rng.randint(1, 12)
    descriptions = SERVICES if category == "service" else PRODUCTS
    for line in range(count):
        quantity = Decimal(
            rng.randint(12, 95) if category == "wholesale" else rng.randint(1, 15)
        )
        price = Decimal(rng.randint(250, 58000)) / 100
        line_discount = (
            money(quantity * price * Decimal("0.05"))
            if (index + line) % 4 == 0
            else money(Decimal(0))
        )
        discounted = money(quantity * price - line_discount)
        base = money(discounted / (1 + rate / 100)) if inclusive else discounted
        line_tax = money(discounted - base if inclusive else base * rate / 100)
        allocated = Decimal("0.00")
        for position, tax in enumerate(taxes):
            share = (
                line_tax - allocated
                if position == len(taxes) - 1
                else money(line_tax * tax.rate / rate)
            )
            allocated += share
            tax.amount += share
        invoice_lines.append(
            LineItem(
                description=rng.choice(descriptions),
                sku=f"IQ-{index % 20:02d}-{line + 1:03d}",
                quantity=quantity,
                unit_price=money(price),
                discount=Discount(amount=line_discount),
                tax_rate=rate,
                tax_amount=line_tax,
                total=money(base + line_tax),
            )
        )
        subtotal += base

    invoice_date = date(2024, 1, 1) + timedelta(days=rng.randrange(730))
    term_days = rng.choice([0, 15, 30, 45, 60])
    if category == "retail_receipt":
        term_days = 0
    country = {
        "INR": "India",
        "USD": "United States",
        "EUR": "Ireland",
        "GBP": "United Kingdom",
    }[currency]
    vendor = Party(
        name=f"Synthetic {fake.color_name()} Supply {index + 1:02d}",
        address=Address(
            street=f"{rng.randrange(10, 999)} Sample Avenue",
            city="Demo City",
            country=country,
        ),
        tax_id=f"DEMO-V-{index + 1:04d}" if components else None,
    )
    billing = Address(
        street=f"{rng.randrange(10, 999)} Example Road",
        city="Sample Town",
        country=country,
    )
    shipping_address = Address(
        street=f"{rng.randrange(10, 999)} Test Lane",
        city="Sample Town",
        country=country,
    )
    total_tax = sum((line.tax_amount for line in invoice_lines), Decimal("0.00"))
    discount = (
        money(subtotal * Decimal("0.04"))
        if category == "discounted" or index % 6 == 0
        else Decimal("0.00")
    )
    shipping = (
        Decimal(rng.randrange(100, 4000)) / 100 if index % 3 == 0 else Decimal("0.00")
    )
    for tax in taxes:
        tax.taxable_base = subtotal
    return Invoice(
        metadata=InvoiceMetadata(
            number=f"IQ-{index + 1:05d}",
            invoice_date=invoice_date,
            due_date=invoice_date + timedelta(days=term_days),
            purchase_order=f"PO-{2800 + index}",
        ),
        vendor=vendor,
        customer=Party(
            name=f"Example {fake.last_name()} Trading {index + 1:02d}",
            address=billing,
            tax_id=f"DEMO-C-{index + 1:04d}" if components else None,
        ),
        billing_address=billing,
        shipping_address=shipping_address,
        line_items=invoice_lines,
        subtotal=subtotal,
        discount=Discount(amount=discount),
        shipping=money(shipping),
        taxes=taxes,
        total_tax=total_tax,
        grand_total=money(subtotal + total_tax - discount + shipping),
        currency=Currency(code=currency),
        tax_inclusive=inclusive,
        payment=Payment(
            terms=f"Net {term_days}" if term_days else "Due on receipt",
            method=rng.choice(["Bank transfer", "Card", "Direct debit"])
            if term_days
            else "Card",
        ),
    )
