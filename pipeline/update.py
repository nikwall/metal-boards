#!/usr/bin/env python3
"""The silver and palladium boards: data pipeline.

Fetches the free public data streams once, then builds one board per metal:
data/silver/board.json and data/palladium/board.json (same layout, read by the same page code).

    python pipeline/update.py            fetch, compute, write
    python pipeline/update.py --offline  rebuild from the cache only
    python pipeline/update.py --record   also log today's forecasts in data/<metal>/forecasts.json
                                         (the scheduled GitHub run does this; local runs only display them)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys

import numpy as np
import pandas as pd

import forecast
import sources as S
from sources import STATUS, TODAY, asof, dates, pctile, r, s_of, since_text, ols_nw

ROOT = S.ROOT
STATIC = ROOT / "data" / "static"
Z90 = 1.645
T90 = 1.66
ERP = 0.04  # assumed equity premium over Treasury bills for the MSCI World reference path

METALS = {
    "silver": {
        "name": "Silver", "sym": "SI=F", "iv": "^VXSLV", "cftc": "084691", "curve": ("SI", "CMX", (1, 3, 5, 7, 9, 12)),
        "source": "COMEX front-month silver futures, daily close (Yahoo Finance)", "nd": 2,
        "iv_name": "Cboe silver ETF volatility index (VXSLV)",
        "countries": [("MEX", "Mexico"), ("PER", "Peru"), ("CHN", "China")],
    },
    "palladium": {
        "name": "Palladium", "sym": "PA=F", "iv": None, "cftc": "075651", "curve": ("PA", "NYM", (3, 6, 9, 12)),
        "source": "NYMEX front-month palladium futures, daily close (Yahoo Finance)", "nd": 0,
        "iv_name": None,
        "countries": [("RUS", "Russia"), ("ZAF", "South Africa"), ("UKR", "Ukraine")],
    },
}


# --------------------------------------------------------------------------- series shaping

def mixed(s: pd.Series, nd: int = 2) -> dict:
    """Weekly closes before the last three years, daily closes after: enough for every range."""
    cut = s.index[-1] - pd.DateOffset(years=3)
    old = s[s.index < cut].resample("W-FRI").last().dropna()
    old.index = [s[s.index <= d].index[-1] for d in old.index]
    x = pd.concat([old, s[s.index >= cut]])
    x = x[~x.index.duplicated(keep="last")]
    return {"t": dates(x.index), "v": [r(v, nd) for v in x.values]}


def hist(s: pd.Series, years=5, nd=2) -> dict:
    h = s[s.index >= s.index[-1] - pd.DateOffset(years=years)]
    w = h.resample("W-FRI").last().dropna()
    if len(w) and w.index[-1] < h.index[-1]:
        w = pd.concat([w, h.iloc[-1:]])
    w.index = w.index.where(w.index <= h.index[-1], h.index[-1])
    return {"t": dates(w.index), "v": [r(v, nd) for v in w.values]}


def monthly_hist(s: pd.Series, years=10, nd=2) -> dict:
    h = s[s.index >= s.index[-1] - pd.DateOffset(years=years)]
    return {"t": dates(h.index), "v": [r(v, nd) for v in h.values]}


def spark(s: pd.Series, nd=2, years=1) -> list:
    h = s[s.index >= s.index[-1] - pd.DateOffset(years=years)]
    step = max(1, len(h) // 120)
    return [r(v, nd) for v in h.values[::step]] + ([r(h.values[-1], nd)] if (len(h) - 1) % step else [])


def price_block(s: pd.Series, nd: int) -> dict:
    last = float(s.iloc[-1])
    ref = {
        "d1": float(s.iloc[-2]),
        "w1": asof(s, s.index[-1] - pd.Timedelta(days=7)),
        "m1": asof(s, s.index[-1] - pd.DateOffset(months=1)),
        "ytd": asof(s, pd.Timestamp(year=s.index[-1].year, month=1, day=1) - pd.Timedelta(days=1)),
        "y1": asof(s, s.index[-1] - pd.DateOffset(years=1)),
        "y5": asof(s, s.index[-1] - pd.DateOffset(years=5)),
    }
    ath_d = s.idxmax()
    return {"last": r(last, nd), "date": s.index[-1].strftime("%Y-%m-%d"),
            "chg": {k: r(100 * (last / v - 1), 1) for k, v in ref.items()},
            "ath": r(s.max(), nd), "ath_date": ath_d.strftime("%Y-%m-%d"),
            "dd": r(100 * (last / s.max() - 1), 1)}


def rel30(x: pd.Series):
    """30-day mean and its ratio to the 3-year median of the daily series."""
    m30 = x.rolling(30, min_periods=20).mean().dropna()
    base = x[x.index >= x.index[-1] - pd.DateOffset(years=3)].median()
    return m30, float(m30.iloc[-1] / base)


def fmt_date(ts) -> str:
    ts = pd.Timestamp(ts)
    return f"{ts.day} {ts.strftime('%b %Y')}"


def money(x, nd=0):
    return f"${x:,.{nd}f}"


# --------------------------------------------------------------------------- shared fetch

def fetch_all(offline: bool) -> dict:
    c = S.cached
    D = {
        "gold": s_of(c("gold_gc", S.yahoo("GC=F"), offline, full=True)),
        "silver": s_of(c("silver_si", S.yahoo("SI=F"), offline, full=True)),
        "palladium": s_of(c("palladium_pa", S.yahoo("PA=F"), offline, full=True)),
        "platinum": s_of(c("platinum_pl", S.yahoo("PL=F"), offline, full=True)),
        "copper": s_of(c("copper_hg", S.yahoo("HG=F"), offline, full=True)),
        "msci": s_of(c("msci_world", S.yahoo("^990100-USD-STRD"), offline, full=True)),
        "vix": s_of(c("vix", S.yahoo("^VIX"), offline, full=True)),
        "gvz": s_of(c("gvz", S.yahoo("^GVZ"), offline, full=True)),
        "vxslv": s_of(c("vxslv", S.yahoo("^VXSLV"), offline, full=True)),
        "zar": s_of(c("usdzar", S.yahoo("ZAR=X"), offline, full=True)),
        "nom10": s_of(c("ust_nom10", S.treasury("nominal", "10 YR", 2000), offline)),
        "real10": s_of(c("ust_real10", S.treasury("real", "10 YR", 2003), offline)),
        "y2": s_of(c("ust_nom2", S.treasury("nominal", "2 YR", 2000), offline)),
        "bill": s_of(c("ust_3m", S.treasury("nominal", "3 MO", 2000), offline)),
        "dollar": s_of(c("fed_broad_dollar", S.fed_broad_dollar, offline)),
        "gpr": c("gpr_daily", S.gpr_daily, offline, full=True),
        "gprm": c("gpr_monthly", S.gpr_monthly, offline, full=True),
        "tpu": s_of(c("tpu_daily", S.tpu_daily, offline, full=True)),
        "cot_silver": c("cftc_silver", S.cftc("084691"), offline),
        "cot_palladium": c("cftc_palladium", S.cftc("075651"), offline),
        "stocks_silver": c("cme_stocks_silver", S.cme_stocks("silver"), offline),
        "stocks_palladium": c("cme_stocks_palladium", S.cme_stocks("palladium"), offline),
        "cars": s_of(c("bea_light_vehicles", S.bea_light_vehicles, offline, full=True)),
    }
    D["be10"] = (D["nom10"] - D["real10"]).dropna()
    return D


def snapshots(offline: bool, prev: dict) -> dict:
    """Things read fresh on every run without a kept history: curves, surveys, the gold board's fan."""
    if offline:
        return prev.get("_snap", {})
    out: dict = {}
    for key, fn in (("nomc", lambda: S.treasury_curve_latest("nominal")), ("realc", lambda: S.treasury_curve_latest("real")),
                    ("move", lambda: S.yahoo_last("^MOVE")), ("sep", S.fomc_sep), ("spf", S.spf_tbond),
                    ("gold_fan", S.gold_board_forecast),
                    ("curve_silver", lambda: S.futures_curve("SI", "CMX", (1, 3, 5, 7, 9, 12))),
                    ("curve_palladium", lambda: S.futures_curve("PA", "NYM", (3, 6, 9, 12))),
                    ("curve_platinum", lambda: S.futures_curve("PL", "NYM", (1, 4, 7, 10))),
                    ("curve_gold", lambda: S.futures_curve("GC", "CMX", (2, 4, 6, 8, 10, 12))),
                    ("curve_copper", lambda: S.futures_curve("HG", "CMX", (3, 5, 7, 9, 12)))):
        try:
            v = fn()
            if not v:
                raise RuntimeError("empty")
            out[key] = v
            S.note(f"snap_{key}", True)
        except Exception as e:
            out[key] = prev.get("_snap", {}).get(key)
            S.note(f"snap_{key}", False, str(e))
    return out


# --------------------------------------------------------------------------- reference assets for the main chart

def references(D: dict, snap: dict) -> dict:
    """Gold, MSCI World and the US 10-year yield: history plus an outlook path, each from its own source."""
    out = {}
    # gold: the gold board's own forecast (same method, scored daily there); fallback: same engine here
    g = D["gold"]
    gf = snap.get("gold_fan")
    if gf:
        q = gf["fan"]["q"]
        proj = {"t": gf["fan"]["t"], "v": q[2], "lo": q[0], "hi": q[4], "o": gf["o"], "S": gf["S"],
                "what": "the gold board's own forecast: median and 90% band", "url": gf["url"]}
        if proj["t"][0] != gf["o"]:
            proj = {**proj, "t": [gf["o"]] + proj["t"], "v": [gf["S"]] + proj["v"], "lo": [gf["S"]] + proj["lo"], "hi": [gf["S"]] + proj["hi"]}
    else:
        f = forecast.reference_fan(g, D["gvz"], D["bill"], tilt=True)
        proj = {"t": f["t"], "v": f["q"][2], "lo": f["q"][0], "hi": f["q"][4],
                "what": "the gold board's model, run here (median and 90% band)", "url": "https://nikwall.github.io/gold-board/"}
    out["gold"] = {"name": "Gold", "unit": "$/oz", "nd": 0, "series": mixed(g, 1), "last": r(g.iloc[-1], 1),
                   "date": g.index[-1].strftime("%Y-%m-%d"), "proj": proj, "source": "COMEX gold futures (Yahoo Finance)"}
    # MSCI World: same volatility engine, drift = bill + an assumed equity premium
    m = D["msci"]
    f = forecast.reference_fan(m, D["vix"], D["bill"], premium=ERP)
    out["msci"] = {"name": "MSCI World", "unit": "index", "nd": 0, "series": mixed(m, 1), "last": r(m.iloc[-1], 1),
                   "date": m.index[-1].strftime("%Y-%m-%d"),
                   "proj": {"t": f["t"], "v": f["q"][2], "lo": f["q"][0], "hi": f["q"][4],
                            "what": f"the Treasury bill plus an assumed {100 * ERP:.0f}% equity premium, with a band from VIX and realised volatility"},
                   "source": "MSCI World price index in USD (Yahoo Finance)"}
    # US 10-year yield: median of the Survey of Professional Forecasters, band from the MOVE index
    y = D["nom10"]
    spf, mv = snap.get("spf"), snap.get("move")
    proj = None
    if spf:
        t0 = y.index[-1]
        pts = [(t0, float(y.iloc[-1]))] + [(pd.Timestamp(q["t"]), q["v"]) for q in spf["quarters"] if pd.Timestamp(q["t"]) > t0]
        sd = (mv[0] / 100) if mv else None
        proj = {"t": dates([p[0] for p in pts]), "v": [r(p[1], 2) for p in pts],
                "what": f"the median of the Survey of Professional Forecasters ({spf['survey']} survey, quarterly averages)",
                "url": spf["url"], "survey": spf["survey"], "annual": spf["annual"]}
        if sd:
            tau = [max((p[0] - t0).days, 0) / 365.25 for p in pts]
            proj["lo"] = [r(p[1] - Z90 * sd * math.sqrt(t), 2) for p, t in zip(pts, tau)]
            proj["hi"] = [r(p[1] + Z90 * sd * math.sqrt(t), 2) for p, t in zip(pts, tau)]
            proj["band"] = f"MOVE index {mv[0]:.0f} bp a year ({mv[1]})"
    out["us10y"] = {"name": "US 10-year yield", "unit": "%", "nd": 2, "series": mixed(y, 2), "last": r(y.iloc[-1], 2),
                    "date": y.index[-1].strftime("%Y-%m-%d"), "proj": proj, "source": "US Treasury, daily par yield curve"}
    return out


# --------------------------------------------------------------------------- driver projections from markets

def curve_path(curve: list[dict] | None, s: pd.Series, nd=2) -> dict | None:
    if not curve or len(curve) < 2:
        return None
    pts = [{"t": s.index[-1].strftime("%Y-%m-%d"), "v": float(s.iloc[-1])}] + curve
    return {"t": [p["t"] for p in pts], "v": [r(p["v"], nd) for p in pts]}


def ratio_curve(a: list[dict] | None, b: list[dict] | None, sa: pd.Series, sb: pd.Series, nd=2) -> dict | None:
    """Market-implied path of the price ratio a/b from the two futures curves (interpolated in time)."""
    if not a or not b or len(a) < 2 or len(b) < 2:
        return None
    ta = np.array([pd.Timestamp(x["t"]).value for x in a], dtype=float)
    tb = np.array([pd.Timestamp(x["t"]).value for x in b], dtype=float)
    va, vb = np.array([x["v"] for x in a]), np.array([x["v"] for x in b])
    t0 = max(ta[0], tb[0])
    t1 = min(ta[-1], tb[-1])
    grid = [x for x in ta if t0 <= x <= t1]
    if len(grid) < 2:
        return None
    now = sa.index[-1]
    pts = [(now, float(sa.iloc[-1] / sb.reindex(sa.index).ffill().iloc[-1]))]
    pts += [(pd.Timestamp(int(x)), float(np.interp(x, ta, va) / np.interp(x, tb, vb))) for x in grid]
    return {"t": dates([p[0] for p in pts]), "v": [r(p[1], nd) for p in pts]}


def rate_projections(snap: dict) -> dict:
    P = {}
    nomc, realc, mv = snap.get("nomc"), snap.get("realc"), snap.get("move")
    if not nomc or not realc:
        return P
    sd = mv[0] / 100 if mv else None
    base = pd.Timestamp(nomc["date"])
    ts = np.arange(0, 2.0001, 1 / 12)
    v = [S.fwd(nomc, t, 2) for t in ts]
    y2p = {"t": [(base + pd.Timedelta(days=round(t * 365.25))).strftime("%Y-%m-%d") for t in ts], "v": [r(x, 2) for x in v],
           "what": "market-implied 2-year yield (forward rates from the Treasury curve)", "src": f"US Treasury par yield curve, {fmt_date(base)}"}
    if sd:
        y2p["lo"] = [r(x - Z90 * sd * math.sqrt(t), 2) for x, t in zip(v, ts)]
        y2p["hi"] = [r(x + Z90 * sd * math.sqrt(t), 2) for x, t in zip(v, ts)]
        y2p["band"] = f"90% band from the MOVE index ({mv[0]:.0f} bp a year, {mv[1]}), widening with the square root of time"
    sep = snap.get("sep")
    if sep:
        y2p["marks"] = [{"t": f"{x['year']}-12-31", "v": x["med"], "lo": x["range"][0], "hi": x["range"][1],
                         "label": f"FOMC fed funds, end-{x['year']}"} for x in sep["ffr"] if x["year"][:2] == "20" and x["range"]]
        y2p["marks_src"] = {"what": "FOMC projections of the fed funds rate: median and range of participants", "date": sep["date"], "url": sep["url"]}
    P["y2"] = y2p
    rb = pd.Timestamp(realc["date"])
    vr = [S.fwd(realc, t, 10) for t in ts]
    rp = {"t": [(rb + pd.Timedelta(days=round(t * 365.25))).strftime("%Y-%m-%d") for t in ts], "v": [r(x, 2) for x in vr],
          "what": "market-implied 10-year real yield (forwards from the TIPS curve)", "src": f"US Treasury real yield curve, {fmt_date(rb)}"}
    if sd:
        rp["lo"] = [r(x - Z90 * sd * math.sqrt(t), 2) for x, t in zip(vr, ts)]
        rp["hi"] = [r(x + Z90 * sd * math.sqrt(t), 2) for x, t in zip(vr, ts)]
        rp["band"] = "90% band from the MOVE index (nominal Treasury options), widening with the square root of time"
    P["real10"] = rp
    return P


# --------------------------------------------------------------------------- one board

def build_metal(key: str, D: dict, snap: dict, refs: dict, record: bool, offline: bool, prev: dict) -> dict:
    cfg = METALS[key]
    px = D[key]
    nd = cfg["nd"]
    gold = D["gold"]
    out: dict = {"updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "metal": {"id": key, "name": cfg["name"]}}
    last_d = px.index[-1]
    out["price"] = price_block(px, nd) | {"source": cfg["source"], "series": mixed(px, max(nd, 1))}
    out["refs"] = refs

    # ---------------------------------------------------------------- link to gold (weekly log returns)
    wk = pd.concat([np.log(px.resample("W-FRI").last()).diff().rename("m"),
                    np.log(gold.resample("W-FRI").last()).diff().rename("g")], axis=1).dropna() * 100
    W = 104
    bt, bv, blo, bhi, cv = [], [], [], [], []
    for i in range(W, len(wk) + 1, 2):
        win = wk.iloc[i - W:i]
        b, se, _ = ols_nw(win["m"].values, win["g"].values)
        bt.append(win.index[-1].strftime("%Y-%m-%d"))
        bv.append(r(b, 2)); blo.append(r(b - T90 * se, 2)); bhi.append(r(b + T90 * se, 2))
        cv.append(r(np.corrcoef(win["m"], win["g"])[0, 1], 2))
    eras = []
    for label, a0, a1 in (("2001-2007", "2001-01-01", "2007-12-31"), ("2008-2015", "2008-01-01", "2015-12-31"),
                          ("2016-2021", "2016-01-01", "2021-12-31"), ("2022-today", "2022-01-01", None)):
        e = wk[a0:a1] if a1 else wk[a0:]
        if len(e) < 52:
            continue
        b, se, n_ = ols_nw(e["m"].values, e["g"].values)
        eras.append({"label": label, "b": r(b, 2), "lo": r(b - T90 * se, 2), "hi": r(b + T90 * se, 2),
                     "corr": r(np.corrcoef(e["m"], e["g"])[0, 1], 2), "n": n_})
    ratio = (gold / px.reindex(gold.index)).dropna()
    ratio = ratio[(ratio > ratio.quantile(0.001)) & (ratio < ratio.quantile(0.999))]
    out["gold_link"] = {"window_weeks": W, "beta": {"t": bt, "b": bv, "lo": blo, "hi": bhi, "corr": cv},
                        "last": {"b": bv[-1], "lo": blo[-1], "hi": bhi[-1], "corr": cv[-1]}, "eras": eras,
                        "ratio": {"name": f"Gold/{key} ratio", "series": hist(ratio, years=30, nd=2), "last": r(ratio.iloc[-1], 2),
                                  "pct": r(pctile(ratio, ratio.iloc[-1]), 2), "median": r(ratio.median(), 1),
                                  "since": ratio.index[0].strftime("%Y")}}

    # ---------------------------------------------------------------- drivers
    drivers = []
    add = drivers.append
    proj_rates = rate_projections(snap)
    phrase_join = []

    # MARKET ---------------------------------------------------------
    # gold
    g3 = 100 * (gold.iloc[-1] / asof(gold, gold.index[-1] - pd.DateOffset(months=3)) - 1)
    sig = 1 if g3 > 5 else (-1 if g3 < -5 else 0)
    lk = out["gold_link"]["last"]
    gp = refs["gold"]["proj"]
    add(dict(id="gold", group="market", name="Gold price", value=money(gold.iloc[-1]), date=gold.index[-1].strftime("%Y-%m-%d"),
             change=f"{g3:+.1f}% in 3 months", signal=sig, unit="$",
             reading=(f"Over the past two years {cfg['name'].lower()} has moved {lk['b']:.1f} times gold's weekly percentage move "
                      f"(90% interval {lk['lo']:.1f} to {lk['hi']:.1f}; correlation {lk['corr']:.2f}). "
                      + ("Gold sets the monetary and safe-haven tone; silver adds an industrial leg and amplifies it." if key == "silver" else
                         "Palladium shares gold's dollar and rate drivers only loosely; its price is set mostly by car makers and Russian and South African mines.")),
             rule="Tailwind if gold rose more than 5% over three months; headwind if it fell more than 5%.",
             phrase={1: "a rising gold price", -1: "a falling gold price", 0: "a flat gold price"}[sig],
             refs=["escribano1998", "baur2014", "batten2015", "lucey2015"], spark=spark(gold, 0), hist=hist(gold, nd=0),
             proj={"t": gp["t"], "v": gp["v"], "lo": gp.get("lo"), "hi": gp.get("hi"), "what": gp["what"], "src": "the gold board"},
             source="COMEX gold futures (Yahoo Finance); projection from the gold board"))

    # relative price: gold/silver, or platinum/palladium for substitution
    if key == "silver":
        gsr = ratio
        pc = pctile(gsr, gsr.iloc[-1])
        sig = 0
        add(dict(id="ratio", group="market", name="Gold/silver ratio", value=f"{gsr.iloc[-1]:.0f}", date=gsr.index[-1].strftime("%Y-%m-%d"),
                 change=f"percentile {100 * pc:.0f} since {gsr.index[0].year}; median {gsr.median():.0f}", signal=None, unit="x",
                 reading="Ounces of silver that buy one ounce of gold. It has wandered between about 30 and 120 since 1970 without a fixed anchor, so a high ratio says silver is cheap relative to gold, not that it must catch up.",
                 rule="Context only: the evidence that the ratio returns to a mean fast enough to forecast with is weak, so no tailwind or headwind is read from it.",
                 phrase={0: "the gold/silver ratio"}[sig], refs=["schweikert2018", "baur2020b", "silverinstitute2026"],
                 spark=spark(gsr, 1), hist=hist(gsr, years=20, nd=1),
                 proj=curve_path_ratio(snap.get("curve_gold"), snap.get("curve_silver"), gold, px),
                 source="Derived: COMEX gold and silver futures"))
    else:
        plat = D["platinum"]
        pp = (px / plat.reindex(px.index)).dropna()
        last = float(pp.iloc[-1])
        sig = -1 if last > 1.25 else (1 if last < 0.8 else 0)
        add(dict(id="subst", group="market", name="Palladium/platinum price ratio", value=f"{last:.2f}", date=pp.index[-1].strftime("%Y-%m-%d"),
                 change=f"{100 * (last / asof(pp, pp.index[-1] - pd.DateOffset(years=1)) - 1):+.0f}% in 12 months", signal=sig, unit="x",
                 reading="Gasoline catalysts can use platinum instead of palladium at some cost of re-engineering. When palladium is far dearer than platinum, car makers substitute away from it over the following years; when it is cheaper, the pressure runs the other way.",
                 rule="Headwind if palladium costs more than 1.25 times platinum (substitution away); tailwind below 0.8 times (substitution back).",
                 phrase={1: "palladium cheap relative to platinum", -1: "palladium dear relative to platinum", 0: "palladium near platinum parity"}[sig],
                 refs=["batten2015", "huang2019"], spark=spark(pp, 2), hist=hist(pp, years=10, nd=2),
                 proj=ratio_curve(snap.get("curve_palladium"), snap.get("curve_platinum"), px, plat),
                 source="Derived: NYMEX palladium and platinum futures; dotted = ratio of futures prices"))

    # industrial demand
    if key == "silver":
        cu = D["copper"]
        c6 = 100 * (cu.iloc[-1] / asof(cu, cu.index[-1] - pd.DateOffset(months=6)) - 1)
        sig = 1 if c6 > 10 else (-1 if c6 < -10 else 0)
        add(dict(id="copper", group="market", name="Copper price (industrial cycle)", value=f"${cu.iloc[-1]:.2f}/lb", date=cu.index[-1].strftime("%Y-%m-%d"),
                 change=f"{c6:+.1f}% in 6 months", signal=sig, unit="$/lb",
                 reading="About half of silver demand is industrial (electronics, solar panels). Copper is the most liquid gauge of the global industrial cycle, and most silver is mined as a by-product of copper, lead and zinc.",
                 rule="Tailwind if copper rose more than 10% over six months; headwind if it fell more than 10%.",
                 phrase={1: "a strong industrial cycle (copper)", -1: "a weakening industrial cycle (copper)", 0: "a steady industrial cycle"}[sig],
                 refs=["byrne2013", "westwong2014", "silverinstitute2026"], spark=spark(cu, 2), hist=hist(cu, nd=2),
                 proj=curve_path(snap.get("curve_copper"), cu), source="COMEX copper futures (Yahoo Finance); dotted = futures curve"))
    else:
        cars = D["cars"]
        if len(cars):
            last = float(cars.iloc[-1])
            m3 = cars.iloc[-3:].mean()
            y3 = cars.iloc[-15:-12].mean() if len(cars) > 15 else float("nan")
            ch = 100 * (m3 / y3 - 1)
            sig = 1 if ch > 5 else (-1 if ch < -5 else 0)
            add(dict(id="cars", group="market", name="US light-vehicle sales", value=f"{last:.1f}m", date=cars.index[-1].strftime("%Y-%m"),
                     change=f"3-month average {ch:+.1f}% on a year earlier (annual rate)", signal=sig, unit="m",
                     reading="About four fifths of palladium goes into catalytic converters for gasoline and hybrid cars. US sales are the one large market with free monthly data; China and Europe matter as much and are covered in the research notes.",
                     rule="Tailwind if the 3-month average sales rate is more than 5% above a year earlier; headwind if more than 5% below.",
                     phrase={1: "rising car sales", -1: "falling car sales", 0: "flat car sales"}[sig],
                     refs=["nornickel2019"], spark=[r(v, 1) for v in cars.iloc[-24:].values], hist=monthly_hist(cars, years=10, nd=2),
                     source="BEA, light-vehicle sales, seasonally adjusted annual rate"))

    # trend
    bill = D["bill"]
    last = float(px.iloc[-1])
    g12 = last / asof(px, px.index[-1] - pd.DateOffset(years=1)) - 1
    cash = bill[bill.index >= bill.index[-1] - pd.DateOffset(years=1)].mean() / 100
    exc = 100 * (g12 - cash)
    ma200 = px.rolling(200).mean()
    dist = 100 * (last / ma200.iloc[-1] - 1)
    sig = 1 if exc > 0 else -1
    add(dict(id="trend", group="market", name="12-month trend", value=f"{exc:+.1f}%", date=last_d.strftime("%Y-%m-%d"),
             change=f"{dist:+.1f}% vs 200-day average", signal=sig, unit="%",
             reading="Excess return over Treasury bills in the past 12 months. Across a century of futures data the sign of this number has predicted the next month's direction slightly more often than not; the board's own forecast leans a little that way.",
             rule="Tailwind if the metal beat bills over the past 12 months; headwind if it lagged (time-series momentum).",
             phrase={1: "a positive 12-month trend", -1: "a negative 12-month trend"}[sig],
             refs=["moskowitz2012"], spark=spark(px, nd), hist=hist(px, nd=nd), source="Derived from the price and the 3-month bill"))

    # positioning
    cot = D[f"cot_{key}"]
    if not cot.empty:
        net = 100 * (cot["mm_long"] - cot["mm_short"]) / cot["oi"]
        win = net[net.index >= net.index[-1] - pd.DateOffset(years=5)]
        pc = pctile(win, net.iloc[-1])
        sig = -1 if pc > 0.8 else (1 if pc < 0.2 else 0)
        add(dict(id="cot", group="market", name="Hedge-fund net position (CFTC)", value=f"{net.iloc[-1]:.0f}% of OI", date=net.index[-1].strftime("%Y-%m-%d"),
                 change=f"5-year percentile {100 * pc:.0f}", signal=sig, unit="% OI",
                 reading="Managed-money longs minus shorts as a share of open interest. Crowded longs leave room for forced selling; crowded shorts leave room for short covering, which in a thin market can be violent.",
                 rule="Headwind above the 80th percentile of the past five years (crowded long); tailwind below the 20th (crowded short).",
                 phrase={1: "crowded speculative shorts", -1: "crowded speculative longs", 0: "middling speculative positioning"}[sig],
                 refs=["kang2020", "gorton2013"], spark=spark(net, 1), hist=hist(net, years=15, nd=1),
                 source=f"CFTC Commitments of Traders, disaggregated, code {cfg['cftc']}"))

    # exchange stocks (CME snapshots; history is the board's own record)
    st = D[f"stocks_{key}"]
    # the record exists nowhere else: if the raw cache was lost, rebuild earlier days from the last board
    old = next((x for x in prev.get("drivers", []) if x["id"] == "stocks" and x.get("hist")), None)
    if old:
        oh = pd.Series([v * 1e6 for v in old["hist"]["v"]], index=pd.to_datetime(old["hist"]["t"]))
        miss = oh.index.difference(st.index if st is not None and len(st) else pd.DatetimeIndex([]))
        if len(miss):
            add_ = pd.DataFrame({"registered": np.nan, "eligible": np.nan, "total": oh[miss]}, index=miss)
            st = add_ if st is None or not len(st) else pd.concat([st, add_]).sort_index()
    if not st.empty:
        tot = st["total"] / 1e6
        reg = st["registered"] / 1e6
        unit = "Moz"
        dlt = (f"{100 * (tot.iloc[-1] / tot.iloc[0] - 1):+.1f}% since {fmt_date(tot.index[0])}" if len(tot) > 1
               else f"registered {reg.iloc[-1]:.{1 if key == 'silver' else 2}f} {unit}; history starts {fmt_date(tot.index[0])}")
        add(dict(id="stocks", group="market", name=f"{'COMEX' if key == 'silver' else 'NYMEX'} vault stocks", value=f"{tot.iloc[-1]:.{1 if key == 'silver' else 2}f} {unit}",
                 date=tot.index[-1].strftime("%Y-%m-%d"), change=dlt, signal=None, unit=unit,
                 reading=("Metal in exchange-approved vaults; 'registered' is the part on warrant and deliverable against futures. Falling stocks and a rising share of registered metal signal tightness, as before the London squeeze of October 2025; in 2025 tariff fears pulled metal into New York."
                          if key == "silver" else
                          "Metal in exchange-approved vaults; 'registered' is the part deliverable against futures. Palladium stocks are small next to annual demand, which is why squeezes in this market can be sharp."),
                 rule=f"Context only: CME publishes today's stocks but no history, so the board keeps its own daily record, which starts on {fmt_date(tot.index[0])}.",
                 phrase={0: "exchange stocks"}, refs=["fama1987", "pindyck2001"] + (["radomski2026"] if key == "silver" else []), spark=[r(v, 2) for v in tot.values[-120:]], hist={"t": dates(tot.index), "v": [r(v, 3) for v in tot.values]},
                 source="CME Group depository statistics (daily snapshot)"))

    # POLICY ---------------------------------------------------------
    real10 = D["real10"]
    if len(real10):
        lst = real10.iloc[-1]
        d3 = lst - asof(real10, real10.index[-1] - pd.DateOffset(months=3))
        sig = -1 if d3 > 0.25 else (1 if d3 < -0.25 else 0)
        ctx = since_text(real10, high=d3 >= 0)
        add(dict(id="real10", group="policy", name="10-year real yield", value=f"{lst:.2f}%", date=real10.index[-1].strftime("%Y-%m-%d"),
                 change=f"{d3:+.2f} pp in 3 months", signal=sig, unit="%",
                 reading=(f"Real yields at {lst:.2f}%{', ' + ctx if ctx else ''}. Precious metals pay no coupon, so a higher real yield raises the cost of holding them; "
                          + ("silver inherits this channel from gold, amplified." if key == "silver" else "for palladium the channel is weaker than for gold.")),
                 rule="Headwind if the 10-year TIPS yield rose more than 0.25 pp over three months; tailwind if it fell more than 0.25 pp.",
                 phrase={1: f"falling real yields ({lst:.2f}%)", -1: f"rising real yields ({lst:.2f}%)", 0: f"steady real yields ({lst:.2f}%)"}[sig],
                 refs=["anzuini_lombardi_pagano_2013", "frankel_2014", "scrimgeour_2015"], spark=spark(real10), hist=hist(real10), proj=proj_rates.get("real10"),
                 source="US Treasury, daily real yield curve (10 years); dotted = TIPS forwards"))
    y2 = D["y2"]
    if len(y2):
        lst = y2.iloc[-1]
        d3 = lst - asof(y2, y2.index[-1] - pd.DateOffset(months=3))
        sig = -1 if d3 > 0.25 else (1 if d3 < -0.25 else 0)
        add(dict(id="y2", group="policy", name="Fed path (2-year yield)", value=f"{lst:.2f}%", date=y2.index[-1].strftime("%Y-%m-%d"),
                 change=f"{d3:+.2f} pp in 3 months", signal=sig, unit="%",
                 reading="The two-year Treasury yield prices the Fed's next moves. Expected hikes raise the cost of carrying metal and usually lift the dollar.",
                 rule="Headwind if the 2-year yield rose more than 0.25 pp over three months; tailwind if it fell more than 0.25 pp.",
                 phrase={1: "markets pricing rate cuts", -1: "markets pricing a tighter Fed", 0: "a steady Fed path"}[sig],
                 refs=["scrimgeour_2015", "elder_miao_ramchander_2012"], spark=spark(y2), hist=hist(y2), proj=proj_rates.get("y2"),
                 source="US Treasury par yield curve (2 years); dotted = forwards; grey = FOMC projections"))
    dollar = D["dollar"]
    if len(dollar):
        lst = dollar.iloc[-1]
        c3 = 100 * (lst / asof(dollar, dollar.index[-1] - pd.DateOffset(months=3)) - 1)
        sig = -1 if c3 > 2 else (1 if c3 < -2 else 0)
        add(dict(id="dollar", group="policy", name="Broad US dollar", value=f"{lst:.1f}", date=dollar.index[-1].strftime("%Y-%m-%d"),
                 change=f"{c3:+.1f}% in 3 months", signal=sig, unit="index",
                 reading="Metals are priced in dollars; a stronger dollar makes them dearer for buyers elsewhere and has tended to push dollar prices down. Monetary and fiscal policy reach the metals largely through this channel.",
                 rule="Headwind if the trade-weighted dollar rose more than 2% over three months; tailwind if it fell more than 2%.",
                 phrase={1: "a weaker dollar", -1: "a firmer dollar", 0: "a steady dollar"}[sig],
                 refs=["chen2010"], spark=spark(dollar), hist=hist(dollar), source="Federal Reserve H.10, nominal broad dollar index"))
    tpu = D["tpu"]
    if len(tpu):
        m30, rel = rel30(tpu)
        lvl = "elevated" if rel > 1.25 else ("low" if rel < 0.8 else "normal")
        add(dict(id="tpu", group="policy", name="Trade policy uncertainty", value=f"{m30.iloc[-1]:.0f}", date=tpu.index[-1].strftime("%Y-%m-%d"),
                 change=f"30-day mean, {100 * (rel - 1):+.0f}% vs 3-year median ({lvl})", signal=None, unit="index",
                 reading=("Tariffs reach silver directly: in 2025 the threat of US duties on critical minerals pulled metal into New York vaults and opened a premium over London. The direction for the price is ambiguous, so the board reads this as context."
                          if key == "silver" else
                          "Tariffs and duties reach palladium directly through the US case against Russian imports. The direction for the world price is ambiguous (a US duty raises the US price, not necessarily the world price), so the board reads this as context."),
                 rule="Context only: the level is shown against its three-year median; no tailwind or headwind is read from it.",
                 phrase={0: "trade policy uncertainty"}, refs=["kim_korinek_2011"], spark=spark(m30, 0), hist=hist(m30, nd=0),
                 source="Caldara, Iacoviello, Molligo, Prestipino & Raffo, daily trade policy uncertainty index"))

    # GEOPOLITICS ----------------------------------------------------
    gpr = D["gpr"]
    if not gpr.empty:
        gv = gpr["v"]
        m30, rel = rel30(gv)
        th = gpr["threat"].rolling(30, min_periods=20).mean().dropna()
        ac = gpr["act"].rolling(30, min_periods=20).mean().dropna()
        _, rel_th = rel30(gpr["threat"])
        sig = (1 if rel_th > 1.25 else (-1 if rel_th < 0.8 else 0)) if key == "silver" else None
        add(dict(id="gpr", group="geopolitics", name="Geopolitical risk (world)", value=f"{m30.iloc[-1]:.0f}", date=gv.index[-1].strftime("%Y-%m-%d"),
                 change=f"30-day mean, {100 * (rel - 1):+.0f}% vs 3-year median; threats {th.iloc[-1]:.0f}, acts {ac.iloc[-1]:.0f}", signal=sig, unit="index",
                 reading=("Newspaper-based index of wars, terror and threats. Since 2000 silver has responded to threats (about +0.8% a month per standard deviation), not to acts; wars that run through oil, rates and the dollar, as in 2026, have pushed it down."
                          if key == "silver" else
                          "Newspaper-based index of wars, terror and threats. For palladium the global index matters less than who is involved: Russia supplies about two fifths of mined metal, so the Russia-specific index below carries more information."),
                 rule=("Read from the threats part of the index: tailwind if its 30-day mean is more than 25% above its 3-year median; headwind if more than 20% below."
                       if key == "silver" else "Context only: global risk has no reliable sign for palladium; supply risk is read from the country indices."),
                 phrase={1: "elevated geopolitical risk", -1: "fading geopolitical risk", 0: "geopolitical risk", None: "geopolitical risk"}[sig],
                 refs=["caldara_iacoviello_2022", "baur2020", "yilanci_kilci_2021"], spark=spark(m30, 0), hist=hist(m30, nd=0),
                 extra={"threat": hist(th, nd=0), "act": hist(ac, nd=0)},
                 source="Caldara & Iacoviello, daily geopolitical risk index"))
    gm = D["gprm"]
    if not gm.empty:
        for code, cname in cfg["countries"]:
            col = f"GPRC_{code}"
            if col not in gm:
                continue
            x = gm[col].dropna()
            if len(x) < 48:
                continue
            m3 = x.iloc[-3:].mean()
            base = x[x.index >= x.index[-1] - pd.DateOffset(years=3)].median()
            rel = m3 / base if base else float("nan")
            supply = key == "palladium" and code == "RUS"   # the one country channel the research run found (04)
            sig = (1 if rel > 1.25 else (-1 if rel < 0.8 else 0)) if supply else None
            role = {"RUS": "about two fifths of mined palladium (Nornickel)", "ZAF": "about two fifths of mined palladium and most platinum",
                    "UKR": "the war that drives sanctions risk on Russian metal", "MEX": "the largest silver-mining country",
                    "PER": "a top-three silver-mining country", "CHN": "a top silver producer and the largest buyer for solar panels"}[code]
            add(dict(id=f"gpr_{code.lower()}", group="geopolitics", name=f"Geopolitical risk: {cname}", value=f"{x.iloc[-1]:.2f}%",
                     date=x.index[-1].strftime("%Y-%m"), change=f"3-month mean {100 * (rel - 1):+.0f}% vs 3-year median", signal=sig, unit="% of articles",
                     reading=f"Share of newspaper articles about geopolitical risk that mention {cname}: {role}. " +
                             ("A rise flags supply risk: Russia-specific scares lifted palladium by 14% to 22% in 2014, 2018 and 2022 while gold stayed flat, though the premium faded within weeks once metal kept flowing." if supply
                              else "South African risk is mostly operational (power, mine output), which a news index captures poorly; shown as context." if code == "ZAF"
                              else "Silver is mined in many countries, mostly as a by-product, and country risk has barely moved its price; shown as context." if key == "silver"
                              else "Shown as context."),
                     rule=("Tailwind (supply risk) if the 3-month mean is more than 25% above its 3-year median; headwind if more than 20% below."
                           if supply else "Context only."),
                     phrase={1: f"rising {cname} risk", -1: f"easing {cname} risk", 0: f"{cname} risk", None: f"{cname} risk"}[sig],
                     refs=["caldara_iacoviello_2022"] + (["lu_et_al_2023"] if code in ("CHN", "RUS") else []), spark=[r(v, 3) for v in x.iloc[-24:].values], hist=monthly_hist(x, years=10, nd=3),
                     source="Caldara & Iacoviello, country-specific GPR (monthly)"))

    out["drivers"] = drivers

    def tally(g):
        ds = [d for d in drivers if d["group"] == g]
        return {"tail": sum(d["signal"] == 1 for d in ds), "head": sum(d["signal"] == -1 for d in ds),
                "neutral": sum(d["signal"] == 0 for d in ds), "context": sum(d["signal"] is None for d in ds), "n": len(ds)}
    out["balance"] = {g: tally(g) for g in ("market", "policy", "geopolitics")}

    # ---------------------------------------------------------------- events (curated from the research runs)
    ev = json.loads((STATIC / "events.json").read_text(encoding="utf-8")) if (STATIC / "events.json").exists() else {"events": []}
    out["events"] = [e for e in ev["events"] if key in e["metals"]]
    out["events_checked"] = ev.get("checked")

    # ---------------------------------------------------------------- public forecasts
    out["targets"] = targets_block(key, nd)

    # ---------------------------------------------------------------- the board's own forecasts, logged and scored
    try:
        iv = D["vxslv"] if cfg["iv"] else None
        out["forecast"] = forecast.build(px, iv, bill, ROOT / "data" / key / "forecasts.json", record and not offline, "2006-01-01",
                                         gold=D["gold"] if key == "silver" else None)
        STATUS[f"forecast_{key}"] = {"ok": True, "last": out["forecast"]["today"]["o"]}
    except Exception as e:
        import traceback
        traceback.print_exc()
        out["forecast"] = prev.get("forecast")
        STATUS[f"forecast_{key}"] = {"ok": False, "note": str(e)[:160]}
    out["futures"] = curve_path(snap.get(f"curve_{key}"), px, nd=max(nd, 1))

    # ---------------------------------------------------------------- summary
    out["summary"] = summary(cfg, out, drivers)
    return out


def curve_path_ratio(gc, mc, gold, px):
    return ratio_curve(gc, mc, gold, px, nd=1)


def targets_block(key: str, nd: int) -> dict:
    """Published forecasts for the metal (data/static/targets.json, checked by hand), grouped for the chart."""
    f = STATIC / "targets.json"
    if not f.exists():
        return {"groups": [], "list": []}
    tg = json.loads(f.read_text(encoding="utf-8"))
    cutoff = TODAY - pd.DateOffset(months=6)
    keep = [x for x in tg.get(key, []) if pd.Timestamp(x["published"]) >= cutoff and pd.Timestamp(x["date"]) >= TODAY]
    groups = []
    for kind in ("end", "avg"):
        for day in sorted({x["date"] for x in keep if x["type"] == kind}):
            g = [x for x in keep if x["type"] == kind and x["date"] == day]
            v = sorted(x["value"] for x in g)
            hz = {x["horizon"] for x in g}
            label = (f"{day[:4]} average" if kind == "avg" and day.endswith("07-01") else f"end-{day[:4]}" if day.endswith("12-31")
                     else f"mid-{day[:4]}" if day.endswith("06-30") else (g[0]["horizon"] + (" average" if kind == "avg" else "")) if len(hz) == 1
                     else f"{pd.Timestamp(day):%b %Y}")
            groups.append({"type": kind, "t": day, "horizon": label, "med": float(np.median(v)), "lo": v[0], "hi": v[-1], "n": len(v)})
    return {"checked": tg.get("checked"), "rule": tg.get("rule"), "groups": groups,
            "list": sorted(keep, key=lambda x: (x["date"], x["type"], x["value"])), "balances": [b for b in tg.get("balances", []) if b["metal"] == key]}


def summary(cfg: dict, out: dict, drivers: list) -> list[str]:
    p = out["price"]
    nd = cfg["nd"]
    name = cfg["name"]
    y1 = p["chg"]["y1"]
    updown = "higher" if y1 >= 0 else "lower"
    when = fmt_date(p["date"])
    if p["dd"] > -1:
        s1 = f"{name} closed at a record {money(p['last'], nd)} an ounce on {when}, {abs(y1):.0f}% {updown} than a year ago."
    else:
        s1 = (f"{name} closed at {money(p['last'], nd)} an ounce on {when}, {abs(p['dd']):.0f}% below its record of "
              f"{money(p['ath'], nd)} from {fmt_date(p['ath_date'])} and {abs(y1):.0f}% {updown} than a year ago.")
    out_s = [s1]
    F = out.get("forecast")
    if F:
        x = F["today"]["by_h"]["1y"]
        q = x["q"]["board"]
        out_s.append(f"The board's forecast for {fmt_date(x['T'])}: a median of {money(q[2], nd)}, with nine chances in ten between "
                     f"{money(q[0], nd)} and {money(q[4], nd)}. Wide bands are the honest answer for this metal; the board scores itself against a random walk every day.")
    tg = out.get("targets", {})
    yr = str(TODAY.year + 1)
    ys = [x for x in tg.get("list", []) if x["date"][:4] == yr and (x["type"] == "end" and x["date"][5:] in ("12-31",) or x["date"][5:] == "07-01")]
    if ys:
        v = sorted(x["value"] for x in ys)
        srcs = sorted({x["bank"] for x in ys})
        newest = max(ys, key=lambda x: x["published"])
        out_s.append(f"Published forecasts for {yr} (average or year-end, {len(srcs)} sources) have a median of {money(float(np.median(v)), nd)}, "
                     + (f"from {money(v[0], nd)} to {money(v[-1], nd)}" if v[0] != v[-1] else "all at the same figure") + f"; the newest, {newest['bank']} on {fmt_date(newest['published'])}, says {money(newest['value'], nd)}"
                     f" ({newest['horizon']}).")
    heads = [d for d in drivers if d["signal"] == -1]
    tails = [d for d in drivers if d["signal"] == 1]

    def join(xs):
        xs = [x["phrase"] for x in xs]
        return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]
    if tails:
        out_s.append(f"Tailwinds: {join(tails)}.")
    if heads:
        out_s.append(f"Headwinds: {join(heads)}.")
    return out_s


# --------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--record", action="store_true", help="append today's forecasts to data/<metal>/forecasts.json")
    ap.add_argument("--only", choices=list(METALS), help="build one board only")
    args = ap.parse_args()
    prevs = {k: (json.loads(p.read_text(encoding="utf-8")) if (p := ROOT / "data" / k / "board.json").exists() else {}) for k in METALS}
    print("fetching", flush=True)
    D = fetch_all(args.offline)
    for k in ("silver", "palladium", "gold"):
        if D[k].empty:
            raise SystemExit(f"no {k} price data at all; refusing to write an empty board")
    snap = snapshots(args.offline, prevs["silver"])
    refs = references(D, snap)
    for k in METALS:
        if args.only and k != args.only:
            continue
        print(f"building {k}", flush=True)
        b = build_metal(k, D, snap, refs, args.record, args.offline, prevs[k])
        b["status"] = {kk: v for kk, v in STATUS.items()}
        b["_snap"] = snap
        out = ROOT / "data" / k / "board.json"
        S.dump(out, b)
        print(f"wrote {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.0f} KB)")
    bad = {k: v for k, v in STATUS.items() if v.get("ok") is False}
    print(f"failed sources: {list(bad) or 'none'}")
    for k, v in bad.items():
        print(f"  {k}: {v.get('note')}")


if __name__ == "__main__":
    sys.exit(main())
