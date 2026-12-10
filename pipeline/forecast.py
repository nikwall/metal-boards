"""Daily probabilistic forecasts for a metal, logged in data/<metal>/forecasts.json and scored by the log score.

Each forecast is a full distribution for the log return from the origin close to the first close on or
after the target date (1 week, 1 month, 1 year ahead). Three forecasters run side by side:

- board:  the board's own model. Student-t with fatter tails at short horizons (nu = 4 + n/5). Volatility
          starts from a short-run level (exponentially weighted realised volatility, blended half and half
          with option-implied volatility where Cboe publishes one) and reverts to the metal's long-run
          volatility with a three-month half-life. The long-run volatility is computed point in time from
          all daily returns up to the origin, so the backtest never uses later data. Drift: the 3-month
          Treasury bill (the futures carry) plus a small tilt in the direction of the 12-month excess
          return (time-series momentum, Moskowitz, Ooi & Pedersen 2012).
- market: what futures and options price. Normal, drift = T-bill carry, volatility = implied where
          published, otherwise the short-run realised volatility.
- rw:     a random walk. Normal, zero drift, volatility = realised volatility over the past year.

The method is the gold board's (fixed 8 Dec 2026); the parameters below were fixed for silver and
palladium on 10 Dec 2026 before any backtest was run, and are not tuned on it.

Challengers, live log only (no backtest), specified on 10 Dec 2026 from the research runs and never
re-parameterised; a changed challenger gets a new name and a new start date:

- heavy:  the board with Student-t of 5 degrees of freedom at every horizon (tests whether tails should
          thin out with the horizon for boom-and-bust metals).
- har:    the board's location and tails, variance from a HAR regression (Corsi 2009) of realised
          variance over the next n days on the past 1-, 5- and 22-day realised variance, fitted each day
          by least squares on all data up to the origin (at least ten years), floored at the 1st
          percentile of past outcomes.
- ratio:  silver only. The board plus a pull of the gold/silver ratio toward its point-in-time median
          since 2000, with a 36-month half-life: drift += (1 - 0.5**(years/3)) * ln(ratio / median).
"""
from __future__ import annotations

import datetime as dt
import json
import math
import pathlib

import numpy as np
import pandas as pd
from scipy import stats

HALF_LIFE = 63       # trading days for a volatility shock to halve (about three months)
TILT = 0.20          # expected excess return in the direction of the 12-month trend, in Sharpe units
EWMA_LAMBDA = 0.94   # RiskMetrics decay for realised volatility
LR_MIN_YEARS = 5     # long-run volatility needs at least five years of history
FIXED = "2026-12-10"
HORIZONS = {"1w": ("1 week", {"days": 7}), "1m": ("1 month", {"months": 1}), "1y": ("1 year", {"years": 1})}
QS = [0.05, 0.25, 0.5, 0.75, 0.95]
MODELS = ("board", "market", "rw")
CHALLENGERS_FROM = "2026-12-10"
HEAVY_NU = 5
HAR_MIN_YEARS = 10
RATIO_HALF_LIFE_Y = 3.0


def inputs(px: pd.Series, iv: pd.Series | None, bill: pd.Series, gold: pd.Series | None = None) -> pd.DataFrame:
    """Point-in-time inputs for every trading day; each row uses data up to that day only."""
    px = px.sort_index()
    lr = np.log(px).diff()
    d = pd.DataFrame({"S": px})
    d["ewma"] = np.sqrt((lr ** 2).ewm(alpha=1 - EWMA_LAMBDA, adjust=False).mean() * 252)
    d["rv"] = lr.rolling(252).std() * math.sqrt(252)
    d["lr_vol"] = lr.expanding(min_periods=252 * LR_MIN_YEARS).std() * math.sqrt(252)
    d["iv"] = (iv.sort_index().reindex(d.index, method="ffill", limit=5) / 100) if iv is not None and len(iv) else np.nan
    d["r"] = bill.sort_index().reindex(d.index, method="ffill", limit=10) / 100
    d["trend"] = np.sign(np.log(px / px.shift(252)) - d["r"])
    if gold is not None and len(gold):
        g = np.log(gold.sort_index().reindex(px.index, method="ffill", limit=5) / px)
        d["gsr_gap"] = g - g.expanding(min_periods=252 * LR_MIN_YEARS).median()
    return d.dropna(subset=["S", "ewma", "rv", "lr_vol", "r", "trend"])


def params(d: pd.DataFrame, n) -> dict:
    """Parameters of the log-return distribution over n trading days for each forecaster.

    Returns {model: (location, scale, df)}; df is None for normal distributions.
    """
    n = np.asarray(n, dtype=float)
    tau = n / 252
    k = math.log(2) / HALF_LIFE
    w = (1 - np.exp(-k * n)) / (k * n)
    iv, e, r, tr, rv, lv = (d[c].to_numpy(dtype=float) for c in ("iv", "ewma", "r", "trend", "rv", "lr_vol"))
    has_iv = np.isfinite(iv)
    short2 = np.where(has_iv, 0.5 * np.nan_to_num(iv) ** 2 + 0.5 * e ** 2, e ** 2)
    s2 = lv ** 2 + (short2 - lv ** 2) * w
    nu = 4 + n / 5
    mu = r + TILT * lv * tr
    mkt = np.where(has_iv, np.nan_to_num(iv), e)
    return {
        "board": ((mu - s2 / 2) * tau, np.sqrt(s2 * tau * (nu - 2) / nu), nu),
        "market": ((r - mkt ** 2 / 2) * tau, mkt * np.sqrt(tau), None),
        "rw": (np.zeros_like(rv * tau), rv * np.sqrt(tau), None),
    }


def har_var(px: pd.Series, n: int) -> float | None:
    """HAR forecast of the average daily variance over the next n trading days, fitted on data up to px's end."""
    lr = np.log(px.sort_index()).diff().dropna().to_numpy()
    if len(lr) < 252 * HAR_MIN_YEARS:
        return None
    r2 = lr ** 2
    c = np.r_[0, np.cumsum(r2)]
    T = len(r2)
    t = np.arange(21, T)                       # regressors at day t use r2[t-21..t]
    d1 = r2[t]
    w5 = (c[t + 1] - c[t - 4]) / 5
    m22 = (c[t + 1] - c[t - 21]) / 22
    ok = t + n < T                             # outcome window fully observed before the origin
    y = (c[np.minimum(t + n + 1, T)] - c[t + 1]) / n
    X = np.column_stack([np.ones(ok.sum()), d1[ok], w5[ok], m22[ok]])
    beta, *_ = np.linalg.lstsq(X, y[ok], rcond=None)
    x_now = np.array([1, r2[-1], r2[-5:].mean(), r2[-22:].mean()])
    floor = np.quantile(y[ok], 0.01)
    return float(max(x_now @ beta, floor))


def challengers(d: pd.DataFrame, px: pd.Series, o: pd.Timestamp, n: int) -> dict:
    """Challenger parameters for one origin o and horizon n (live log only)."""
    P = params(d.loc[[o]], [n])
    m, s, nu = (float(np.ravel(x)[0]) for x in P["board"])
    tau = n / 252
    s2 = s ** 2 / tau * nu / (nu - 2)          # board variance per year
    mu = m / tau + s2 / 2                      # board drift per year
    out = {"heavy": ((mu - s2 / 2) * tau, math.sqrt(s2 * tau * (HEAVY_NU - 2) / HEAVY_NU), float(HEAVY_NU))}
    hv = har_var(px[px.index <= o], n)
    if hv is not None:
        h2 = hv * 252
        out["har"] = ((mu - h2 / 2) * tau, math.sqrt(h2 * tau * (nu - 2) / nu), nu)
    if "gsr_gap" in d and np.isfinite(d.at[o, "gsr_gap"]):
        pull = (1 - 0.5 ** (tau / RATIO_HALF_LIFE_Y)) * float(d.at[o, "gsr_gap"])
        out["ratio"] = (m + pull, s, nu)
    return out


def _dist(p):
    m, s, nu = p
    return stats.norm(loc=m, scale=s) if nu is None else stats.t(df=nu, loc=m, scale=s)


def logscore(p, y):
    return _dist(p).logpdf(y)


def pit(p, y):
    return _dist(p).cdf(y)


def quantiles(p, S):
    return [float(S * math.exp(float(np.asarray(_dist(p).ppf(q)).ravel()[0]))) for q in QS]


def nw_mean(x: np.ndarray, lags: int):
    """Mean and Newey-West standard error (Bartlett weights) for overlapping forecast errors."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    u = x - x.mean()
    v = u @ u / n
    for L in range(1, min(lags, n - 1) + 1):
        v += 2 * (1 - L / (lags + 1)) * (u[L:] @ u[:-L]) / n
    return float(x.mean()), float(math.sqrt(max(v, 0) / n))


def _flat(p):
    m, s, nu = p
    out = [round(float(np.ravel(m)[0]), 6), round(float(np.ravel(s)[0]), 6)]
    if nu is not None:
        out.append(round(float(np.ravel(nu)[0]), 2))
    return out


def _unflat(a):
    return (a[0], a[1], a[2] if len(a) > 2 else None)


def target_date(o: pd.Timestamp, h: str) -> pd.Timestamp:
    return o + pd.DateOffset(**HORIZONS[h][1])


def bdays(o, T) -> int:
    return int(np.busday_count(pd.Timestamp(o).date(), pd.Timestamp(T).date()))


def _nd(S: float) -> int:
    """Decimals for logged prices: cents for silver, dollars for palladium."""
    return 2 if S < 200 else 1


# ------------------------------------------------------------------ live log

def update_log(path: pathlib.Path, final: pd.Series, d: pd.DataFrame, record: bool) -> dict:
    """Resolve open forecasts against settled closes and, if `record`, add today's forecasts.

    `final` holds only settled daily closes (bars dated before today in UTC), so a forecast is always
    made from a close that can no longer change and before anything about its target is known.
    """
    log = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"started": None, "records": []}
    recs = log["records"]
    last = final.index[-1]
    for rec in recs:
        if rec.get("y") is not None:
            continue
        T = pd.Timestamp(rec["T"])
        if T > last:
            continue
        i = final.index.searchsorted(T)
        y = float(final.iloc[i])
        lr = math.log(y / rec["S"])
        rec["y"], rec["yd"] = round(y, _nd(y)), final.index[i].strftime("%Y-%m-%d")
        rec["ls"] = {m: round(float(logscore(_unflat(rec["f"][m]), lr)), 4) for m in rec["f"]}
        rec["pit"] = {m: round(float(pit(_unflat(rec["f"][m]), lr)), 4) for m in rec["f"]}
    o = last
    have = {(x["o"], x["h"]) for x in recs}
    if record and o in d.index:
        made = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
        for h in HORIZONS:
            if (o.strftime("%Y-%m-%d"), h) in have:
                continue
            T = target_date(o, h)
            n = bdays(o, T)
            P = {m: tuple(np.ravel(x)[0] if x is not None else None for x in p) for m, p in params(d.loc[[o]], [n]).items()}
            if o >= pd.Timestamp(CHALLENGERS_FROM):
                P |= challengers(d, final, o, n)
            S = float(d.at[o, "S"])
            recs.append({
                "o": o.strftime("%Y-%m-%d"), "made": made, "S": round(S, _nd(S)), "h": h, "T": T.strftime("%Y-%m-%d"), "n": n,
                "f": {m: _flat(P[m]) for m in P},
                "q": {m: [round(v, _nd(S)) for v in quantiles(P[m], S)] for m in P},
                "y": None, "yd": None, "ls": None, "pit": None,
            })
        log["started"] = log["started"] or o.strftime("%Y-%m-%d")
        recs.sort(key=lambda x: (x["o"], list(HORIZONS).index(x["h"])))
    if record:
        path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    return log


def live_summary(log: dict) -> dict:
    out = {"started": log.get("started"), "n_made": len(log["records"]), "by_h": {}}
    for h in HORIZONS:
        done = [x for x in log["records"] if x["h"] == h and x.get("ls")]
        open_ = [x for x in log["records"] if x["h"] == h and not x.get("ls")]
        row = {"n": len(done), "open": len(open_), "next": min((x["T"] for x in open_), default=None)}
        if done:
            models = [m for m in done[-1]["ls"]]
            for m in models:
                sub = [x for x in done if m in x["ls"]]
                ls = np.array([x["ls"][m] for x in sub])
                pits = np.array([x["pit"][m] for x in sub])
                row[m] = {"n": len(sub), "ls": round(float(ls.mean()), 3), "cov90": round(float(np.mean(np.abs(pits - 0.5) <= 0.45)), 2)}
            for m, b in [("board", "rw"), ("market", "rw")] + [(m, "board") for m in models if m not in MODELS]:
                sub = [x for x in done if m in x["ls"]]
                dif = np.array([x["ls"][m] - x["ls"][b] for x in sub])
                mean, se = nw_mean(dif, max(1, sub[0]["n"] - 1))
                row[f"{m}_vs_{b}"] = {"d": round(mean, 3), "lo": round(mean - 1.645 * se, 3), "hi": round(mean + 1.645 * se, 3)}
        out["by_h"][h] = row
    out["recent"] = [
        {k: x.get(k) for k in ("o", "S", "h", "T", "y", "yd")} | {"q": x["q"]["board"], "ls": x.get("ls")}
        for x in log["records"][-45:]
    ]
    return out


# ------------------------------------------------------------------ today's forecast and fan

def fan_from(d: pd.DataFrame, o: pd.Timestamp, until_n: int, model: str = "board") -> dict:
    """Quantile paths of one forecaster for every fifth trading day up to `until_n` days ahead."""
    S = float(d.at[o, "S"])
    ns = np.unique(np.r_[np.arange(5, until_n, 5), until_n])
    P = params(d.loc[[o] * len(ns)], ns)
    m, s, nu = P[model]
    fan = {"t": [o.strftime("%Y-%m-%d")], "q": [[round(S, _nd(S))] for _ in QS]}
    for i, n in enumerate(ns):
        day = (np.busday_offset(o.date(), int(n), roll="forward")).astype(object)
        fan["t"].append(day.strftime("%Y-%m-%d"))
        for j, q in enumerate(QS):
            z = stats.t.ppf(q, df=nu[i], loc=m[i], scale=s[i]) if nu is not None else stats.norm.ppf(q, loc=m[i], scale=s[i])
            fan["q"][j].append(round(S * math.exp(float(z)), _nd(S)))
    return fan


def today(d: pd.DataFrame, px: pd.Series | None = None) -> dict:
    o = d.index[-1]
    S = float(d.at[o, "S"])
    by = {}
    for h, (label, _) in HORIZONS.items():
        T = target_date(o, h)
        n = bdays(o, T)
        P = params(d.loc[[o]], [n])
        by[h] = {"label": label, "T": T.strftime("%Y-%m-%d"), "n": n,
                 "q": {m: [round(v, _nd(S)) for v in quantiles(P[m], S)] for m in MODELS}}
        if px is not None:
            C = challengers(d, px, o, n)
            by[h]["q"] |= {m: [round(v, _nd(S)) for v in quantiles(C[m], S)] for m in C}
    inp = d.loc[o]
    iv = float(inp["iv"]) if np.isfinite(inp["iv"]) else None
    return {"o": o.strftime("%Y-%m-%d"), "S": round(S, _nd(S)), "by_h": by, "fan": fan_from(d, o, by["1y"]["n"]),
            "inputs": {"iv": round(100 * iv, 1) if iv else None, "ewma": round(100 * float(inp["ewma"]), 1),
                       "rv": round(100 * float(inp["rv"]), 1), "lr_vol": round(100 * float(inp["lr_vol"]), 1),
                       "bill": round(100 * float(inp["r"]), 2), "trend": int(inp["trend"])}}


# ------------------------------------------------------------------ backtest

def backtest(d: pd.DataFrame, final: pd.Series, start: str) -> dict:
    """Score all three forecasters on every trading day since `start` whose target has passed."""
    out = {"from": None, "to": None, "by_h": {}}
    idx = final.index
    base = d[d.index >= start]
    for h, (label, off) in HORIZONS.items():
        o = base.index
        T = pd.DatetimeIndex([x + pd.DateOffset(**off) for x in o])
        ok = T <= idx[-1]
        o, T = o[ok], T[ok]
        if len(o) < 50:
            continue
        j = idx.searchsorted(T)
        y = np.log(final.to_numpy()[j] / base.loc[o, "S"].to_numpy())
        n = np.busday_count(o.to_numpy().astype("datetime64[D]"), T.to_numpy().astype("datetime64[D]"))
        P = params(base.loc[o], n)
        ls = {m: logscore(P[m], y) for m in MODELS}
        pits = {m: pit(P[m], y) for m in MODELS}
        lags = int(np.median(n))
        row = {"n": int(len(o)), "lags": lags, "label": label}
        for m in MODELS:
            row[m] = {"ls": round(float(ls[m].mean()), 3),
                      "cov50": round(float(np.mean(np.abs(pits[m] - 0.5) <= 0.25)), 3),
                      "cov90": round(float(np.mean(np.abs(pits[m] - 0.5) <= 0.45)), 3)}
        for a, b in (("board", "rw"), ("market", "rw"), ("board", "market")):
            mean, se = nw_mean(ls[a] - ls[b], lags)
            row[f"{a}_vs_{b}"] = {"d": round(mean, 4), "lo": round(mean - 1.645 * se, 4), "hi": round(mean + 1.645 * se, 4)}
        cum = pd.DataFrame({"board": np.cumsum(ls["board"] - ls["rw"]), "market": np.cumsum(ls["market"] - ls["rw"])}, index=o)
        cm = cum.resample("ME").last().dropna()
        row["cum"] = {"t": [x.strftime("%Y-%m-%d") for x in cm.index],
                      "board": [round(float(v), 2) for v in cm["board"]], "market": [round(float(v), 2) for v in cm["market"]]}
        out["by_h"][h] = row
        out["from"] = out["from"] or o[0].strftime("%Y-%m-%d")
        out["to"] = o[-1].strftime("%Y-%m-%d")
    return out


def build(px: pd.Series, iv: pd.Series | None, bill: pd.Series, path: pathlib.Path, record: bool, bt_start: str,
          gold: pd.Series | None = None) -> dict:
    run_day = pd.Timestamp(dt.datetime.now(dt.timezone.utc).date())
    final = px[px.index < run_day].dropna()
    d = inputs(final, iv, bill, gold)
    log = update_log(path, final, d, record)
    return {
        "model": {"half_life": HALF_LIFE, "tilt": TILT, "ewma": EWMA_LAMBDA, "lr_min_years": LR_MIN_YEARS, "fixed": FIXED,
                  "challengers": {"from": CHALLENGERS_FROM, "heavy_nu": HEAVY_NU, "har_min_years": HAR_MIN_YEARS,
                                  "ratio_half_life_years": RATIO_HALF_LIFE_Y if gold is not None else None}},
        "today": today(d, final),
        "live": live_summary(log),
        "backtest": backtest(d, final, bt_start),
    }


def reference_fan(px: pd.Series, iv: pd.Series | None, bill: pd.Series, premium: float = 0.0, tilt: bool = False) -> dict:
    """Median path and bands for a reference asset (e.g. an equity index), same volatility engine.

    premium: expected excess return over the bill (e.g. an equity risk premium); no momentum tilt by default.
    """
    run_day = pd.Timestamp(dt.datetime.now(dt.timezone.utc).date())
    final = px[px.index < run_day].dropna()
    d = inputs(final, iv, bill).copy()
    if not tilt:
        d["trend"] = 0.0
    d["r"] = d["r"] + premium
    o = d.index[-1]
    n1y = bdays(o, target_date(o, "1y"))
    return fan_from(d, o, n1y)
