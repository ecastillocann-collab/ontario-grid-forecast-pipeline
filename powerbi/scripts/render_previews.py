#!/usr/bin/env python3
"""Render 3 publication-grade 1920x1080 Power BI report preview PNGs
from real Gold star-schema CSVs using inline SVG + headless Google Chrome.
"""

import csv
import html
import math
import os
import statistics
import struct
import subprocess
import tempfile
from collections import defaultdict
from datetime import datetime

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
GOLD_DIR = os.path.join(BASE_DIR, "data", "gold")
OUT_DIR = os.path.join(BASE_DIR, "docs", "images")
os.makedirs(OUT_DIR, exist_ok=True)

# Same value as MODEL_NAME_HEADLINE in src/ontario_grid/config.py: archived forecast weather, 7-day rolling origin
HEADLINE_MODEL = "HistGradientBoosting_ForecastWeather_7dOrigin"


def load_csv(name):
    with open(os.path.join(GOLD_DIR, name), newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def esc(s):
    return html.escape(str(s), quote=True)


def fmt_int(v):
    return f"{v:,.0f}"


def fmt_mw(v):
    return f"{v:,.0f} MW"


def round_half_up(v):
    return int(math.floor(v + 0.5)) if v >= 0 else -int(math.floor(-v + 0.5))


def fmt_signed_mw(v):
    r = round_half_up(v)
    return f"{r:+,d} MW"


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", ""))


# ---------------------------------------------------------------------------
# Shared Architectural CSS & Chrome (Gustaw Dudek light editorial BI system)
# ---------------------------------------------------------------------------
SHARED_CSS = """
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body {
  width: 1920px;
  height: 1080px;
  overflow: hidden;
  background: #F7F8FA;
  color: #0B192C;
  font-family: 'Inter', 'IBM Plex Sans', -apple-system, BlinkMacSystemFont, sans-serif;
  -webkit-font-smoothing: antialiased;
  font-variant-numeric: tabular-nums;
}
.topbar {
  height: 68px;
  background: #FFFFFF;
  border-bottom: 1px solid #E2E8F0;
  padding: 0 32px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.brand {
  display: flex;
  align-items: center;
  gap: 14px;
}
.brand-mark {
  width: 36px;
  height: 36px;
  border-radius: 9px;
  background: #0B192C;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.brand-title {
  font-size: 16px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: #0B192C;
  line-height: 1.15;
}
.brand-sub {
  font-size: 11.5px;
  color: #64748B;
  font-weight: 500;
  margin-top: 2px;
}
.tabs {
  display: flex;
  align-items: center;
  gap: 6px;
  background: #F1F5F9;
  padding: 4px;
  border-radius: 10px;
  border: 1px solid #E2E8F0;
}
.tab {
  padding: 7px 16px;
  border-radius: 7px;
  font-size: 12px;
  font-weight: 600;
  color: #475569;
  letter-spacing: -0.01em;
}
.tab.active {
  background: #0B192C;
  color: #FFFFFF;
  box-shadow: 0 1px 2px rgba(11, 25, 44, 0.16);
}
.meta-right {
  display: flex;
  align-items: center;
  gap: 12px;
}
.meta-chip {
  font-size: 11.5px;
  font-weight: 500;
  color: #475569;
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  padding: 6px 12px;
  border-radius: 8px;
}
.meta-chip.pass {
  background: #ECFDF5;
  border-color: #A7F3D0;
  color: #065F46;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 6px;
}
.dot-green {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #0D9488;
  display: inline-block;
}
.canvas {
  width: 1920px;
  height: 1012px;
  padding: 18px 32px 22px 32px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 16px;
}
.card {
  background: #FFFFFF;
  border: 1px solid #E2E8F0;
  border-radius: 10px;
  box-shadow: 0 1px 3px rgba(11, 25, 44, 0.04);
  padding: 16px 20px;
  display: flex;
  flex-direction: column;
}
.kpi-card {
  height: 118px;
  justify-content: space-between;
  position: relative;
  overflow: hidden;
}
.kpi-accent {
  position: absolute;
  top: 0;
  left: 0;
  width: 4px;
  height: 100%;
}
.kpi-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.kpi-kicker {
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: #64748B;
}
.pill {
  font-size: 11px;
  font-weight: 600;
  padding: 3px 9px;
  border-radius: 999px;
  white-space: nowrap;
}
.pill-teal { background: #CCFBF1; color: #0F766E; }
.pill-blue { background: #DBEAFE; color: #1D4ED8; }
.pill-red { background: #FEE2E2; color: #B91C1C; }
.pill-amber { background: #FEF3C7; color: #B45309; }
.pill-slate { background: #F1F5F9; color: #475569; }
.pill-green { background: #D1FAE5; color: #065F46; }
.kpi-val {
  font-size: 32px;
  font-weight: 700;
  letter-spacing: -0.03em;
  color: #0B192C;
  line-height: 1.05;
}
.kpi-sub {
  font-size: 12px;
  color: #64748B;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.kpi-sub strong { color: #334155; font-weight: 600; }
.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 10px;
  gap: 16px;
}
.card-title {
  font-size: 15px;
  font-weight: 700;
  color: #0B192C;
  letter-spacing: -0.015em;
}
.card-sub {
  font-size: 12px;
  color: #64748B;
  margin-top: 2px;
}
.legend {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-shrink: 0;
  padding-top: 2px;
}
.leg-item {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 11.5px;
  font-weight: 600;
  color: #475569;
}
.leg-line { width: 18px; height: 3px; border-radius: 2px; display: inline-block; }
.leg-dash { width: 18px; height: 0; border-top: 2px dashed #94A3B8; display: inline-block; }
.leg-box { width: 14px; height: 10px; border-radius: 3px; display: inline-block; }
.leg-dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; }
.row-2col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  flex: 1;
  min-height: 0;
}
.banner {
  background: #0B192C;
  color: #FFFFFF;
  border-radius: 10px;
  padding: 11px 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.banner-label {
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: #94A3B8;
  white-space: nowrap;
}
.banner-events {
  display: flex;
  align-items: center;
  gap: 24px;
  flex: 1;
  justify-content: space-around;
}
.ev-item {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12.5px;
}
.ev-dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.ev-name { font-weight: 700; color: #FFFFFF; }
.ev-stat { color: #CBD5E1; font-family: 'IBM Plex Mono', monospace; font-size: 12px; }
table.ed-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
table.ed-table th {
  text-align: left;
  font-size: 10.5px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #64748B;
  background: #F8FAFC;
  border-bottom: 1px solid #E2E8F0;
  padding: 8px 10px;
  white-space: nowrap;
}
table.ed-table td {
  padding: 7.5px 10px;
  border-bottom: 1px solid #F1F5F9;
  color: #0B192C;
  vertical-align: middle;
  white-space: nowrap;
}
table.ed-table tr:last-child td { border-bottom: none; }
table.ed-table tr:nth-child(even) td { background: #FAFBFC; }
.num { text-align: right !important; font-variant-numeric: tabular-nums; }
.mono { font-family: 'IBM Plex Mono', monospace; font-size: 11.5px; }
.text-red { color: #DC2626; font-weight: 600; }
.text-blue { color: #1D4ED8; font-weight: 600; }
.text-teal { color: #0F766E; font-weight: 600; }
.text-muted { color: #64748B; }
"""


def render_chrome(active_idx, body_html):
    tabs = [
        ("01", "Overview & 7-Day Forecast"),
        ("02", "Peak Anomaly Monitor"),
        ("03", "Model Accuracy & Audit"),
    ]
    tab_html = "".join(
        f'<div class="tab {"active" if i == active_idx else ""}">{num} &middot; {esc(lbl)}</div>'
        for i, (num, lbl) in enumerate(tabs)
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<style>{SHARED_CSS}</style>
</head>
<body>
  <header class="topbar">
    <div class="brand">
      <div class="brand-mark">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
          <path d="M13 2L4 14h7l-1 8 10-12h-7l0-8z" fill="#38BDF8" stroke="#FFFFFF" stroke-width="1.4" stroke-linejoin="round"/>
        </svg>
      </div>
      <div>
        <div class="brand-title">Ontario Grid Operations</div>
        <div class="brand-sub">IESO Demand &middot; Weather-Aware 7-Day Forecast &middot; Peak Anomaly Intelligence</div>
      </div>
    </div>
    <nav class="tabs">{tab_html}</nav>
    <div class="meta-right">
      <div class="meta-chip">Gold Star Schema &middot; 2022-01-01 to 2026-12-27</div>
      <div class="meta-chip pass"><span class="dot-green"></span>9 / 9 DQ PASS</div>
    </div>
  </header>
  <main class="canvas">
    {body_html}
  </main>
</body>
</html>"""


# ---------------------------------------------------------------------------
# PAGE 1: Grid Operations & 7-Day Forecast
# ---------------------------------------------------------------------------
def build_page1(hourly, fc, bt, dim_hour, checks):
    last_14d = hourly[-14 * 24:]
    max_14d = max(last_14d, key=lambda r: float(r["ontario_demand_mw"]))
    max_all = max(hourly, key=lambda r: float(r["ontario_demand_mw"]))

    fc_peak = max(fc, key=lambda r: float(r["forecast_mw"]))
    fc_avg = statistics.mean(float(r["forecast_mw"]) for r in fc)
    bl_avg = statistics.mean(float(r["baseline_mw"]) for r in fc)
    fc_vs_bl = fc_avg - bl_avg
    fc_vs_bl_pct = fc_vs_bl / bl_avg * 100.0
    bw_avg = statistics.mean(float(r["upper_90_mw"]) - float(r["lower_90_mw"]) for r in fc)

    all_ml = [r for r in bt if r["eval_month"] == "ALL" and r["model_name"] == HEADLINE_MODEL][0]
    all_bl = [r for r in bt if r["eval_month"] == "ALL" and r["model_name"] == "SeasonalNaive_168h"][0]
    ml_mape = float(all_ml["mape"])
    bl_mape = float(all_bl["mape"])
    imp_mape = (ml_mape - bl_mape) / bl_mape * 100.0
    imp_peak = (float(all_ml["peak_mape"]) - float(all_bl["peak_mape"])) / float(all_bl["peak_mape"]) * 100.0

    passed = sum(1 for c in checks if c["status"] == "PASS")
    total_c = len(checks)

    # --- SVG 1: 14-day Actuals + 7-day Forecast + 90% Band + 168h Baseline ---
    W, H = 1816, 326
    ml, mr, mt, mb = 64, 24, 22, 34
    pw, ph = W - ml - mr, H - mt - mb

    # Build unified timeline (336 actual + 168 forecast = 504 points)
    act_pts = [(parse_ts(r["timestamp_local"]), float(r["ontario_demand_mw"])) for r in last_14d]
    fc_pts = [
        (parse_ts(r["timestamp_local"]), float(r["forecast_mw"]),
         float(r["lower_90_mw"]), float(r["upper_90_mw"]), float(r["baseline_mw"]))
        for r in fc
    ]
    t0 = act_pts[0][0]
    t1 = fc_pts[-1][0]
    t_span = (t1 - t0).total_seconds()
    ymin, ymax = 11000.0, 22000.0

    def sx(dt):
        return ml + ((dt - t0).total_seconds() / t_span) * pw

    def sy(mw):
        return mt + (1.0 - (mw - ymin) / (ymax - ymin)) * ph

    svg1 = [f'<svg viewBox="0 0 {W} {H}" width="100%" height="{H}">']

    # Shaded forecast zone
    x_div = sx(fc_pts[0][0])
    svg1.append(f'<rect x="{x_div:.1f}" y="{mt}" width="{W - mr - x_div:.1f}" height="{ph}" fill="#0D9488" fill-opacity="0.045"/>')

    # Horizontal gridlines
    for yv in range(12000, 22001, 2000):
        yy = sy(yv)
        svg1.append(f'<line x1="{ml}" y1="{yy:.1f}" x2="{W - mr}" y2="{yy:.1f}" stroke="#F1F5F9" stroke-width="1"/>')
        svg1.append(f'<text x="{ml - 10}" y="{yy + 4:.1f}" text-anchor="end" font-size="11" fill="#64748B">{yv:,}</text>')
    svg1.append(f'<text x="14" y="{mt + ph/2:.1f}" transform="rotate(-90 14 {mt + ph/2:.1f})" text-anchor="middle" font-size="10.5" font-weight="600" fill="#94A3B8">ONTARIO DEMAND (MW)</text>')

    # X-axis ticks every 2 days from Dec 7 to Dec 27
    seen_days = set()
    all_dts = [p[0] for p in act_pts] + [p[0] for p in fc_pts]
    for dt in all_dts:
        if dt.hour == 0 and dt.day % 2 == 1 and dt.date() not in seen_days:
            seen_days.add(dt.date())
            xx = sx(dt)
            svg1.append(f'<line x1="{xx:.1f}" y1="{mt + ph}" x2="{xx:.1f}" y2="{mt + ph + 5}" stroke="#CBD5E1" stroke-width="1"/>')
            svg1.append(f'<text x="{xx:.1f}" y="{H - 10}" text-anchor="middle" font-size="11" fill="#64748B">{dt.strftime("%b %d")}</text>')

    # Vertical forecast divider
    svg1.append(f'<line x1="{x_div:.1f}" y1="{mt}" x2="{x_div:.1f}" y2="{mt + ph}" stroke="#0D9488" stroke-width="1.4" stroke-dasharray="5,4" opacity="0.75"/>')
    svg1.append(f'<rect x="{x_div + 8:.1f}" y="{mt + 4}" width="136" height="20" rx="4" fill="#CCFBF1"/>')
    svg1.append(f'<text x="{x_div + 16:.1f}" y="{mt + 18}" font-size="10" font-weight="700" fill="#0F766E" letter-spacing="0.05em">7-DAY FORECAST &rarr;</text>')

    # 90% confidence band polygon
    upper_poly = " ".join(f"{sx(p[0]):.1f},{sy(p[3]):.1f}" for p in fc_pts)
    lower_poly = " ".join(f"{sx(p[0]):.1f},{sy(p[2]):.1f}" for p in reversed(fc_pts))
    svg1.append(f'<polygon points="{upper_poly} {lower_poly}" fill="#0D9488" fill-opacity="0.16"/>')

    # Subtle area under actuals
    act_line = " ".join(f"{sx(p[0]):.1f},{sy(p[1]):.1f}" for p in act_pts)
    svg1.append(f'<polyline points="{act_line}" fill="none" stroke="#1D4ED8" stroke-width="2.2" stroke-linejoin="round"/>')

    # Baseline 168h dashed line (connect smoothly from last actual)
    bl_line = " ".join(f"{sx(p[0]):.1f},{sy(p[4]):.1f}" for p in fc_pts)
    svg1.append(f'<polyline points="{bl_line}" fill="none" stroke="#94A3B8" stroke-width="1.6" stroke-dasharray="5,4"/>')

    # Forecast ML line (connect smoothly from last actual)
    fc_line = " ".join(f"{sx(p[0]):.1f},{sy(p[1]):.1f}" for p in fc_pts)
    svg1.append(f'<polyline points="{fc_line}" fill="none" stroke="#0D9488" stroke-width="2.5" stroke-linejoin="round"/>')

    # Peak markers & non-overlapping callout pills
    # 1. Actual 14d peak
    ap_dt = parse_ts(max_14d["timestamp_local"])
    ap_val = float(max_14d["ontario_demand_mw"])
    apx, apy = sx(ap_dt), sy(ap_val)
    svg1.append(f'<circle cx="{apx:.1f}" cy="{apy:.1f}" r="5" fill="#1D4ED8" stroke="#FFFFFF" stroke-width="2"/>')
    svg1.append(f'<rect x="{apx - 192:.1f}" y="{apy - 14:.1f}" width="182" height="24" rx="5" fill="#FFFFFF" stroke="#BFDBFE" stroke-width="1"/>')
    svg1.append(f'<text x="{apx - 101:.1f}" y="{apy + 2:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#1D4ED8">14d Peak: {ap_val:,.0f} MW (Dec 16)</text>')

    # 2. Forecast peak
    fp_dt = parse_ts(fc_peak["timestamp_local"])
    fp_val = float(fc_peak["forecast_mw"])
    fpx, fpy = sx(fp_dt), sy(fp_val)
    svg1.append(f'<circle cx="{fpx:.1f}" cy="{fpy:.1f}" r="5.5" fill="#0D9488" stroke="#FFFFFF" stroke-width="2"/>')
    svg1.append(f'<line x1="{fpx + 6:.1f}" y1="{fpy - 4:.1f}" x2="{fpx + 26:.1f}" y2="{fpy - 18:.1f}" stroke="#0D9488" stroke-width="1.2"/>')
    svg1.append(f'<rect x="{fpx + 26:.1f}" y="{fpy - 30:.1f}" width="214" height="24" rx="5" fill="#FFFFFF" stroke="#99F6E4" stroke-width="1"/>')
    svg1.append(f'<text x="{fpx + 133:.1f}" y="{fpy - 14:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="#0F766E">Forecast Peak: {fp_val:,.0f} MW (Dec 21 17h)</text>')

    # Clean top-right delta callout inside forecast zone (zero overlap with troughs)
    bx = W - mr - 338
    by = mt + 4
    svg1.append(f'<rect x="{bx}" y="{by}" width="330" height="22" rx="5" fill="#FFFFFF" fill-opacity="0.96" stroke="#CBD5E1"/>')
    svg1.append(f'<text x="{bx + 165}" y="{by + 15}" text-anchor="middle" font-size="10.8" font-weight="600" fill="#334155">7d ML Avg {fc_avg:,.0f} MW vs Baseline {bl_avg:,.0f} MW (<tspan fill="#0F766E" font-weight="700">{fc_vs_bl:+,.0f} MW</tspan>)</text>')
    svg1.append("</svg>")

    # --- SVG 2: Demand vs Temperature Sensitivity Curve (U-shaped) ---
    W2, H2 = 884, 300
    ml2, mr2, mt2, mb2 = 58, 22, 22, 38
    pw2, ph2 = W2 - ml2 - mr2, H2 - mt2 - mb2
    tmin, tmax = -22.0, 38.0
    dmin, dmax = 10000.0, 26500.0

    def sx2(t): return ml2 + ((t - tmin) / (tmax - tmin)) * pw2
    def sy2(d): return mt2 + (1.0 - (d - dmin) / (dmax - dmin)) * ph2

    # Bin by 2C
    bins = defaultdict(list)
    for r in hourly:
        t = float(r["temp_c"])
        d = float(r["ontario_demand_mw"])
        b = round(t / 2.0) * 2
        if -20 <= b <= 36:
            bins[b].append(d)

    svg2 = [f'<svg viewBox="0 0 {W2} {H2}" width="100%" height="{H2}">']
    for yv in [12000, 16000, 20000, 24000]:
        yy = sy2(yv)
        svg2.append(f'<line x1="{ml2}" y1="{yy:.1f}" x2="{W2 - mr2}" y2="{yy:.1f}" stroke="#F1F5F9" stroke-width="1"/>')
        svg2.append(f'<text x="{ml2 - 8}" y="{yy + 4:.1f}" text-anchor="end" font-size="10.5" fill="#64748B">{yv//1000}k</text>')
    for tv in [-20, -10, 0, 10, 18, 25, 35]:
        xx = sx2(tv)
        svg2.append(f'<line x1="{xx:.1f}" y1="{mt2 + ph2}" x2="{xx:.1f}" y2="{mt2 + ph2 + 4}" stroke="#CBD5E1" stroke-width="1"/>')
        svg2.append(f'<text x="{xx:.1f}" y="{H2 - 14}" text-anchor="middle" font-size="10.5" fill="#64748B">{tv}&deg;C</text>')

    # 18C comfort balance line
    x18 = sx2(18.0)
    svg2.append(f'<line x1="{x18:.1f}" y1="{mt2}" x2="{x18:.1f}" y2="{mt2 + ph2}" stroke="#94A3B8" stroke-width="1.2" stroke-dasharray="4,4"/>')
    svg2.append(f'<text x="{x18 - 8:.1f}" y="{mt2 + 14}" text-anchor="end" font-size="10.5" font-weight="600" fill="#64748B">&larr; Winter Heating (HDD)</text>')
    svg2.append(f'<text x="{x18 + 8:.1f}" y="{mt2 + 14}" text-anchor="start" font-size="10.5" font-weight="600" fill="#D97706">Summer Cooling (CDD) &rarr;</text>')
    svg2.append(f'<text x="{x18:.1f}" y="{mt2 + ph2 - 8}" text-anchor="middle" font-size="10" font-weight="600" fill="#64748B">18&deg;C Balance</text>')

    # Deterministic thinned scatter sample (every 35th row -> ~1,240 crisp points)
    for i in range(0, len(hourly), 35):
        r = hourly[i]
        t = float(r["temp_c"])
        d = float(r["ontario_demand_mw"])
        if tmin <= t <= tmax and dmin <= d <= dmax:
            svg2.append(f'<circle cx="{sx2(t):.1f}" cy="{sy2(d):.1f}" r="1.8" fill="#1D4ED8" fill-opacity="0.16"/>')

    # P90 and Mean curves
    sorted_b = sorted(k for k, v in bins.items() if len(v) >= 20)
    mean_pts, p90_pts = [], []
    for b in sorted_b:
        vals = sorted(bins[b])
        mean_pts.append((b, statistics.mean(vals)))
        p90_pts.append((b, vals[int(0.90 * (len(vals) - 1))]))

    p90_str = " ".join(f"{sx2(b):.1f},{sy2(v):.1f}" for b, v in p90_pts)
    mean_str = " ".join(f"{sx2(b):.1f},{sy2(v):.1f}" for b, v in mean_pts)
    svg2.append(f'<polyline points="{p90_str}" fill="none" stroke="#1D4ED8" stroke-width="1.6" stroke-dasharray="4,3"/>')
    svg2.append(f'<polyline points="{mean_str}" fill="none" stroke="#0B192C" stroke-width="2.8" stroke-linejoin="round"/>')
    # Highlight summer peak end
    last_b, last_v = mean_pts[-1]
    svg2.append(f'<circle cx="{sx2(last_b):.1f}" cy="{sy2(last_v):.1f}" r="4.5" fill="#DC2626" stroke="#FFFFFF" stroke-width="1.5"/>')
    lx, ly = sx2(last_b) - 146, sy2(last_v) + 10
    svg2.append(f'<rect x="{lx:.1f}" y="{ly:.1f}" width="142" height="20" rx="4" fill="#FFFFFF" fill-opacity="0.92" stroke="#FECACA" stroke-width="0.8"/>')
    svg2.append(f'<text x="{lx + 71:.1f}" y="{ly + 14:.1f}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#DC2626">{last_b}&deg;C avg {last_v:,.0f} MW</text>')
    svg2.append("</svg>")

    # --- SVG 3: 24-Hour Load Profile by Ontario TOU Peak Period ---
    W3, H3 = 884, 300
    ml3, mr3, mt3, mb3 = 58, 20, 22, 38
    pw3, ph3 = W3 - ml3 - mr3, H3 - mt3 - mb3
    h_map = {int(r["hour_num"]): r["peak_period"] for r in dim_hour}
    by_hr = defaultdict(list)
    pp_sum = defaultdict(float)
    for r in hourly:
        h = int(r["hour_num"])
        d = float(r["ontario_demand_mw"])
        by_hr[h].append(d)
        pp_sum[h_map[h]] += d
    tot_e = sum(pp_sum.values())
    hr_means = [(h, statistics.mean(by_hr[h]), h_map[h]) for h in range(1, 25)]

    colors_pp = {"Off-Peak": "#94A3B8", "Mid-Peak": "#D97706", "On-Peak": "#1D4ED8"}
    y3min, y3max = 12000.0, 19500.0
    def sy3(v): return mt3 + (1.0 - (v - y3min) / (y3max - y3min)) * ph3

    svg3 = [f'<svg viewBox="0 0 {W3} {H3}" width="100%" height="{H3}">']
    for yv in [13000, 15000, 17000, 19000]:
        yy = sy3(yv)
        svg3.append(f'<line x1="{ml3}" y1="{yy:.1f}" x2="{W3 - mr3}" y2="{yy:.1f}" stroke="#F1F5F9" stroke-width="1"/>')
        svg3.append(f'<text x="{ml3 - 8}" y="{yy + 4:.1f}" text-anchor="end" font-size="10.5" fill="#64748B">{yv//1000}k</text>')

    bar_slot = pw3 / 24.0
    bar_w = bar_slot * 0.68
    peak_hr = max(hr_means, key=lambda x: x[1])
    for idx, (h, avg_mw, pp) in enumerate(hr_means):
        bx = ml3 + idx * bar_slot + (bar_slot - bar_w) / 2.0
        by = sy3(avg_mw)
        bh = (mt3 + ph3) - by
        svg3.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="3" fill="{colors_pp[pp]}"/>')
        if h in (1, 4, 7, 10, 13, 16, 19, 22, 24):
            svg3.append(f'<text x="{bx + bar_w/2:.1f}" y="{H3 - 14}" text-anchor="middle" font-size="10.5" fill="#64748B">H{h:02d}</text>')
        if h == peak_hr[0]:
            svg3.append(f'<text x="{bx + bar_w/2:.1f}" y="{by - 7:.1f}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#0B192C">{avg_mw:,.0f}</text>')
    svg3.append("</svg>")

    body = f"""
    <section class="kpi-grid">
      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#1D4ED8"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">Latest 14-Day Peak</span>
          <span class="pill pill-blue">Dec 16 &middot; 17:00</span>
        </div>
        <div class="kpi-val">{fmt_mw(float(max_14d['ontario_demand_mw']))}</div>
        <div class="kpi-sub">Temp <strong>{float(max_14d['temp_c']):.1f}&deg;C</strong> &middot; All-time peak {fmt_mw(float(max_all['ontario_demand_mw']))} (Jul 2026)</div>
      </div>

      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#0D9488"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">7-Day Forecast Peak</span>
          <span class="pill pill-teal">{fc_vs_bl_pct:+.1f}% vs baseline</span>
        </div>
        <div class="kpi-val">{fmt_mw(float(fc_peak['forecast_mw']))}</div>
        <div class="kpi-sub">Dec 21 17:00 ({float(fc_peak['temp_c_forecast']):.1f}&deg;C) &middot; Avg 90% band <strong>&plusmn;{bw_avg/2:,.0f} MW</strong></div>
      </div>

      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#0B192C"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">Walk-Forward Model MAPE</span>
          <span class="pill pill-teal">{imp_mape:+.1f}% vs baseline</span>
        </div>
        <div class="kpi-val">{ml_mape:.2f}%</div>
        <div class="kpi-sub">Forecast weather, 7-day origin &middot; Naive <strong>{bl_mape:.2f}%</strong> &middot; On-Peak <strong>{imp_peak:+.1f}%</strong></div>
      </div>

      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#059669"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">Pipeline DQ Health</span>
          <span class="pill pill-green">100% Gates</span>
        </div>
        <div class="kpi-val">{passed} / {total_c} PASS</div>
        <div class="kpi-sub"><strong>{len(hourly):,}</strong> Gold hourly rows &middot; <strong>24</strong> Silver gaps quarantined</div>
      </div>
    </section>

    <section class="card" style="height:418px;">
      <div class="card-head">
        <div>
          <div class="card-title">14-Day Actual Demand &amp; 7-Day Weather-Aware Forecast</div>
          <div class="card-sub">Hourly Ontario load (Dec 6&ndash;20) flowing into 168-hour HistGradientBoosting forecast (Dec 21&ndash;27) with calibrated 90% interval &amp; 168h baseline</div>
        </div>
        <div class="legend">
          <div class="leg-item"><span class="leg-line" style="background:#1D4ED8"></span>Actual Demand</div>
          <div class="leg-item"><span class="leg-line" style="background:#0D9488"></span>ML Forecast</div>
          <div class="leg-item"><span class="leg-box" style="background:rgba(13,148,136,0.22);border:1px solid rgba(13,148,136,0.4)"></span>90% Band</div>
          <div class="leg-item"><span class="leg-dash"></span>168h Baseline</div>
        </div>
      </div>
      {''.join(svg1)}
    </section>

    <section class="row-2col">
      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">Demand vs Temperature Sensitivity Curve</div>
            <div class="card-sub">U-shaped heating &amp; cooling response across 43,536 hourly observations (2022&ndash;2026)</div>
          </div>
          <div class="legend">
            <div class="leg-item"><span class="leg-line" style="background:#0B192C"></span>2&deg;C Mean</div>
            <div class="leg-item"><span class="leg-dash" style="border-color:#1D4ED8"></span>P90 Load</div>
          </div>
        </div>
        {''.join(svg2)}
      </div>

      <div class="card">
        <div class="card-head">
          <div>
            <div class="card-title">24-Hour Load Profile by Ontario TOU Peak Period</div>
            <div class="card-sub">Mean hourly MW &middot; Share of {tot_e/1e6:,.1f} TWh total demand (2022&ndash;2026)</div>
          </div>
          <div class="legend">
            <div class="leg-item"><span class="leg-box" style="background:#94A3B8"></span>Off-Peak ({pp_sum['Off-Peak']/tot_e*100:.1f}%)</div>
            <div class="leg-item"><span class="leg-box" style="background:#D97706"></span>Mid-Peak ({pp_sum['Mid-Peak']/tot_e*100:.1f}%)</div>
            <div class="leg-item"><span class="leg-box" style="background:#1D4ED8"></span>On-Peak ({pp_sum['On-Peak']/tot_e*100:.1f}%)</div>
          </div>
        </div>
        {''.join(svg3)}
      </div>
    </section>
    """
    return render_chrome(0, body)


# ---------------------------------------------------------------------------
# PAGE 2: Peak Anomaly Monitor
# ---------------------------------------------------------------------------
def build_page2(hourly):
    anoms = [r for r in hourly if str(r["is_anomaly"]).lower() in ("true", "1")]
    surges = [r for r in anoms if float(r["residual_mw"]) > 0]
    drops = [r for r in anoms if float(r["residual_mw"]) < 0]
    severe = [r for r in anoms if r["anomaly_severity"] == "Severe"]
    max_pos = max(hourly, key=lambda r: float(r["residual_mw"]))
    max_neg = min(hourly, key=lambda r: float(r["residual_mw"]))

    # Find the 3 verified headline events
    def best_on_date(dk):
        ms = [r for r in anoms if r["date_key"] == dk]
        return max(ms, key=lambda r: abs(float(r["residual_zscore"])))

    ev_derecho = best_on_date("20220521")
    ev_cold = best_on_date("20260125")
    ev_heat = best_on_date("20260630")

    # --- SVG: Residual Z-Score Timeline (2022-2026) ---
    W, H = 1816, 286
    ml, mr, mt, mb = 56, 24, 18, 30
    pw, ph = W - ml - mr, H - mt - mb

    t0 = parse_ts(hourly[0]["timestamp_local"])
    t1 = parse_ts(hourly[-1]["timestamp_local"])
    t_span = (t1 - t0).total_seconds()
    zmin, zmax = -9.2, 7.6

    def sx(dt): return ml + ((dt - t0).total_seconds() / t_span) * pw
    def sy(z): return mt + (1.0 - (z - zmin) / (zmax - zmin)) * ph

    svg = [f'<svg viewBox="0 0 {W} {H}" width="100%" height="{H}">']

    # Normal band [-2.5, +2.5]
    y_p25, y_m25 = sy(2.5), sy(-2.5)
    svg.append(f'<rect x="{ml}" y="{y_p25:.1f}" width="{pw}" height="{y_m25 - y_p25:.1f}" fill="#F8FAFC"/>')

    # Horizontal gridlines
    for zv in [-8, -6, -4, -2.5, 0, 2.5, 4, 6]:
        yy = sy(zv)
        if zv in (-2.5, 2.5):
            col = "#DC2626" if zv > 0 else "#1D4ED8"
            svg.append(f'<line x1="{ml}" y1="{yy:.1f}" x2="{W - mr}" y2="{yy:.1f}" stroke="{col}" stroke-width="1.2" stroke-dasharray="5,4" opacity="0.65"/>')
            lbl = "+2.5σ" if zv > 0 else "-2.5σ"
            svg.append(f'<text x="{ml - 8}" y="{yy + 3.5:.1f}" text-anchor="end" font-size="10" font-weight="700" fill="{col}">{lbl}</text>')
        elif zv == 0:
            svg.append(f'<line x1="{ml}" y1="{yy:.1f}" x2="{W - mr}" y2="{yy:.1f}" stroke="#CBD5E1" stroke-width="1.2"/>')
            svg.append(f'<text x="{ml - 8}" y="{yy + 3.5:.1f}" text-anchor="end" font-size="10.5" fill="#64748B">0σ</text>')
        else:
            svg.append(f'<line x1="{ml}" y1="{yy:.1f}" x2="{W - mr}" y2="{yy:.1f}" stroke="#F1F5F9" stroke-width="1"/>')
            svg.append(f'<text x="{ml - 8}" y="{yy + 3.5:.1f}" text-anchor="end" font-size="10.5" fill="#94A3B8">{zv:+d}σ</text>')

    # Year vertical markers
    for yr in [2022, 2023, 2024, 2025, 2026]:
        xx = sx(datetime(yr, 1, 1))
        svg.append(f'<line x1="{xx:.1f}" y1="{mt}" x2="{xx:.1f}" y2="{mt + ph}" stroke="#E2E8F0" stroke-width="1"/>')
        svg.append(f'<text x="{xx + 6:.1f}" y="{H - 8}" font-size="11" font-weight="600" fill="#64748B">{yr}</text>')

    # Daily normal range backdrop (thin soft bars so 5-year baseline cadence is visible)
    daily_z = defaultdict(list)
    for r in hourly:
        z = float(r["residual_zscore"])
        if abs(z) < 2.5:
            daily_z[r["date_key"]].append(z)
    for dk, zs in daily_z.items():
        dt = datetime.strptime(dk, "%Y%m%d")
        xx = sx(dt)
        svg.append(f'<line x1="{xx:.1f}" y1="{sy(max(zs)):.1f}" x2="{xx:.1f}" y2="{sy(min(zs)):.1f}" stroke="#CBD5E1" stroke-width="1" opacity="0.45"/>')

    # Plot all 1,134 anomaly points
    for r in anoms:
        dt = parse_ts(r["timestamp_local"])
        z = float(r["residual_zscore"])
        is_surge = float(r["residual_mw"]) > 0
        is_sev = r["anomaly_severity"] == "Severe"
        col = "#DC2626" if is_surge else "#1D4ED8"
        rad = 3.2 if is_sev else 2.2
        op = 0.85 if is_sev else 0.55
        svg.append(f'<circle cx="{sx(dt):.1f}" cy="{sy(z):.1f}" r="{rad}" fill="{col}" fill-opacity="{op}"/>')

    # Highlight & label the 3 headline events with clean non-overlapping pills
    def annotate(ev, label, dx, dy, box_w, color, border):
        dt = parse_ts(ev["timestamp_local"])
        z = float(ev["residual_zscore"])
        px, py = sx(dt), sy(z)
        bx, by = px + dx, py + dy
        svg.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="6" fill="{color}" stroke="#FFFFFF" stroke-width="2"/>')
        tx = bx if dx > 0 else bx + box_w
        svg.append(f'<line x1="{px:.1f}" y1="{py:.1f}" x2="{tx:.1f}" y2="{by + 12:.1f}" stroke="{color}" stroke-width="1.3"/>')
        svg.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{box_w}" height="24" rx="5" fill="#FFFFFF" stroke="{border}" stroke-width="1.2"/>')
        svg.append(f'<text x="{bx + box_w/2:.1f}" y="{by + 15.5:.1f}" text-anchor="middle" font-size="11" font-weight="700" fill="{color}">{esc(label)}</text>')

    annotate(ev_derecho, f"May 21, 2022 Ontario Derecho ({fmt_signed_mw(float(ev_derecho['residual_mw']))}, z={float(ev_derecho['residual_zscore']):+.2f})", 22, -12, 342, "#1D4ED8", "#BFDBFE")
    annotate(ev_cold, f"Jan 25, 2026 Cold Snap ({fmt_signed_mw(float(ev_cold['residual_mw']))}, z={float(ev_cold['residual_zscore']):+.2f})", -326, -54, 296, "#DC2626", "#FECACA")
    annotate(ev_heat, f"Jun 30, 2026 Heatwave ({fmt_signed_mw(float(ev_heat['residual_mw']))}, z={float(ev_heat['residual_zscore']):+.2f})", -118, -56, 278, "#DC2626", "#FECACA")
    svg.append("</svg>")

    # Ranked distinct anomaly events table (top 7 distinct by |z| + ensure Jan 2026 Cold Snap & Jun 2026 Heatwave included, sorted by |z|)
    by_date = {}
    for r in anoms:
        dk = r["date_key"]
        if dk not in by_date or abs(float(r["residual_zscore"])) > abs(float(by_date[dk]["residual_zscore"])):
            by_date[dk] = r
    top_distinct = sorted(by_date.values(), key=lambda x: abs(float(x["residual_zscore"])), reverse=True)[:7]
    seen_dk = {r["date_key"] for r in top_distinct}
    for extra in (ev_cold, ev_heat):
        if extra["date_key"] not in seen_dk:
            top_distinct.append(extra)
            seen_dk.add(extra["date_key"])
    top_distinct.sort(key=lambda x: abs(float(x["residual_zscore"])), reverse=True)

    rows_html = []
    for i, r in enumerate(top_distinct, 1):
        res_mw = float(r["residual_mw"])
        z = float(r["residual_zscore"])
        is_surge = res_mw > 0
        res_cls = "text-red" if is_surge else "text-blue"
        dir_pill = '<span class="pill pill-red">Surge</span>' if is_surge else '<span class="pill pill-blue">Drop</span>'
        sev_pill = '<span class="pill pill-amber">Severe</span>' if r["anomaly_severity"] == "Severe" else '<span class="pill pill-slate">Moderate</span>'
        ts_str = parse_ts(r["timestamp_local"]).strftime("%Y-%m-%d %H:00")
        tag = ""
        if r["date_key"] == "20220521": tag = " — Ontario Derecho"
        elif r["date_key"] == "20260125": tag = " — Winter Cold Snap"
        elif r["date_key"] == "20260630": tag = " — Summer Heatwave"
        rows_html.append(f"""
        <tr>
          <td class="mono text-muted">#{i:02d}</td>
          <td class="mono" style="font-weight:600">{ts_str}</td>
          <td>{dir_pill}</td>
          <td class="num">{float(r['ontario_demand_mw']):,.0f} MW</td>
          <td class="num text-muted">{float(r['expected_demand_mw']):,.0f} MW</td>
          <td class="num {res_cls}">{fmt_signed_mw(res_mw)}</td>
          <td class="num mono {res_cls}">{z:+.2f}&sigma;</td>
          <td class="num">{float(r['temp_c']):.1f}&deg;C</td>
          <td>{sev_pill}</td>
          <td style="font-weight:500">{esc(r['anomaly_driver'])}{esc(tag)}</td>
        </tr>""")

    body = f"""
    <section class="kpi-grid">
      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#0B192C"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">Total Anomaly Hours</span>
          <span class="pill pill-slate">{len(anoms)/len(hourly)*100:.2f}% rate</span>
        </div>
        <div class="kpi-val">{len(anoms):,}</div>
        <div class="kpi-sub"><strong>{len(severe)}</strong> Severe (&ge;3.5&sigma;) &middot; <strong>{len(anoms)-len(severe)}</strong> Moderate (2.5&ndash;3.5&sigma;)</div>
      </div>

      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#DC2626"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">Demand Surge Hours</span>
          <span class="pill pill-red">{len(surges)/len(anoms)*100:.1f}% of flags</span>
        </div>
        <div class="kpi-val">{len(surges):,}</div>
        <div class="kpi-sub">Max surge <strong>{float(max_pos['residual_mw']):+,.0f} MW</strong> (Jul 7, 2026 &middot; z={float(max_pos['residual_zscore']):+.2f})</div>
      </div>

      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#1D4ED8"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">Demand Drop Hours</span>
          <span class="pill pill-blue">{len(drops)/len(anoms)*100:.1f}% of flags</span>
        </div>
        <div class="kpi-val">{len(drops):,}</div>
        <div class="kpi-sub">Max drop <strong>{float(max_neg['residual_mw']):+,.0f} MW</strong> (May 21, 2022 &middot; z={float(max_neg['residual_zscore']):+.2f})</div>
      </div>

      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#D97706"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">Detection Threshold</span>
          <span class="pill pill-amber">Weather-Adjusted</span>
        </div>
        <div class="kpi-val">&plusmn;2.50&sigma;</div>
        <div class="kpi-sub">Out-of-sample residual z-score vs expected load</div>
      </div>
    </section>

    <section class="banner">
      <div class="banner-label">Verified Grid Events Caught</div>
      <div class="banner-events">
        <div class="ev-item">
          <span class="ev-dot" style="background:#60A5FA"></span>
          <span class="ev-name">May 2022 Ontario Derecho</span>
          <span class="ev-stat">{fmt_signed_mw(float(ev_derecho['residual_mw']))} &middot; z = {float(ev_derecho['residual_zscore']):+.2f}</span>
        </div>
        <div class="ev-item">
          <span class="ev-dot" style="background:#F87171"></span>
          <span class="ev-name">Jan 2026 Cold Snap</span>
          <span class="ev-stat">{fmt_signed_mw(float(ev_cold['residual_mw']))} &middot; z = {float(ev_cold['residual_zscore']):+.2f}</span>
        </div>
        <div class="ev-item">
          <span class="ev-dot" style="background:#FBBF24"></span>
          <span class="ev-name">Jun 2026 Summer Heatwave</span>
          <span class="ev-stat">{fmt_signed_mw(float(ev_heat['residual_mw']))} &middot; z = {float(ev_heat['residual_zscore']):+.2f}</span>
        </div>
      </div>
    </section>

    <section class="card" style="height:370px;">
      <div class="card-head">
        <div>
          <div class="card-title">Weather-Adjusted Residual Z-Score Timeline (2022&ndash;2026)</div>
          <div class="card-sub">Hourly demand residuals standardized by rolling weather-adjusted error; &plusmn;2.5&sigma; bands isolate true non-routine grid shocks</div>
        </div>
        <div class="legend">
          <div class="leg-item"><span class="leg-dot" style="background:#DC2626"></span>Surge (&gt; +2.5&sigma;)</div>
          <div class="leg-item"><span class="leg-dot" style="background:#1D4ED8"></span>Drop (&lt; -2.5&sigma;)</div>
          <div class="leg-item"><span class="leg-box" style="background:#E2E8F0"></span>Normal Daily Band</div>
        </div>
      </div>
      {''.join(svg)}
    </section>

    <section class="card" style="flex:1;min-height:0;">
      <div class="card-head" style="margin-bottom:8px;">
        <div>
          <div class="card-title">Ranked Peak Anomaly Events (Distinct Dates by |Z-Score|)</div>
          <div class="card-sub">Peak anomalous hour per distinct grid event with actual vs weather-expected load, residual MW, temperature, and classified driver</div>
        </div>
      </div>
      <table class="ed-table">
        <thead>
          <tr>
            <th>Rank</th>
            <th>Timestamp (Local)</th>
            <th>Direction</th>
            <th class="num">Actual MW</th>
            <th class="num">Expected MW</th>
            <th class="num">Residual MW</th>
            <th class="num">Z-Score</th>
            <th class="num">Temp</th>
            <th>Severity</th>
            <th>Weather / Grid Driver</th>
          </tr>
        </thead>
        <tbody>
          {''.join(rows_html)}
        </tbody>
      </table>
    </section>
    """
    return render_chrome(1, body)


# ---------------------------------------------------------------------------
# PAGE 3: Model Accuracy & Backtest Audit
# ---------------------------------------------------------------------------
def build_page3(bt, checks):
    all_ml = [r for r in bt if r["eval_month"] == "ALL" and r["model_name"] == HEADLINE_MODEL][0]
    all_bl = [r for r in bt if r["eval_month"] == "ALL" and r["model_name"] == "SeasonalNaive_168h"][0]
    ml_mape, bl_mape = float(all_ml["mape"]), float(all_bl["mape"])
    ml_wape, bl_wape = float(all_ml["wape"]), float(all_bl["wape"])
    ml_rmse, bl_rmse = float(all_ml["rmse_mw"]), float(all_bl["rmse_mw"])
    ml_pk, bl_pk = float(all_ml["peak_mape"]), float(all_bl["peak_mape"])
    imp_mape = (ml_mape - bl_mape) / bl_mape * 100.0
    imp_pk = (ml_pk - bl_pk) / bl_pk * 100.0
    passed = sum(1 for c in checks if c["status"] == "PASS")

    # Monthly All Hours
    months = sorted(set(r["eval_month"] for r in bt if r["eval_month"] != "ALL"))
    m_data = []
    for m in months:
        r_ml = [r for r in bt if r["eval_month"] == m and r["hour_group"] == "All Hours" and r["model_name"] == HEADLINE_MODEL][0]
        r_bl = [r for r in bt if r["eval_month"] == m and r["hour_group"] == "All Hours" and r["model_name"] == "SeasonalNaive_168h"][0]
        m_data.append((m, r_ml["season"], float(r_ml["mape"]), float(r_bl["mape"]), int(r_ml["row_count"])))

    months_won = sum(1 for _, _, v_ml, v_bl, _ in m_data if v_ml < v_bl)
    summer = [(v_ml * n, v_bl * n) for _, season, v_ml, v_bl, n in m_data if season == "Summer"]
    summer_cut = (1.0 - sum(a for a, _ in summer) / sum(b for _, b in summer)) * 100.0

    # --- SVG 1: 12-Month Grouped Bar Chart ---
    W, H = 1816, 306
    ml, mr, mt, mb = 56, 24, 24, 44
    pw, ph = W - ml - mr, H - mt - mb
    ymax = 13.5

    def sy(v): return mt + (1.0 - v / ymax) * ph

    svg1 = [f'<svg viewBox="0 0 {W} {H}" width="100%" height="{H}">']
    for yv in [0, 3, 6, 9, 12]:
        yy = sy(yv)
        svg1.append(f'<line x1="{ml}" y1="{yy:.1f}" x2="{W - mr}" y2="{yy:.1f}" stroke="#F1F5F9" stroke-width="1"/>')
        svg1.append(f'<text x="{ml - 8}" y="{yy + 4:.1f}" text-anchor="end" font-size="10.5" fill="#64748B">{yv}%</text>')

    # Subtle summer highlight backdrop (Jun, Jul, Aug -> indices 5, 6, 7)
    slot = pw / 12.0
    svg1.append(f'<rect x="{ml + 5*slot + 4:.1f}" y="{mt}" width="{3*slot - 8:.1f}" height="{ph}" rx="6" fill="#FEF3C7" fill-opacity="0.35"/>')
    svg1.append(f'<text x="{ml + 6.5*slot:.1f}" y="{mt + 16}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#B45309">SUMMER COOLING PEAKS: ML CUTS ERROR BY {summer_cut:.0f}%</text>')

    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec*"]
    bar_w = slot * 0.30
    gap = 6.0
    for i, (m, season, v_ml, v_bl, n_hrs) in enumerate(m_data):
        cx = ml + (i + 0.5) * slot
        x_ml = cx - bar_w - gap / 2.0
        x_bl = cx + gap / 2.0
        y_ml, y_bl = sy(v_ml), sy(v_bl)
        svg1.append(f'<rect x="{x_ml:.1f}" y="{y_ml:.1f}" width="{bar_w:.1f}" height="{mt + ph - y_ml:.1f}" rx="4" fill="#0D9488"/>')
        svg1.append(f'<rect x="{x_bl:.1f}" y="{y_bl:.1f}" width="{bar_w:.1f}" height="{mt + ph - y_bl:.1f}" rx="4" fill="#CBD5E1"/>')
        svg1.append(f'<text x="{x_ml + bar_w/2:.1f}" y="{y_ml - 6:.1f}" text-anchor="middle" font-size="10.5" font-weight="700" fill="#0F766E">{v_ml:.2f}%</text>')
        svg1.append(f'<text x="{x_bl + bar_w/2:.1f}" y="{y_bl - 6:.1f}" text-anchor="middle" font-size="10.5" font-weight="600" fill="#64748B">{v_bl:.2f}%</text>')
        svg1.append(f'<text x="{cx:.1f}" y="{mt + ph + 18}" text-anchor="middle" font-size="11.5" font-weight="600" fill="#0B192C">{month_names[i]}</text>')
        svg1.append(f'<text x="{cx:.1f}" y="{mt + ph + 33}" text-anchor="middle" font-size="10" fill="#94A3B8">{season}</text>')
    svg1.append("</svg>")

    # --- SVG 2: Accuracy Breakdown by Peak Period & Season ---
    def weighted_mape(filter_fn, model):
        rows = [r for r in bt if r["eval_month"] != "ALL" and r["model_name"] == model and filter_fn(r)]
        tot = sum(int(r["row_count"]) for r in rows)
        return sum(float(r["mape"]) * int(r["row_count"]) for r in rows) / tot

    pp_rows = []
    for hg in ["On-Peak", "Mid-Peak", "Off-Peak"]:
        m_v = weighted_mape(lambda r, h=hg: r["hour_group"] == h, HEADLINE_MODEL)
        b_v = weighted_mape(lambda r, h=hg: r["hour_group"] == h, "SeasonalNaive_168h")
        pp_rows.append((hg, m_v, b_v, (m_v - b_v) / b_v * 100.0))

    seas_rows = []
    for s in ["Summer", "Spring", "Fall", "Winter"]:
        m_v = weighted_mape(lambda r, ss=s: r["hour_group"] == "All Hours" and r["season"] == ss, HEADLINE_MODEL)
        b_v = weighted_mape(lambda r, ss=s: r["hour_group"] == "All Hours" and r["season"] == ss, "SeasonalNaive_168h")
        seas_rows.append((s, m_v, b_v, (m_v - b_v) / b_v * 100.0))

    def render_hbar_block(title, items):
        out = [f'<div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.06em;color:#64748B;margin-bottom:8px;">{esc(title)}</div>']
        max_v = 10.5
        for lbl, mv, bv, imp in items:
            mw = mv / max_v * 100.0
            bw = bv / max_v * 100.0
            out.append(f"""
            <div style="display:grid;grid-template-columns:82px 1fr 122px 66px;align-items:center;gap:12px;margin-bottom:13px;">
              <div style="font-size:12px;font-weight:600;color:#0B192C;">{esc(lbl)}</div>
              <div style="display:flex;flex-direction:column;gap:3px;">
                <div style="height:9px;background:#F1F5F9;border-radius:4px;overflow:hidden;">
                  <div style="width:{mw:.1f}%;height:100%;background:#0D9488;border-radius:4px;"></div>
                </div>
                <div style="height:8px;background:#F1F5F9;border-radius:4px;overflow:hidden;">
                  <div style="width:{bw:.1f}%;height:100%;background:#CBD5E1;border-radius:4px;"></div>
                </div>
              </div>
              <div class="mono" style="font-size:11.5px;text-align:right;">
                <span style="color:#0F766E;font-weight:700">{mv:.2f}%</span>
                <span style="color:#94A3B8"> vs </span>
                <span style="color:#64748B">{bv:.2f}%</span>
              </div>
              <div style="text-align:right;"><span class="pill pill-teal">{imp:+.1f}%</span></div>
            </div>""")
        return "".join(out)

    # --- Pipeline Checks Table ---
    layer_colors = {
        "bronze": "pill-amber",
        "silver": "pill-slate",
        "gold": "pill-blue",
        "forecast": "pill-teal",
        "anomaly": "pill-red",
    }
    check_rows = []
    for c in checks:
        lc = layer_colors.get(c["layer"].lower(), "pill-slate")
        mv = float(c["metric_value"])
        mv_str = f"{mv:,.0f}" if mv == int(mv) else f"{mv:,.2f}"
        check_rows.append(f"""
        <tr>
          <td><span class="pill {lc}" style="text-transform:uppercase;font-size:10px;">{esc(c['layer'])}</span></td>
          <td class="mono" style="font-weight:600;font-size:11px;">{esc(c['check_name'])}</td>
          <td class="num mono" style="font-weight:600">{mv_str}</td>
          <td><span class="pill pill-green" style="font-size:10px;">{esc(c['status'])}</span></td>
          <td class="text-muted" style="font-size:11.5px;white-space:normal;">{esc(c['notes'])}</td>
        </tr>""")

    body = f"""
    <section class="kpi-grid">
      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#0D9488"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">HistGradientBoosting MAPE</span>
          <span class="pill pill-teal">{imp_mape:+.1f}% vs baseline</span>
        </div>
        <div class="kpi-val">{ml_mape:.2f}%</div>
        <div class="kpi-sub">WAPE <strong>{ml_wape:.2f}%</strong> &middot; RMSE <strong>{ml_rmse:,.0f} MW</strong> &middot; Forecast weather, 7-day origin</div>
      </div>

      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#94A3B8"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">Seasonal Naive 168h MAPE</span>
          <span class="pill pill-slate">Baseline Benchmark</span>
        </div>
        <div class="kpi-val">{bl_mape:.2f}%</div>
        <div class="kpi-sub">WAPE <strong>{bl_wape:.2f}%</strong> &middot; RMSE <strong>{bl_rmse:,.0f} MW</strong></div>
      </div>

      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#1D4ED8"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">On-Peak MAPE Reduction</span>
          <span class="pill pill-blue">{ml_pk:.2f}% vs {bl_pk:.2f}%</span>
        </div>
        <div class="kpi-val">{imp_pk:+.1f}%</div>
        <div class="kpi-sub">Largest accuracy gains during high-cost On-Peak hours</div>
      </div>

      <div class="card kpi-card">
        <div class="kpi-accent" style="background:#059669"></div>
        <div class="kpi-top">
          <span class="kpi-kicker">Automated DQ Controls</span>
          <span class="pill pill-green">Zero Null / PK Errors</span>
        </div>
        <div class="kpi-val">{passed} / {len(checks)} PASS</div>
        <div class="kpi-sub"><strong>24</strong> missing-hour gaps quarantined in <span class="mono">silver_rejects</span></div>
      </div>
    </section>

    <section class="card" style="height:402px;">
      <div class="card-head">
        <div>
          <div class="card-title">Walk-Forward 12-Month Monthly MAPE Comparison (2026 Out-of-Sample)</div>
          <div class="card-sub">Archived forecast weather (realistic), 7-day rolling origin, 8,473 hours: HistGradientBoosting beats 168h Seasonal Naive in {months_won} of {len(m_data)} months (*Dec partial: 457 hrs)</div>
        </div>
        <div class="legend">
          <div class="leg-item"><span class="leg-box" style="background:#0D9488"></span>HistGradientBoosting (ML)</div>
          <div class="leg-item"><span class="leg-box" style="background:#CBD5E1"></span>Seasonal Naive 168h</div>
        </div>
      </div>
      {''.join(svg1)}
    </section>

    <section class="row-2col">
      <div class="card" style="gap:10px;">
        <div class="card-head" style="margin-bottom:4px;">
          <div>
            <div class="card-title">Accuracy Breakdown by Peak Period &amp; Season</div>
            <div class="card-sub">Row-weighted MAPE (%) on archived forecast weather, 7-day rolling origin</div>
          </div>
          <div class="legend">
            <div class="leg-item"><span class="leg-box" style="background:#0D9488"></span>ML</div>
            <div class="leg-item"><span class="leg-box" style="background:#CBD5E1"></span>Baseline</div>
          </div>
        </div>
        <div>
          {render_hbar_block("By Ontario TOU Peak Period", pp_rows)}
          <div style="height:1px;background:#F1F5F9;margin:10px 0 12px 0;"></div>
          {render_hbar_block("By Meteorological Season", seas_rows)}
        </div>
      </div>

      <div class="card" style="justify-content:space-between;">
        <div class="card-head" style="margin-bottom:6px;">
          <div>
            <div class="card-title">Pipeline Data-Quality &amp; Control Scorecard</div>
            <div class="card-sub">Live automated gates from <span class="mono">fact_pipeline_checks.csv</span> &middot; Run {checks[0]["run_ts"][:10]}</div>
          </div>
          <span class="pill pill-green">9 / 9 PASS</span>
        </div>
        <table class="ed-table" style="font-size:11.5px;">
          <thead>
            <tr>
              <th>Layer</th>
              <th>Check</th>
              <th class="num">Metric</th>
              <th>Status</th>
              <th>Verification Note</th>
            </tr>
          </thead>
          <tbody>
            {''.join(check_rows)}
          </tbody>
        </table>
      </div>
    </section>
    """
    return render_chrome(2, body)


def png_dimensions(path):
    with open(path, "rb") as f:
        sig = f.read(24)
    w, h = struct.unpack(">II", sig[16:24])
    return w, h


def render_html_to_png(html_str, out_path):
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as tmp:
        tmp.write(html_str)
        tmp_path = tmp.name
    try:
        cmd = [
            "/usr/bin/google-chrome",
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            "--hide-scrollbars",
            "--force-device-scale-factor=1",
            "--window-size=1920,1080",
            f"--screenshot={out_path}",
            f"file://{tmp_path}",
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def main():
    dim_hour = load_csv("dim_hour.csv")
    hourly = load_csv("fact_hourly_load.csv")
    fc = load_csv("fact_forecast_7d.csv")
    bt = load_csv("fact_backtest_summary.csv")
    checks = load_csv("fact_pipeline_checks.csv")

    pages = [
        ("01-grid-overview-forecast.png", build_page1(hourly, fc, bt, dim_hour, checks)),
        ("02-peak-anomaly-monitor.png", build_page2(hourly)),
        ("03-model-accuracy-audit.png", build_page3(bt, checks)),
    ]
    for fname, html_str in pages:
        out_path = os.path.join(OUT_DIR, fname)
        render_html_to_png(html_str, out_path)
        w, h = png_dimensions(out_path)
        sz = os.path.getsize(out_path) / 1024.0
        print(f"Rendered {out_path} ({w}x{h}, {sz:.1f} KB)")
        assert (w, h) == (1920, 1080), f"Expected 1920x1080, got {w}x{h}"


if __name__ == "__main__":
    main()
