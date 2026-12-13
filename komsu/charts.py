"""The dashboard's charts, made with Plotly (interactive: hover, zoom, legend clicks)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

OLIVE, DARK, ORANGE, RED, SAND = "#586744", "#263322", "#c0782f", "#9e2a20", "#d9dccb"
ROOM_COLORS = {"Entire home/apt": OLIVE, "Private room": ORANGE, "Hotel room": DARK, "Shared room": SAND}
HOST_SIZES = [0, 1, 4, 9, float("inf")]
HOST_LABELS = ["1 listing", "2–4", "5–9", "10 or more"]


def _style(fig: go.Figure, height: int = 380) -> go.Figure:
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=10, b=10), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="#fbfbf7", font=dict(family="Inter, Arial, sans-serif", size=13, color=DARK),
                      legend=dict(orientation="h", y=-0.15, title=None))
    return fig


def districts(listings: pd.DataFrame, top: int = 10) -> go.Figure:
    """Stacked bars: where the listings are, and what kind. Bars because we compare counts across districts."""
    names = listings["district"].value_counts().head(top).index
    counts = (listings[listings["district"].isin(names)]
              .groupby(["district", "room_type"]).size().rename("listings").reset_index())
    fig = px.bar(counts, y="district", x="listings", color="room_type", orientation="h",
                 category_orders={"district": list(names)}, color_discrete_map=ROOM_COLORS)
    return _style(fig.update_layout(yaxis_title=None, xaxis_title="listings"))


def prices(listings: pd.DataFrame) -> go.Figure:
    """Box plot on a log axis: prices are skewed (20 to 20,000 TRY), so we compare medians and spread."""
    fair = listings[~listings["price_suspect"] & listings["price"].notna()]
    order = fair.groupby("room_type")["price"].median().sort_values(ascending=False).index
    fig = px.box(fair, x="room_type", y="price", color="room_type", points=False, log_y=True,
                 category_orders={"room_type": list(order)}, color_discrete_map=ROOM_COLORS)
    return _style(fig.update_layout(showlegend=False, xaxis_title=None, yaxis_title="TRY per night (log scale)"))


def host_sizes(hosts: pd.DataFrame) -> go.Figure:
    """Share of all listings by host size: shows how much of the market belongs to professionals."""
    size = pd.cut(hosts["listings"], HOST_SIZES, labels=HOST_LABELS).rename("host size")
    share = (hosts.groupby(size, observed=False)["listings"].sum()
                  .div(hosts["listings"].sum()).rename("share").reset_index())
    fig = px.bar(share, x="host size", y="share", text=share["share"].map("{:.0%}".format),
                 color_discrete_sequence=[OLIVE])
    fig.update_traces(textposition="outside")
    return _style(fig.update_layout(yaxis_tickformat=".0%", yaxis_title="share of all listings", xaxis_title=None))


def density(listings: pd.DataFrame, districts: pd.DataFrame | None = None) -> go.Figure:
    """Binned density, not a scatter: 23,000 dots on top of each other hide where most of them are.
    np.histogram2d counts the listings in each small square; the colour is on a log scale because a few
    squares in Beyoğlu hold hundreds of listings and most squares hold a handful. No map tiles: works offline."""
    lon_edges, lat_edges = np.arange(28.60, 29.36, 0.0025), np.arange(40.85, 41.21, 0.0019)
    counts, _, _ = np.histogram2d(listings["latitude"], listings["longitude"], bins=[lat_edges, lon_edges])
    shown = np.where(counts > 0, np.log10(counts.clip(min=1)) + 0.3, np.nan)
    fig = go.Figure(go.Heatmap(x=lon_edges[:-1], y=lat_edges[:-1], z=shown, customdata=counts,
                               colorscale=[[0, SAND], [0.35, OLIVE], [0.7, ORANGE], [1, RED]],
                               hovertemplate="%{customdata:.0f} listings<extra></extra>",
                               colorbar=dict(title="listings", tickvals=[0.3, 1.3, 2.3],
                                             ticktext=["1", "10", "100"])))
    if districts is not None:
        top = districts.nlargest(6, "listings")
        fig.add_scatter(x=top["longitude"], y=top["latitude"], text=top["district"], mode="markers+text",
                        textposition=np.where(top["district"].eq("Şişli"), "middle left", "middle right"),
                        marker=dict(size=6, color=DARK),
                        textfont=dict(size=14, color=DARK, weight="bold", shadow="0 0 3px #ffffff"),
                        hoverinfo="skip", showlegend=False)
    fig.update_yaxes(scaleanchor="x", scaleratio=1.32, title=None, showgrid=False)
    return _style(fig.update_xaxes(title=None, showgrid=False), height=520)


def calendar(monthly: pd.DataFrame) -> go.Figure:
    """A line, because months are in order: the share of unavailable nights, month by month."""
    fig = px.line(monthly, x="month", y="closed_share", markers=True, color_discrete_sequence=[OLIVE])
    return _style(fig.update_layout(yaxis_tickformat=".0%", yaxis_title="nights unavailable",
                                    xaxis_title=None, yaxis_range=[0, 1]))


HALF_COLORS = {"cheaper half": ORANGE, "pricier half": OLIVE}


def halves(table: pd.DataFrame) -> go.Figure:
    """Two bars: the share of unavailable nights in the cheaper and the pricier half, with how many listings each."""
    label = (table["unavailable_share"].map("{:.1%}".format) + "<br>" + table["listings"].map("{:,} listings".format))
    fig = px.bar(table, x="group", y="unavailable_share", color="group", text=label, color_discrete_map=HALF_COLORS,
                 hover_data={"median_price": ":,.0f", "min_price": ":,.0f", "max_price": ":,.0f", "group": False})
    fig.update_traces(textposition="outside", cliponaxis=False)
    top = max(float(table["unavailable_share"].max()) * 1.35, 0.05)
    return _style(fig.update_layout(showlegend=False, xaxis_title=None, yaxis_title="nights unavailable",
                                    yaxis_tickformat=".0%", yaxis_range=[0, top], bargap=0.45), height=340)


def halves_by_month(every: pd.DataFrame, month: str) -> go.Figure:
    """Both halves, every month: is the chosen month typical, or an exception?"""
    fig = px.line(every, x="month", y="unavailable_share", color="group", markers=True,
                  color_discrete_map=HALF_COLORS)
    fig.add_vline(x=month, line_dash="dot", line_color=DARK)
    return _style(fig.update_layout(yaxis_tickformat=".0%", yaxis_title="nights unavailable", xaxis_title=None),
                  height=300)


def snapshot_changes(monthly: pd.DataFrame) -> go.Figure:
    labels = {"became_unavailable": "Became unavailable", "became_available": "Became available"}
    fig = go.Figure()
    for column, color in zip(labels, (ORANGE, OLIVE)):
        fig.add_bar(x=monthly["month"], y=monthly[column], name=labels[column], marker_color=color,
                    hovertemplate="%{x|%B %Y}<br>%{y:,} nights")
    return _style(fig.update_layout(barmode="group", yaxis_title="Listing-nights",
                                    legend=dict(orientation="h")), height=360)


def html(fig: go.Figure) -> str:
    return fig.to_html(full_html=False, include_plotlyjs=False, config={"displayModeBar": False, "responsive": True})
