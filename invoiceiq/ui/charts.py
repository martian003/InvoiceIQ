"""Light reporting charts with readable ordering and preserved hover values."""

from decimal import Decimal

import plotly.express as px
import streamlit as st

from invoiceiq.ui.design import COLORS, format_amount, status_label


def report_chart(
    rows: list[dict],
    label: str,
    metric: str,
    title: str,
    *,
    kind: str = "bar",
    horizontal: bool = False,
    currency: str | None = None,
    color: str = "blue",
    severity: bool = False,
) -> None:
    """Render chart coordinates from measured records while keeping exact Decimal hover text."""
    values = []
    for row in rows:
        observed = row.get(metric)
        if observed is None:
            continue
        key = str(row[label])
        values.append(
            {
                "Group": key,
                "Value": float(observed) if isinstance(observed, Decimal) else observed,
                "Full value": format_amount(observed, currency)
                if isinstance(observed, Decimal)
                else str(observed),
            }
        )
    if not values:
        st.caption("No observed values for this chart.")
        return
    theme = COLORS.get(color, COLORS["blue"])
    orientations = ("Value", "Group") if horizontal else ("Group", "Value")
    extras = {"custom_data": ["Group", "Full value"]}
    if kind == "line":
        figure = px.line(
            values, x=orientations[0], y=orientations[1], markers=True, **extras
        )
        figure.update_traces(line_color=theme, line_width=2.5, marker_size=6)
    else:
        figure = px.bar(
            values,
            x=orientations[0],
            y=orientations[1],
            orientation="h" if horizontal else "v",
            **extras,
        )
        colors = [
            COLORS.get(
                {
                    "critical": "red",
                    "error": "red",
                    "warning": "amber",
                    "information": "slate",
                }.get(row["Group"], color),
                theme,
            )
            for row in values
        ]
        figure.update_traces(
            marker_color=colors if severity else theme, marker_line_width=0
        )
    figure.update_traces(
        hovertemplate="%{customdata[0]}<br>%{customdata[1]}<extra></extra>"
    )
    figure.update_layout(
        title={"text": title, "font": {"size": 15, "color": "#0F172A"}, "x": 0.02},
        template="plotly_white",
        height=max(240, min(400, 100 + 27 * len(values))) if horizontal else 245,
        margin={"l": 12, "r": 22, "b": 32, "t": 46},
        showlegend=False,
        font={"color": "#475569", "size": 11},
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        bargap=0.36,
    )
    figure.update_xaxes(
        title_text=currency if horizontal else None,
        automargin=True,
        gridcolor="#E2E8F0",
    )
    figure.update_yaxes(
        title_text=None if horizontal else currency,
        automargin=True,
        gridcolor="#E2E8F0",
    )
    if horizontal:
        labels = [row["Group"] for row in values]
        short = [
            status_label(name)
            if severity
            else name
            if len(name) <= 24
            else f"{name[:23]}…"
            for name in labels
        ]
        figure.update_yaxes(
            autorange="reversed",
            tickmode="array",
            tickvals=labels,
            ticktext=short,
            showgrid=False,
        )
    st.plotly_chart(
        figure, width="stretch", theme=None, config={"displayModeBar": False}
    )
