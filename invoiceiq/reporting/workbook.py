"""Render styled, editable Excel reports from shared table projections."""

from datetime import UTC, date, datetime
from decimal import Decimal
from functools import lru_cache
from io import BytesIO
from math import isfinite
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.data_source import (
    AxDataSource,
    NumData,
    NumVal,
    StrData,
    StrRef,
    StrVal,
)
from openpyxl.chart.layout import Layout, ManualLayout
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.chart.text import RichText
from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties
from openpyxl.drawing.text import Font as DrawingFont
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter, quote_sheetname
from openpyxl.worksheet.table import Table as ExcelTable
from openpyxl.worksheet.table import TableStyleInfo

from invoiceiq.validation.finance import MINOR_UNITS

from . import config as c
from .security import excel_text

BLUE, INK, BORDER = "1D4ED8", "0F172A", "DCE5F0"
PALE, WHITE = "EFF6FF", "FFFFFF"
DATE_FMT = "dd mmm yyyy"
TIME_FMT = "dd mmm yyyy hh:mm"
NUM_FMT = "#,##0.00;[Red](#,##0.00);0.00"
PCT_FMT = "0.0%;[Red](0.0%);0.0%"
PERCENT = {
    "Tax rate",
    "Vendor spending concentration",
    "Month-over-month change",
    "Percentage of outstanding balance",
}
MONEY = {
    "Subtotal",
    "Discount",
    "Shipping charges",
    "Additional charges",
    "Tax amount",
    "Grand total",
    "Amount paid",
    "Outstanding balance",
    "Unit price",
    "Line total",
    "Total invoiced amount",
    "Average invoice value",
    "Total tax",
    "Total paid amount",
    "Overdue balance",
    "Taxable amount",
    "Total discounts",
    "Cumulative invoiced spending",
    "Payment amount",
}
WRAP = {
    "Product or service description",
    "Address",
    "Details",
    "Explanation",
    "Recommended action",
    "Matching evidence",
    "Conflicting evidence",
    "Similarity indicators",
    "Review notes",
    "Payment notes",
    "Override reason",
    "Value",
}
STATUS = {
    "approved": "DCFCE7",
    "passed": "DCFCE7",
    "paid": "DCFCE7",
    "warning": "FEF3C7",
    "unpaid": "FEF3C7",
    "partially_paid": "FEF3C7",
    "possible_duplicate": "FEF3C7",
    "strong_business_candidate": "FEF3C7",
    "attention": "FEF3C7",
    "critical": "FEE2E2",
    "error": "FEE2E2",
    "blocked": "FEE2E2",
    "duplicate_confirmed": "FEE2E2",
    "exact_file_duplicate": "FEE2E2",
    "failed": "FEE2E2",
    "overdue": "FEE2E2",
    "rejected": "FEE2E2",
}
CHART_SHEET = {
    "Monthly spending": c.MONTH,
    "Monthly invoice volume": c.MONTH,
    "Vendor spending": c.VENDORS,
    "Vendor concentration": c.VENDORS,
    "Tax breakdown": c.TAX,
    "Payment status": c.PAYABLE,
    "Accounts payable aging": c.AGING,
}
HORIZONTAL = {"Vendor spending", "Vendor concentration", "Accounts payable aging"}
_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


@lru_cache(maxsize=24)
def _fill(color):
    return PatternFill("solid", fgColor=color)


def _set(cell, value):
    if isinstance(value, str):
        cell.value = excel_text(value)
        # Force all external text to remain string cells, including formula-like inputs.
        cell.data_type = "s"
    elif isinstance(value, datetime):
        cell.value = (
            value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
        )
        cell.number_format = TIME_FMT
    elif isinstance(value, date):
        cell.value = value
        cell.number_format = DATE_FMT
    else:
        cell.value = value


def _excel_decimal(value):
    if not isinstance(value, Decimal):
        return value
    # Trailing zeroes do not count toward significant digits.
    digits = len(value.as_tuple().digits)
    for digit in reversed(value.as_tuple().digits):
        if not digit and digits > 1:
            digits -= 1
        else:
            break
    if (
        not value.is_finite()
        or digits > 15
        or (value and not -307 <= value.adjusted() <= 307)
    ):
        return str(value)
    return value


def _money_format(currency, value, average):
    minor = MINOR_UNITS.get(currency, 2)
    scale = minor if average else min(15, max(minor, -value.as_tuple().exponent))
    base = "#,##0" + ("." + "0" * scale if scale else "")
    return f"{base};[Red]({base});{base}"


def _title(ws, heading, title, subtitle):
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 90
    ws.sheet_properties.tabColor = (
        "4338CA"
        if heading in {c.VALIDATION, c.DUPLICATES, c.HISTORY}
        else "047857"
        if heading in {c.PAYMENTS, c.PAYABLE, c.AGING}
        else BLUE
    )
    ws.freeze_panes = "A6"
    for row, text, color, size in (
        (1, heading, BLUE, 18),
        (2, title, INK, 12),
        (3, subtitle, "475569", 10),
    ):
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
        cell = ws.cell(row, 1)
        _set(cell, text)
        cell.font = Font(name="Aptos", size=size, bold=row < 3, color=color)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.row_dimensions[row].height = 27 if row == 1 else 26
    ws.print_title_rows = "1:5"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = (
        ws.PAPERSIZE_A3
        if heading in {c.REGISTER, c.LINES, c.VALIDATION, c.HISTORY}
        else ws.PAPERSIZE_A4
    )
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = (
        2 if heading in {c.REGISTER, c.LINES, c.VALIDATION, c.HISTORY} else 1
    )
    if ws.page_setup.fitToWidth == 2:
        ws.print_title_cols = "A:A"
    ws.page_setup.fitToHeight = 0
    ws.oddFooter.center.text = "InvoiceIQ  |  Page &P of &N"


def _table(ws, table, row, table_id, exact_text):
    headers = table.columns
    col_count = len(headers)
    end_column = get_column_letter(col_count)
    ws.row_dimensions[row].height = 32
    for col, name in enumerate(headers, 1):
        cell = ws.cell(row, col, name)
        cell.font = Font(name="Aptos", bold=True, color=WHITE, size=10)
        cell.fill = _fill(BLUE)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        if name in WRAP:
            width = 78 if name in {"Value", "Details"} else 44
        elif name.endswith(" ID") or name == "Line-item identifier":
            width = 33
        else:
            width = min(32, max(17, len(name) + 2))
        dim = ws.column_dimensions[get_column_letter(col)]
        dim.width = max(width, dim.width)

    body_font = Font(name="Aptos", size=10, color=INK)
    body_border = Border(bottom=Side(style="hair", color=BORDER))
    alignment = Alignment(vertical="center")
    wrapped = Alignment(vertical="center", wrap_text=True)
    currency_index = headers.index("Currency") if "Currency" in headers else None
    for index, values in enumerate(table.rows, row + 1):
        height = 15
        currency = values[currency_index] if currency_index is not None else None
        for col, (name, value) in enumerate(zip(headers, values, strict=True), 1):
            cell = ws.cell(index, col)
            derived = name in PERCENT or name == "Average invoice value"
            displayed = value
            if isinstance(value, Decimal):
                # Derived averages/ratios can be repeating decimals. Round display
                # copies and retain exact calculated Decimal representations in JSON.
                if derived and value and -300 < value.adjusted() < 300:
                    displayed = round(value, min(10, 13 - value.adjusted()))
                displayed = _excel_decimal(displayed)
                if isinstance(displayed, str):
                    exact_text.append((ws.title, cell.coordinate))
            _set(cell, displayed)
            cell.font = body_font
            cell.fill = _fill(WHITE if (index - row) % 2 else PALE)
            cell.border = body_border
            wrap = name in WRAP
            cell.alignment = wrapped if wrap else alignment
            if isinstance(displayed, str):
                width = ws.column_dimensions[cell.column_letter].width
                if wrap or len(displayed) > width:
                    cell.alignment = wrapped
                    lines = (
                        sum(
                            max(1, -(-len(line) // max(1, int(width) - 3)))
                            for line in displayed.splitlines()
                        )
                        or 1
                    )
                    height = max(height, min(360, lines * 14 + 3) if lines > 1 else 15)
            if isinstance(displayed, Decimal):
                cell.number_format = (
                    PCT_FMT
                    if name in PERCENT
                    else _money_format(currency, displayed, derived)
                    if name in MONEY
                    else _money_format(None, displayed, False)
                )
        ws.row_dimensions[index].height = height
    end = row + len(table.rows)
    if end == row:
        if row == 5:
            ws.auto_filter.ref = f"A{row}:{end_column}{end}"
        _set(ws.cell(end + 1, 1), "No matching records")
        return end + 1
    excel_table = ExcelTable(
        displayName=f"IQTable{table_id}", ref=f"A{row}:{end_column}{end}"
    )
    excel_table.tableStyleInfo = TableStyleInfo(
        name="TableStyleMedium2", showRowStripes=True
    )
    ws.add_table(excel_table)
    _conditional(ws, headers, row + 1, end)
    return end


def _conditional(ws, headers, start, end):
    for index, header in enumerate(headers, 1):
        letter = get_column_letter(index)
        area = f"{letter}{start}:{letter}{end}"
        if header.endswith("status") or header in {
            "Severity",
            "Duplicate classification",
            "Review decision",
        }:
            for color in set(STATUS.values()):
                checks = [
                    f'{letter}{start}="{status}"'
                    for status, tint in STATUS.items()
                    if tint == color
                ]
                if header == "Review decision" and color == "FEE2E2":
                    checks.append(f'{letter}{start}="confirmed"')
                ws.conditional_formatting.add(
                    area,
                    FormulaRule(formula=[f"OR({','.join(checks)})"], fill=_fill(color)),
                )
        if header == "Difference":
            ws.conditional_formatting.add(
                area,
                FormulaRule(
                    formula=[f"ABS(N({letter}{start}))>0"],
                    fill=_fill("FEE2E2"),
                ),
            )
        if header == "Category" and "Validation status" in headers:
            outcome = get_column_letter(headers.index("Validation status") + 1)
            ws.conditional_formatting.add(
                area,
                FormulaRule(
                    formula=[
                        f'AND({letter}{start}="required",{outcome}{start}="failed")'
                    ],
                    fill=_fill("FEE2E2"),
                ),
            )
        if header == "Days overdue":
            ws.conditional_formatting.add(
                area,
                CellIsRule(operator="greaterThan", formula=["0"], fill=_fill("FEE2E2")),
            )


def _chart(ws, name, code, rows, anchor, data_row):
    if name == "Vendor concentration":
        rows = [
            (label, round(value, 8) if value is not None else None)
            for label, value in rows
        ]
    plotted = [
        (label, number)
        for label, value in rows
        if (number := _excel_decimal(value)) is not None
        and not isinstance(number, str)
        and isfinite(number)
    ]
    if not plotted or len(plotted) != sum(value is not None for _, value in rows):
        return False
    if name == "Monthly spending" and len(plotted) < 2:
        return False
    for offset, (label, value) in enumerate(plotted, data_row):
        _set(ws.cell(offset, 1), label)
        ws.cell(offset, 2, value)
        ws.row_dimensions[offset].hidden = True
    chart = LineChart() if name == "Monthly spending" else BarChart()
    horizontal = name in HORIZONTAL
    if horizontal:
        chart.type = "bar"
        chart.x_axis.scaling.orientation = "maxMin"
        chart.x_axis.axPos = "l"
        chart.y_axis.axPos = "b"
        chart.y_axis.crosses = "max"
    else:
        chart.x_axis.axPos = "b"
        chart.y_axis.axPos = "l"
    for axis in (chart.x_axis, chart.y_axis):
        axis.delete = False
        axis.tickLblPos = "low"
        axis.txPr = RichText(
            p=[
                Paragraph(
                    pPr=ParagraphProperties(
                        defRPr=CharacterProperties(
                            latin=DrawingFont(typeface="Aptos"),
                            sz=900,
                            solidFill="334155",
                        )
                    )
                )
            ]
        )
    chart.y_axis.majorGridlines.spPr = GraphicalProperties()
    chart.y_axis.majorGridlines.spPr.line.solidFill = BORDER
    chart.title = f"{name} · {code}"
    chart.width, chart.height = (21 if horizontal else 17), 8.5
    chart.layout = Layout(
        manualLayout=ManualLayout(
            layoutTarget="inner",
            xMode="edge",
            yMode="edge",
            wMode="factor",
            hMode="factor",
            x=0.29 if horizontal else 0.12,
            y=0.14,
            w=0.65 if horizontal else 0.83,
            h=0.72,
        )
    )
    if horizontal:
        chart.y_axis.tickLblPos = "high"
    chart.legend = None
    chart.visible_cells_only = False
    last = data_row + len(plotted) - 1
    chart.add_data(Reference(ws, min_col=2, min_row=data_row, max_row=last))
    chart.set_categories(Reference(ws, min_col=1, min_row=data_row, max_row=last))
    series = chart.series[0]
    formula = f"{quote_sheetname(ws.title)}!$A${data_row}:$A${last}"
    series.cat = AxDataSource(
        strRef=StrRef(
            f=formula,
            strCache=StrData(
                ptCount=len(plotted),
                pt=[StrVal(idx=i, v=label) for i, (label, _) in enumerate(plotted)],
            ),
        )
    )
    series.val.numRef.numCache = NumData(
        ptCount=len(plotted),
        pt=[NumVal(idx=i, v=float(value)) for i, (_, value) in enumerate(plotted)],
    )
    if isinstance(chart, LineChart):
        series.graphicalProperties.line.solidFill = "2563EB"
        series.smooth = False
        series.marker.symbol = "circle"
        series.marker.graphicalProperties.solidFill = "2563EB"
        series.marker.graphicalProperties.line.solidFill = "2563EB"
    else:
        series.graphicalProperties.solidFill = (
            "2563EB" if name in HORIZONTAL else "059669"
        )
        series.graphicalProperties.line.noFill = True
    if name == "Vendor concentration":
        chart.y_axis.numFmt = "0%"
    elif name not in {"Monthly invoice volume", "Payment status"}:
        chart.y_axis.numFmt = "#,##0"
    ws.add_chart(chart, f"A{anchor}")
    return True


def _cache_formulas(buffer, formulas):
    """Add independently calculated numeric caches to native formula cells."""
    if not formulas:
        return buffer.getvalue()
    result = BytesIO()
    with ZipFile(buffer) as source, ZipFile(result, "w", ZIP_DEFLATED) as output:
        for member in source.infolist():
            data = source.read(member)
            if cached := formulas.get(member.filename):
                ET.register_namespace("", _NS)
                ET.register_namespace("r", _REL)
                root = ET.fromstring(data)
                for cell in root.iter(f"{{{_NS}}}c"):
                    if cell.attrib.get("r") in cached:
                        cell.find(f"{{{_NS}}}v").text = str(cached[cell.attrib["r"]])
                data = ET.tostring(root, encoding="utf-8")
            output.writestr(member, data)
    return result.getvalue()


def render_workbook(report) -> tuple[bytes, int]:
    """Return a standalone OpenPyXL workbook and its native chart count."""
    config = report.scope.config
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = excel_text(config.title)
    wb.properties.creator = "InvoiceIQ"
    wb.calculation.calcMode = "autoNoTable"
    wb.calculation.iterate = True
    wb.calculation.iterateCount = 100
    wb.calculation.iterateDelta = 0.001
    exact_text, formulas = [], {}
    table_id = 0
    chart_count = 0
    summary_currency = next(
        (
            code
            for code, charts in report.charts.items()
            if len(charts["Monthly spending"]) >= 2
        ),
        None,
    )
    for sheet_index, (name, tables) in enumerate(report.sheets.items(), 1):
        ws = wb.create_sheet(name)
        caption = f"{config.organization}  |  " if config.organization else ""
        caption += f"As of {config.as_of:%d %b %Y}  |  {config.source}"
        if report.metadata["synthetic_records"]:
            caption += "  |  Includes synthetic demonstration records"
        _title(ws, name, config.title, caption)
        row = 5
        for index, table in enumerate(tables):
            if index:
                section = ws.cell(row, 1, table.heading)
                section.font = Font(name="Aptos", size=12, bold=True, color=BLUE)
                row += 1
            table_id += 1
            row = _table(ws, table, row, table_id, exact_text) + 3
        if name == c.EXEC and c.REGISTER in report.sheets:
            register = report.sheets[c.REGISTER][0]
            if "Invoice ID" in register.columns and register.rows:
                col = get_column_letter(register.columns.index("Invoice ID") + 1)
                ws["B6"] = (
                    f"=COUNTA({quote_sheetname(c.REGISTER)}!{col}6:{col}{5 + len(register.rows)})"
                )
                formulas[f"xl/worksheets/sheet{sheet_index}.xml"] = {
                    "B6": len(register.rows)
                }
        if name == c.METHOD:
            _set(ws.cell(row, 1), "Formula cells")
            _set(
                ws.cell(row, 2),
                "Executive invoice count is recalculable when Invoice Register and Invoice ID are included. Its generated count is cached. Other summaries are reporting snapshots.",
            )
            ws.cell(row, 2).alignment = Alignment(wrap_text=True, vertical="center")
            ws.row_dimensions[row].height = 31
            row += 2
        planned = [
            (code, chart, points)
            for code, chart_group in report.charts.items()
            for chart, points in chart_group.items()
            if chart in config.charts
            and (CHART_SHEET[chart] if CHART_SHEET[chart] in report.sheets else c.EXEC)
            == name
        ]
        if name == c.EXEC and summary_currency:
            summary_charts = report.charts[summary_currency]
            summaries = [
                (summary_currency, chart, summary_charts[chart])
                for chart in ("Monthly spending", "Vendor spending")
                if chart in config.charts and CHART_SHEET[chart] in report.sheets
            ]
            # Executive highlights complement the full set of currency charts.
            planned = summaries + planned
        chart_data_row = row + len(planned) * 21 + 3
        for code, chart, points in planned:
            if _chart(ws, chart, code, points, row, chart_data_row):
                chart_count += 1
                row += 21
                chart_data_row += len(points) + 1
        ws.print_area = f"A1:{get_column_letter(max(4, max(len(t.columns) for t in tables), 8 if planned else 4))}{row - 1}"
    if exact_text:
        locations = {}
        for sheet, cell in exact_text:
            locations.setdefault(sheet, []).append(cell)
        for name, cells in locations.items():
            ws = wb[name]
            ws["A4"] = (
                f"{len(cells)} high-precision value(s) stored as exact text. See JSON for exact numeric interchange."
            )
            ws.merge_cells("A4:D4")
            ws["A4"].font = Font(name="Aptos", color="92400E", size=9)
    buffer = BytesIO()
    wb.save(buffer)
    return _cache_formulas(buffer, formulas), chart_count
