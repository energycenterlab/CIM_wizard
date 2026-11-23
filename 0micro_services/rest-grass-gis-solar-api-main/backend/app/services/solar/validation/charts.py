from __future__ import annotations

import base64
import calendar
import io
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

import matplotlib

matplotlib.use("Agg")
import matplotlib.patches as mpatches  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker as ticker  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from backend.app.services.solar.validation.irradiance_models import MODEL_NAMES  # noqa: E402

# ── Palette / style, adapted from thesis_chart_formatter.py + plot_3panel_daily_profile.py ──
MODEL_ORDER = ["model2_disc", "model2_dirint", "model2_dirindex", "model2_erbs"]
MODEL_LABELS = {
    "model1": "Model 1 (closure)",
    "model2_disc": "DISC",
    "model2_dirint": "DIRINT",
    "model2_dirindex": "DIRINDEX",
    "model2_erbs": "ERBS",
}
COLORS = {
    "measured_solid": "#4C72B0",
    "measured_light": "#B0C4DE",
    "model1": "#E07B39",
    "model2_disc": "#FF8C00",
    "model2_dirint": "#CC0000",
    "model2_dirindex": "#7B2FBE",
    "model2_erbs": "#2E7D32",
}
LINE_STYLES = {
    "measured": {"linestyle": "-", "lw": 2.2, "zorder": 5},
    "model1": {"linestyle": "-.", "lw": 1.5, "zorder": 3},
    "model2_disc": {"linestyle": "--", "lw": 1.5, "zorder": 4},
    "model2_dirint": {"linestyle": ":", "lw": 1.5, "zorder": 4},
    "model2_dirindex": {"linestyle": "--", "lw": 1.5, "zorder": 4},
    "model2_erbs": {"linestyle": "--", "lw": 1.7, "zorder": 4},
}


def _fig_to_base64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("ascii")


def _load_result(result_parquet_path: str) -> pd.DataFrame:
    try:
        df = pd.read_parquet(result_parquet_path)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": "result_parquet_read_failed", "details": str(exc)},
        ) from exc
    df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
    return df.set_index("timestamp_utc").sort_index()


# ══════════════════════════════════════════════════════════════════
# DAILY PROFILE (up to 3 panels: e.g. sunny / cloudy / rainy)
# Adapted from plot_3panel_daily_profile.py, relabeled for our
# PoliTo-only, 5-model scope (the original script compared PoliTo vs
# Open-Meteo weather sources, which we're not using for this demo).
# ══════════════════════════════════════════════════════════════════
def render_daily_profile_chart(
    *,
    result_parquet_path: str,
    dates: List[str],
    models: List[str],
    measured_col_present: bool,
) -> Dict[str, Any]:
    if not dates:
        raise HTTPException(status_code=400, detail={"error": "no_dates", "message": "Provide 1-3 dates."})
    if len(dates) > 3:
        raise HTTPException(status_code=400, detail={"error": "too_many_dates", "message": "Provide at most 3 dates."})
    unknown_models = [m for m in models if m not in MODEL_NAMES]
    if unknown_models:
        raise HTTPException(
            status_code=400,
            detail={"error": "unknown_models", "message": f"Unknown model(s): {unknown_models}", "allowed": list(MODEL_NAMES)},
        )

    df = _load_result(result_parquet_path)

    panels = []
    for date_str in dates:
        try:
            day = pd.Timestamp(date_str).date()
        except Exception as exc:
            raise HTTPException(
                status_code=400, detail={"error": "invalid_date", "value": date_str, "details": str(exc)}
            ) from exc
        d = df[df.index.date == day]
        if d.empty:
            raise HTTPException(
                status_code=400,
                detail={"error": "date_not_found", "message": f"No rows found for date={date_str} in the simulation result."},
            )
        panels.append((date_str, d))

    n = len(panels)
    fig, axes = plt.subplots(1, n, figsize=(5 * n, 4.8), squeeze=False)
    axes = axes[0]
    fig.patch.set_facecolor("white")

    for ax, (date_str, d) in zip(axes, panels):
        hours = d.index.hour + d.index.minute / 60.0

        # Daytime window for this panel: the span of hours where any plotted
        # series is actually producing power, padded by 30 min on each side.
        # Avoids wasting most of the panel on the flat overnight zero-line.
        daylight_mask = np.zeros(len(d), dtype=bool)
        if measured_col_present and "measured_kW" in d.columns:
            daylight_mask |= d["measured_kW"].to_numpy() > 0
        for model_name in models:
            col = f"AC_{model_name}_kW"
            if col in d.columns:
                daylight_mask |= d[col].to_numpy() > 0
        if daylight_mask.any():
            lit_hours = hours.to_numpy()[daylight_mask]
            x_min = max(0.0, float(lit_hours.min()) - 0.5)
            x_max = min(24.0, float(lit_hours.max()) + 0.5)
        else:
            x_min, x_max = 0.0, 24.0

        # Each curve is normalized to its own peak for this day, matching the
        # thesis's own polito-make_charts_pv_simulation.py methodology: measured
        # PV and PVWatts-simulated AC power are on fundamentally different scales
        # (nameplate-capacity model output vs. real, loss-affected grid injection),
        # so comparing shape/timing on a shared 0-1 axis is the meaningful
        # comparison, not the raw kW magnitude.
        if measured_col_present and "measured_kW" in d.columns:
            meas = d["measured_kW"].to_numpy()
            if np.nanmax(meas) > 0:
                ax.plot(hours, meas / np.nanmax(meas), color=COLORS["measured_solid"],
                         label="Measured", **LINE_STYLES["measured"])

        for model_name in models:
            col = f"AC_{model_name}_kW"
            if col not in d.columns:
                continue
            sim = d[col].to_numpy()
            if np.nanmax(sim) > 0:
                ax.plot(hours, sim / np.nanmax(sim), color=COLORS[model_name],
                         label=MODEL_LABELS[model_name], **LINE_STYLES[model_name])

        ax.set_facecolor("white")
        ax.set_axisbelow(True)
        ax.grid(color="#DDDDDD", linewidth=0.6, linestyle="--", zorder=0)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        ax.spines["left"].set_color("#888888")
        ax.spines["bottom"].set_color("#888888")

        tick_step = 1 if (x_max - x_min) <= 10 else 2
        shown = list(np.arange(np.floor(x_min), np.ceil(x_max) + 1, tick_step))
        ax.set_xticks(shown)
        ax.set_xticklabels([f"{int(h):02d}:00" for h in shown], fontsize=8.5)
        ax.set_xlim(x_min, x_max)

        ax.yaxis.set_major_locator(ticker.MultipleLocator(0.2))
        ax.set_ylim(-0.02, 1.08)
        ax.tick_params(axis="y", labelsize=9)
        ax.set_xlabel("Time [h, UTC]", fontsize=10, labelpad=4)
        ax.set_ylabel("Power / own peak", fontsize=10, labelpad=4)
        ax.set_title(f"{date_str}  (normalized to peak)", fontsize=10)

    legend_ax = axes[min(1, n - 1)]
    handles, labels = axes[0].get_legend_handles_labels()
    legend_ax.legend(handles, labels, loc="upper right", fontsize=8, framealpha=0.9, edgecolor="#AAAAAA")

    plt.tight_layout(pad=1.2, w_pad=1.5)
    png_base64 = _fig_to_base64(fig)

    return {"png_base64": png_base64, "dates": dates, "models": models}


# ══════════════════════════════════════════════════════════════════
# MONTHLY DAILY ENERGY (4-panel: DISC / DIRINT / DIRINDEX / ERBS)
# Ported near-verbatim from thesis_chart_formatter.py's plot_thesis_charts().
# ══════════════════════════════════════════════════════════════════
def aggregate_daily_energy_kwh(
    df: pd.DataFrame, *, year: int, month: int
) -> Tuple[List[int], List[float], Dict[str, List[float]]]:
    """Integrate AC power [kW] over each day of the month -> daily energy [kWh] via trapezoidal rule."""
    month_df = df[(df.index.year == year) & (df.index.month == month)]
    if month_df.empty:
        raise HTTPException(
            status_code=400,
            detail={"error": "no_data_for_month", "message": f"No simulation rows found for {year}-{month:02d}."},
        )

    n_days = calendar.monthrange(year, month)[1]
    days = list(range(1, n_days + 1))

    def daily_energy(series: pd.Series) -> List[float]:
        out = []
        for day in days:
            d = series[series.index.day == day]
            if len(d) < 2:
                out.append(0.0)
                continue
            hours = (d.index - d.index[0]).total_seconds().to_numpy() / 3600.0
            # A single missing (NaN) 15-min reading would otherwise propagate through
            # np.trapz and wipe out the entire day's energy — treat a lone sensor
            # dropout as 0 rather than losing the whole day.
            energy_kwh = float(np.trapz(d.fillna(0).to_numpy(), hours))
            out.append(round(max(energy_kwh, 0.0), 3))
        return out

    measured = daily_energy(month_df["measured_kW"]) if "measured_kW" in month_df.columns else [0.0] * n_days
    simulated = {}
    for model_name in MODEL_ORDER:
        col = f"AC_{model_name}_kW"
        if col in month_df.columns:
            simulated[MODEL_LABELS[model_name]] = daily_energy(month_df[col])

    return days, measured, simulated


def render_monthly_chart(
    *,
    result_parquet_path: str,
    year: int,
    month: int,
    mode: str = "auto",
) -> Dict[str, Any]:
    df = _load_result(result_parquet_path)
    days, measured, simulated = aggregate_daily_energy_kwh(df, year=year, month=month)

    missing = [m for m in ("DISC", "DIRINT", "DIRINDEX", "ERBS") if m not in simulated]
    if missing:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "missing_models_for_monthly_chart",
                "message": f"Monthly chart needs all 4 Model-2 variants; missing: {missing}.",
            },
        )

    month_label = f"{calendar.month_name[month]} {year}"
    png_base64 = _plot_thesis_charts(
        measured=measured,
        simulated=simulated,
        days=days,
        title_prefix="Model 2",
        mode=mode,
        x_label=f"Day of {month_label}",
    )
    return {"png_base64": png_base64, "month_label": month_label, "days_count": len(days)}


def _plot_thesis_charts(
    *,
    measured: List[float],
    simulated: Dict[str, List[float]],
    days: List[int],
    title_prefix: str,
    mode: str,
    x_label: str,
    figsize: Tuple[float, float] = (14, 9),
) -> str:
    order = ["DISC", "DIRINT", "DIRINDEX", "ERBS"]
    colors = {"DISC": "#FF8C00", "DIRINT": "#CC0000", "DIRINDEX": "#7B2FBE", "ERBS": "#2E7D32"}

    # Normalize measured and each model's simulated series to its own monthly peak,
    # same rationale as the daily-profile chart: measured grid energy and PVWatts
    # nameplate-capacity energy are on different scales, so only the day-to-day
    # SHAPE is directly comparable, not raw kWh magnitude.
    meas_raw = np.array(measured, dtype=float)
    meas_peak = meas_raw.max() if meas_raw.max() > 0 else 1.0
    meas_arr = meas_raw / meas_peak
    ymax = 1.08

    if mode == "auto":
        total_sim = sum(v for m in order for v in simulated[m])
        total_meas = sum(measured) * len(order)
        effective_mode = "sim_over" if total_sim >= total_meas else "sim_under"
    else:
        effective_mode = mode

    fig, axes = plt.subplots(2, 2, figsize=figsize)
    fig.patch.set_facecolor("white")

    x = np.arange(len(days))
    bar_width = 0.6

    for ax, model in zip(axes.flat, order):
        sim_raw = np.array(simulated[model], dtype=float)
        sim_peak = sim_raw.max() if sim_raw.max() > 0 else 1.0
        sim_arr = sim_raw / sim_peak
        color_sim = colors[model]

        if effective_mode == "sim_over":
            ax.bar(x, meas_arr, width=bar_width, color=COLORS["measured_solid"], zorder=2)
            excess = np.maximum(sim_arr - meas_arr, 0)
            ax.bar(x, excess, width=bar_width, bottom=meas_arr, color=color_sim, zorder=3)
            patch_meas = mpatches.Patch(color=COLORS["measured_solid"], label="Measured")
            patch_sim = mpatches.Patch(color=color_sim, label=f"Sim - {model}")
            ax.legend(handles=[patch_meas, patch_sim], loc="upper right", fontsize=8,
                      framealpha=0.95, edgecolor="#cccccc", borderpad=0.6)
        else:
            ax.bar(x, sim_arr, width=bar_width, color=color_sim, zorder=2)
            ax.bar(x, meas_arr, width=bar_width, color=COLORS["measured_light"], alpha=0.45,
                   zorder=3, edgecolor="#6A9AC4", linewidth=0.9)
            patch_sim = mpatches.Patch(color=color_sim, label="Simulated")
            patch_meas = mpatches.Patch(facecolor=COLORS["measured_light"], edgecolor="#6A9AC4",
                                        linewidth=0.8, label="Measured")
            ax.legend(handles=[patch_sim, patch_meas], loc="upper right", fontsize=8,
                      framealpha=0.95, edgecolor="#cccccc", borderpad=0.6)

        ax.set_title(f"{title_prefix} - {model}", fontsize=11, fontweight="bold", loc="left")
        ax.set_xlabel(x_label, fontsize=9)
        ax.set_ylabel("Daily Energy / own monthly peak", fontsize=9)
        ax.set_xlim(-0.7, len(days) - 0.3)
        ax.set_ylim(0, ymax)

        tick_positions = [i for i, d in enumerate(days) if int(d) % 2 == 1]
        tick_labels = [str(days[i]) for i in tick_positions]
        ax.set_xticks(tick_positions)
        ax.set_xticklabels(tick_labels, fontsize=8)
        ax.yaxis.set_tick_params(labelsize=8)
        ax.grid(axis="y", linestyle="--", linewidth=0.5, alpha=0.6, zorder=0)
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    plt.tight_layout(pad=2.0)
    return _fig_to_base64(fig)
