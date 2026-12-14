"""Render eight printable invoice layouts using ReportLab."""

from dataclasses import dataclass
from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from invoiceiq.core.models import Address, Invoice

WIDTH, HEIGHT = 612, 792


@dataclass(frozen=True)
class Layout:
    """Geometry, typography and column choices for one invoice layout."""

    id: str
    color: str
    font: str
    bold: str
    header: str
    parties: tuple[int, int]
    metadata_x: int
    table_x: int
    summary_x: int
    payment_at_bottom: bool
    columns: tuple[int, ...]
    labels: tuple[str, ...]
    row_style: str
    row_height: int


FIELDS = (
    "sku",
    "description",
    "quantity",
    "unit_price",
    "discount",
    "tax_rate",
    "tax_amount",
    "total",
)
LAYOUTS = (
    Layout(
        "ledger",
        "#17496d",
        "Helvetica",
        "Helvetica-Bold",
        "band",
        (36, 220),
        414,
        36,
        360,
        True,
        (0, 1, 2, 3, 4, 5, 6, 7),
        ("SKU", "Description", "Qty", "Unit", "Disc.", "Tax %", "Tax", "Total"),
        "stripe",
        19,
    ),
    Layout(
        "dispatch",
        "#155e55",
        "Times-Roman",
        "Times-Bold",
        "right",
        (220, 36),
        414,
        36,
        40,
        False,
        (1, 0, 2, 3, 5, 6, 4, 7),
        ("Item", "Code", "Units", "Price", "Rate", "Tax", "Less", "Amount"),
        "rule",
        17,
    ),
    Layout(
        "studio",
        "#722a58",
        "Helvetica",
        "Helvetica-Bold",
        "center",
        (38, 222),
        415,
        55,
        332,
        False,
        (1, 2, 0, 3, 4, 5, 6, 7),
        ("Work performed", "Units", "Ref", "Fee", "Credit", "%", "Tax", "Due"),
        "open",
        20,
    ),
    Layout(
        "wholesale",
        "#483c20",
        "Courier",
        "Courier-Bold",
        "left",
        (35, 411),
        217,
        36,
        42,
        True,
        (2, 0, 1, 3, 4, 6, 5, 7),
        ("Units", "Stock code", "Stock item", "Cost", "Rebate", "Tax", "%", "Extended"),
        "grid",
        16,
    ),
    Layout(
        "counter",
        "#303030",
        "Courier",
        "Courier-Bold",
        "center",
        (76, 247),
        415,
        66,
        270,
        True,
        (1, 0, 2, 3, 4, 5, 6, 7),
        ("Purchase", "PLU", "Qty", "Each", "Off", "%", "Tax", "Amount"),
        "open",
        15,
    ),
    Layout(
        "statement",
        "#64462a",
        "Times-Roman",
        "Times-Bold",
        "band",
        (221, 413),
        36,
        44,
        50,
        False,
        (0, 1, 3, 2, 5, 4, 6, 7),
        ("Ref", "Article", "Rate", "Count", "Levy %", "Adj.", "Levy", "Line total"),
        "rule",
        21,
    ),
    Layout(
        "outline",
        "#3b437f",
        "Helvetica",
        "Helvetica-Bold",
        "right",
        (413, 36),
        221,
        38,
        340,
        True,
        (1, 2, 3, 0, 4, 6, 5, 7),
        ("Detail", "Qty", "Unit", "SKU", "Deduct", "Tax", "%", "Line value"),
        "grid",
        18,
    ),
    Layout(
        "folio",
        "#a04226",
        "Times-Roman",
        "Times-Bold",
        "left",
        (221, 413),
        36,
        49,
        54,
        False,
        (0, 2, 1, 3, 5, 6, 4, 7),
        (
            "Code",
            "Units",
            "Goods / services",
            "Unit",
            "Tax %",
            "Tax",
            "Reduction",
            "Extended",
        ),
        "stripe",
        20,
    ),
)
UNSEEN_LAYOUTS = frozenset({"outline", "folio"})


class _ReferenceCanvas(Canvas):
    """Capture each rendered text command before rasterization."""

    def __init__(self, output: BytesIO, reference: list[str] | None) -> None:
        super().__init__(
            output, pagesize=(WIDTH, HEIGHT), invariant=1, pageCompression=1
        )
        self.reference = reference
        self.labels: list[tuple[float, float, str]] = []

    def showPage(self) -> None:
        """Finish the page and order the original render inputs by row."""
        if self.reference is not None:
            rows: dict[float, list[tuple[float, str]]] = {}
            for y, x, label in self.labels:
                rows.setdefault(y, []).append((x, label))
            self.reference.append(
                "\n".join(
                    " ".join(label for _, label in sorted(rows[y]))
                    for y in sorted(rows, reverse=True)
                )
            )
            self.labels.clear()
        super().showPage()


def _text(
    canvas,
    layout,
    x,
    y,
    value,
    *,
    size=9,
    bold=False,
    width=170,
    align="left",
    color="#1b2532",
):
    if value is None:
        return
    value = str(value)
    face = layout.bold if bold else layout.font
    if stringWidth(value, face, size) > width:
        size = max(5, size * width / stringWidth(value, face, size))
    if canvas.reference is not None:
        extent = stringWidth(value, face, size)
        left = (
            x - extent
            if align == "right"
            else x - extent / 2
            if align == "center"
            else x
        )
        canvas.labels.append((y, left, value))
    canvas.setFillColor(HexColor(color))
    canvas.setFont(face, size)
    if align == "right":
        canvas.drawRightString(x, y, value)
    elif align == "center":
        canvas.drawCentredString(x, y, value)
    else:
        canvas.drawString(x, y, value)


def _address(address: Address | None) -> list[str]:
    return (
        [str(value) for value in address.model_dump().values() if value]
        if address
        else []
    )


def _header(canvas: Canvas, layout: Layout, invoice: Invoice, title: str) -> None:
    if layout.header == "band":
        canvas.setFillColor(HexColor(layout.color))
        canvas.rect(0, 682, WIDTH, 110, fill=1, stroke=0)
        _text(
            canvas,
            layout,
            36,
            727,
            title,
            size=29,
            bold=True,
            width=430,
            color="#ffffff",
        )
    else:
        x = {"left": 36, "center": WIDTH / 2, "right": WIDTH - 36}[layout.header]
        _text(
            canvas,
            layout,
            x,
            723,
            title,
            size=31,
            bold=True,
            width=435,
            align=layout.header,
            color=layout.color,
        )
        canvas.setStrokeColor(HexColor(layout.color))
        canvas.line(35, 695, WIDTH - 35, 695)

    vendor = invoice.vendor
    customer = invoice.customer
    blocks = (
        (
            layout.parties[0],
            "Supplier",
            [vendor.name, *_address(vendor.address), vendor.tax_id] if vendor else [],
        ),
        (
            layout.parties[1],
            "Bill to",
            [customer.name, *_address(invoice.billing_address), customer.tax_id]
            if customer
            else [],
        ),
        (
            layout.metadata_x,
            "Document",
            [
                f"No. {invoice.metadata.number}" if invoice.metadata.number else None,
                f"Issued {invoice.metadata.invoice_date}"
                if invoice.metadata.invoice_date
                else None,
                f"Due {invoice.metadata.due_date}"
                if invoice.metadata.due_date
                else None,
                f"Order {invoice.metadata.purchase_order}",
            ],
        ),
    )
    for x, heading, values in blocks:
        if values:
            _text(canvas, layout, x, 657, heading, color=layout.color, bold=True)
            for offset, value in enumerate(values):
                _text(
                    canvas, layout, x, 640 - offset * 13, value, width=min(172, 577 - x)
                )
    if invoice.shipping_address:
        _text(
            canvas,
            layout,
            layout.parties[1],
            564,
            "Ship to",
            bold=True,
            color=layout.color,
        )
        _text(
            canvas,
            layout,
            layout.parties[1],
            551,
            ", ".join(_address(invoice.shipping_address)),
            width=min(182, 577 - layout.parties[1]),
        )


def _payment(canvas: Canvas, layout: Layout, invoice: Invoice, y: int, x: int) -> None:
    if invoice.payment:
        _text(canvas, layout, x, y, "Payment", bold=True, color=layout.color)
        _text(
            canvas,
            layout,
            x,
            y - 13,
            f"{invoice.payment.terms} / {invoice.payment.method}",
        )


def render_pdf(
    invoice: Invoice,
    layout: Layout,
    category: str,
    *,
    reference: list[str] | None = None,
) -> bytes:
    """Render the displayed fields and paginate long item tables."""
    output = BytesIO()
    canvas = _ReferenceCanvas(output, reference)
    title = {
        "indian_gst": "GST Tax Invoice",
        "international_commercial": "Commercial Invoice",
        "retail_receipt": "Retail Receipt",
        "service": "Service Invoice",
        "wholesale": "Wholesale Invoice",
        "tax_exempt": "Tax-Exempt Invoice",
    }.get(category, "Invoice")
    per_page = 14
    pages = [
        invoice.line_items[i : i + per_page]
        for i in range(0, len(invoice.line_items), per_page)
    ]
    for page, rows in enumerate(pages, 1):
        _header(canvas, layout, invoice, title)
        currency = invoice.currency.code
        pricing = "Tax-inclusive" if invoice.tax_inclusive else "Tax-exclusive"
        _text(
            canvas,
            layout,
            layout.table_x,
            523,
            f"{currency}  /  {pricing} unit prices",
            bold=True,
        )
        y = 495
        x = layout.table_x
        widths = {0: 65, 1: 119, 2: 38, 3: 53, 4: 49, 5: 40, 6: 48, 7: 65}
        table_width = sum(widths.values())
        canvas.setFillColor(HexColor(layout.color))
        canvas.rect(x, y - 6, table_width, 19, fill=1, stroke=0)
        for field, label in zip(layout.columns, layout.labels, strict=True):
            _text(
                canvas,
                layout,
                x + 5,
                y,
                label,
                bold=True,
                color="#ffffff",
                width=widths[field] - 10,
            )
            x += widths[field]
        for index, line in enumerate(rows):
            y -= layout.row_height
            x = layout.table_x
            if layout.row_style == "stripe" and index % 2 == 0:
                canvas.setFillColor(HexColor("#edf1f5"))
                canvas.rect(x, y - 5, table_width, layout.row_height, fill=1, stroke=0)
            if layout.row_style in {"rule", "grid"}:
                canvas.setStrokeColor(HexColor("#d7dee5"))
                canvas.line(x, y - 5, x + table_width, y - 5)
            for field in layout.columns:
                width = widths[field]
                if layout.row_style == "grid":
                    canvas.line(x, y - 5, x, y - 5 + layout.row_height)
                key = FIELDS[field]
                value = (
                    line.discount.amount if key == "discount" else getattr(line, key)
                )
                _text(
                    canvas,
                    layout,
                    x + (5 if field < 2 else width - 5),
                    y,
                    value,
                    width=width - 10,
                    align="left" if field < 2 else "right",
                )
                x += width
        if page == len(pages):
            y -= 29
            payment_x = 39 if layout.summary_x > 200 else 355
            _payment(
                canvas,
                layout,
                invoice,
                90 if layout.payment_at_bottom else y,
                payment_x,
            )
            totals = [
                ("Subtotal (excl. tax)", invoice.subtotal),
                ("Invoice discount", invoice.discount.amount),
                ("Shipping", invoice.shipping),
            ]
            if invoice.taxes is not None:
                totals.extend(
                    (f"{tax.name} {tax.rate}% on {tax.taxable_base}", tax.amount)
                    for tax in invoice.taxes
                )
            totals.extend(
                [("Total tax", invoice.total_tax), ("Grand total", invoice.grand_total)]
            )
            for label, value in totals:
                if value is not None:
                    _text(
                        canvas,
                        layout,
                        layout.summary_x,
                        y,
                        label,
                        bold=label == "Grand total",
                    )
                    _text(
                        canvas,
                        layout,
                        layout.summary_x + 195,
                        y,
                        f"{value:.2f}",
                        bold=label == "Grand total",
                        width=50,
                        align="right",
                    )
                    y -= 15
        else:
            _text(
                canvas,
                layout,
                layout.table_x,
                y - 24,
                "Items continue on the next page",
                color=layout.color,
            )
        canvas.setStrokeColor(HexColor(layout.color))
        canvas.line(35, 52, WIDTH - 35, 52)
        _text(
            canvas, layout, 35, 34, "InvoiceIQ / Synthetic sample", color=layout.color
        )
        _text(canvas, layout, WIDTH - 36, 34, f"{page} / {len(pages)}", align="right")
        canvas.showPage()
    canvas.save()
    return output.getvalue()
