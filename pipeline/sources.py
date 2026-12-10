"""Data streams for the silver and palladium boards.

Every series is cached in data/cache/ (git-ignored), so a failed source falls back to its last
good copy. The fetch helpers follow the gold board's: primary publishers where they exist, no FRED
(it resets connections from GitHub's runners), one status line per source in the run log.
"""
from __future__ import annotations

import datetime as dt
import html
import io
import json
import math
import pathlib
import re
import time

import numpy as np
import pandas as pd
import requests

ROOT = pathlib.Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "cache"
UA = {"User-Agent": "Mozilla/5.0 (compatible; metal-boards/1.0)"}
STATUS: dict[str, dict] = {}
TODAY = pd.Timestamp(dt.date.today())


# --------------------------------------------------------------------------- plumbing

def get(url: str, timeout: int = 60, tries: int = 3, json_body: dict | None = None) -> requests.Response:
    """GET (or POST with a JSON body) with retries and backoff."""
    err = ""
    for i in range(tries):
        try:
            if json_body is None:
                r = requests.get(url, headers=UA, timeout=timeout)
            else:
                r = requests.post(url, headers=UA, timeout=timeout, json=json_body)
            if r.status_code == 200:
                return r
            err = f"HTTP {r.status_code}"
        except requests.RequestException as e:  # timeouts, resets
            err = type(e).__name__
        time.sleep(4 * (i + 1))
    raise RuntimeError(err)


def load_cache(name: str) -> pd.DataFrame:
    f = CACHE / f"{name}.csv"
    if not f.exists():
        return pd.DataFrame()
    return pd.read_csv(f, index_col=0, parse_dates=True)


def save_cache(name: str, df: pd.DataFrame) -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    df.sort_index().to_csv(CACHE / f"{name}.csv", float_format="%.6g")


def merge(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    if old.empty:
        return new.sort_index()
    keep = old[~old.index.isin(new.index)]
    return pd.concat([keep, new]).sort_index()


def cached(name: str, fetch, offline: bool, full: bool = False) -> pd.DataFrame:
    """Return the series `name`, refreshed from `fetch(start)` unless offline.

    fetch gets the date from which new data is needed (None = full history).
    With full=True the fetched frame replaces the cache instead of extending it.
    """
    old = load_cache(name)
    if offline:
        STATUS[name] = {"ok": None, "note": "offline rebuild"}
        df = old
    else:
        start = None if (old.empty or full) else old.index[-1] - pd.Timedelta(days=60)
        try:
            new = fetch(start)
            if new.empty:
                raise RuntimeError("empty response")
            df = new.sort_index() if full else merge(old, new)
            save_cache(name, df)
            STATUS[name] = {"ok": True}
        except Exception as e:  # keep the board alive on the last good copy
            STATUS[name] = {"ok": False, "note": str(e)[:160]}
            df = old
        print(f"  {name}: {'ok' if STATUS[name]['ok'] else 'FAILED ' + STATUS[name]['note']} ({len(df)} rows)", flush=True)
    if not df.empty:
        STATUS[name]["last"] = df.index[-1].strftime("%Y-%m-%d")
    return df


def note(key: str, ok: bool, msg: str = "") -> None:
    STATUS[key] = {"ok": ok, "last": TODAY.strftime("%Y-%m-%d")} if ok else {"ok": False, "note": msg[:160]}
    print(f"  {key}: {'ok' if ok else 'FAILED ' + msg[:160]}", flush=True)


def s_of(df: pd.DataFrame, col: str = "v") -> pd.Series:
    return df[col].dropna() if (not df.empty and col in df) else pd.Series(dtype=float)


def _frame(idx, vals) -> pd.DataFrame:
    df = pd.DataFrame({"v": pd.to_numeric(pd.Series(list(vals)), errors="coerce").values}, index=pd.DatetimeIndex(idx))
    df = df.dropna().sort_index()
    return df[~df.index.duplicated(keep="last")]


# --------------------------------------------------------------------------- market prices (Yahoo)

def yahoo(symbol: str):
    def fetch(start):
        p1 = int(pd.Timestamp(start or "2000-01-01").timestamp())
        p2 = int((TODAY + pd.Timedelta(days=2)).timestamp())
        last_err = None
        for host in ("query1", "query2"):
            url = (f"https://{host}.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(symbol)}"
                   f"?period1={p1}&period2={p2}&interval=1d")
            try:
                j = get(url).json()["chart"]["result"][0]
                off = j["meta"].get("gmtoffset", 0)
                ts = j["timestamp"]
                close = j["indicators"]["quote"][0]["close"]
                # bars sit at local midnight (futures, FX) or the open (stocks, indices); the live bar of a
                # CME evening session belongs to the next trade date, hence the 6-hour shift (as on the gold board)
                idx = [pd.Timestamp(dt.datetime.fromtimestamp(t + off + 6 * 3600, dt.timezone.utc).date()) for t in ts]
                s = pd.Series(close, index=idx, dtype="float64").dropna()
                s = s[s > 0]
                s = s[~s.index.duplicated(keep="last")]
                return s.to_frame("v")
            except Exception as e:
                last_err = e
        raise RuntimeError(f"yahoo {symbol}: {last_err}")
    return fetch


def yahoo_last(symbol: str, max_age_days: int = 7):
    """Latest daily close of a Yahoo symbol as (value, ISO date), or None if missing or stale."""
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{requests.utils.quote(symbol)}?interval=1d&range=10d"
        j = get(url, timeout=30, tries=2).json()["chart"]["result"][0]
        pairs = [(t, c) for t, c in zip(j["timestamp"], j["indicators"]["quote"][0]["close"]) if c]
        t, c = pairs[-1]
        day = dt.datetime.fromtimestamp(t + 6 * 3600, dt.timezone.utc).date()
        if (TODAY.date() - day).days > max_age_days:
            return None
        return float(c), day.isoformat()
    except Exception:
        return None


MONTH_CODE = {1: "F", 2: "G", 3: "H", 4: "J", 5: "K", 6: "M", 7: "N", 8: "Q", 9: "U", 10: "V", 11: "X", 12: "Z"}


def futures_curve(root: str, exch: str, months: tuple[int, ...], ahead: int = 26, roll_days: int = 35) -> list[dict]:
    """Settlement prices of the listed contract months for the next two years (CME data via Yahoo).

    Expiry is approximated as the third-last business day of the delivery month; the delivery-month
    contract trades thinly and the continuous front-month symbol has rolled past it.
    """
    out = []
    for k in range(ahead):
        m = TODAY + pd.DateOffset(months=k)
        if m.month not in months:
            continue
        expiry = pd.Timestamp(m.year, m.month, 1) + pd.offsets.BMonthEnd(0) - pd.offsets.BDay(2)
        if expiry <= TODAY + pd.Timedelta(days=roll_days):
            continue
        sym = f"{root}{MONTH_CODE[m.month]}{m.year % 100:02d}.{exch}"
        last = yahoo_last(sym)
        if last:
            out.append({"sym": sym, "t": expiry.strftime("%Y-%m-%d"), "v": round(last[0], 3), "asof": last[1]})
    newest = max((x["asof"] for x in out), default=None)
    return [x for x in out if (pd.Timestamp(newest) - pd.Timestamp(x["asof"])).days <= 3]


# --------------------------------------------------------------------------- rates and the dollar (primary publishers)

def treasury(curve: str, col: str, first_year: int):
    """One maturity from the daily Treasury par yield curve ('nominal') or real yield curve ('real')."""
    typ = {"nominal": "daily_treasury_yield_curve", "real": "daily_treasury_real_yield_curve"}[curve]

    def fetch(start):
        frames = []
        for y in range(first_year if start is None else start.year, TODAY.year + 1):
            url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                   f"daily-treasury-rates.csv/{y}/all?type={typ}&field_tdr_date_value={y}&page&_format=csv")
            df = pd.read_csv(io.StringIO(get(url).text))
            cols = {c.strip().upper(): c for c in df.columns}
            frames.append(_frame(pd.to_datetime(df[cols["DATE"]], format="%m/%d/%Y"), df[cols[col]]))
        return pd.concat(frames).sort_index()
    return fetch


TSY_MAT = {"1 MO": 1 / 12, "1.5 MONTH": 1.5 / 12, "2 MO": 2 / 12, "3 MO": 0.25, "4 MO": 4 / 12, "6 MO": 0.5, "1 YR": 1,
           "2 YR": 2, "3 YR": 3, "5 YR": 5, "7 YR": 7, "10 YR": 10, "20 YR": 20, "30 YR": 30}


def treasury_curve_latest(curve: str) -> dict | None:
    """Latest daily Treasury par curve (nominal or real) as maturities in years and yields in %."""
    typ = {"nominal": "daily_treasury_yield_curve", "real": "daily_treasury_real_yield_curve"}[curve]
    for y in (TODAY.year, TODAY.year - 1):
        url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
               f"daily-treasury-rates.csv/{y}/all?type={typ}&field_tdr_date_value={y}&page&_format=csv")
        df = pd.read_csv(io.StringIO(get(url).text))
        if df.empty:
            continue
        df.columns = [c.strip().upper() for c in df.columns]
        df["DATE"] = pd.to_datetime(df["DATE"], format="%m/%d/%Y")
        row = df.sort_values("DATE").iloc[-1]
        pts = sorted((TSY_MAT[c], float(row[c])) for c in df.columns if c in TSY_MAT and pd.notna(row[c]))
        return {"date": row["DATE"].strftime("%Y-%m-%d"), "m": [p[0] for p in pts], "y": [p[1] for p in pts]}
    return None


def fwd(c: dict, t: float, m: float) -> float:
    """Forward m-year yield starting in t years, treating par yields as zero rates (small error at these levels)."""
    Y = lambda x: float(np.interp(x, c["m"], c["y"]))  # noqa: E731
    return ((t + m) * Y(t + m) - t * Y(t)) / m


def fed_broad_dollar(start):
    """Nominal broad dollar index, Federal Reserve H.10 (the series FRED calls DTWEXBGS)."""
    s = start or pd.Timestamp("2006-01-01")
    url = ("https://www.federalreserve.gov/datadownload/Output.aspx?rel=H10&series=122e3bcb627e8e53f1bf72a1a09cfb81"
           f"&lastobs=&from={s:%m/%d/%Y}&to={TODAY:%m/%d/%Y}&filetype=csv&label=include&layout=seriescolumn")
    df = pd.read_csv(io.StringIO(get(url, timeout=120).text), skiprows=5)
    return _frame(pd.to_datetime(df["Time Period"]), df["JRXWTFB_N.B"])


def fomc_sep() -> dict | None:
    """Latest FOMC Summary of Economic Projections: fed funds median, central tendency and range by year."""
    page = get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm").text
    ds = sorted(set(re.findall(r"fomcprojtabl(\d{8})\.htm", page)))
    if not ds:
        return None
    d = ds[-1]
    url = f"https://www.federalreserve.gov/monetarypolicy/fomcprojtabl{d}.htm"
    resp = get(url)
    resp.encoding = "utf-8"
    t = resp.text
    tab = t[t.find("<table"): t.find("</table>")]
    rows = [[html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", rw, re.S)]
            for rw in re.findall(r"<tr[^>]*>(.*?)</tr>", tab, re.S)]
    years = next(rw for rw in rows if rw and rw[0][:2] == "20")
    k = years.index(years[0], 1) if years.count(years[0]) > 1 else len(years)
    years = years[:k]
    ff = next(rw for rw in rows if rw and rw[0].startswith("Federal funds rate"))

    def rng(x):
        p = [float(v) for v in re.split(r"[–—-]", x) if v.strip()]
        return [p[0], p[-1]] if p else None

    out = []
    for i, yr in enumerate(years):
        med = ff[1 + i]
        if not med:
            continue
        out.append({"year": yr, "med": float(med), "ct": rng(ff[1 + k + i]), "range": rng(ff[1 + 2 * k + i])})
    return {"date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "url": url, "ffr": out}


SPF_URL = ("https://www.philadelphiafed.org/-/media/frbp/assets/surveys-and-data/survey-of-professional-forecasters/"
           "data-files/files/median_tbond_level.xlsx")


def spf_tbond() -> dict:
    """Philadelphia Fed Survey of Professional Forecasters: median 10-year Treasury yield, latest survey.

    TBOND1 is the quarter before the survey (an estimate), TBOND2 the survey quarter, TBOND3-6 the next
    four quarters; TBONDA-D are annual averages for the survey year and the three after.
    """
    x = pd.read_excel(io.BytesIO(get(SPF_URL).content))
    row = x.dropna(subset=["TBOND2"]).iloc[-1]
    y, q = int(row["YEAR"]), int(row["QUARTER"])
    quarters = []
    for k in range(2, 7):
        p = pd.Period(year=y, quarter=q, freq="Q") + (k - 2)
        quarters.append({"q": f"{p.year} Q{p.quarter}", "t": (p.start_time + (p.end_time - p.start_time) / 2).strftime("%Y-%m-%d"),
                         "v": round(float(row[f"TBOND{k}"]), 2)})
    annual = [{"year": y + i, "v": round(float(row[f"TBOND{c}"]), 2)} for i, c in enumerate("ABCD") if pd.notna(row[f"TBOND{c}"])]
    return {"survey": f"{y} Q{q}", "quarters": quarters, "annual": annual,
            "url": "https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/survey-of-professional-forecasters"}


# --------------------------------------------------------------------------- uncertainty and geopolitics

def gpr_daily(_start):
    """Daily geopolitical risk (Caldara & Iacoviello): total, acts and threats."""
    r = get("https://www.matteoiacoviello.com/gpr_files/data_gpr_daily_recent.xls", timeout=90)
    df = pd.read_excel(io.BytesIO(r.content))
    df.index = pd.to_datetime(df["date"])
    return df[["GPRD", "GPRD_ACT", "GPRD_THREAT"]].rename(columns={"GPRD": "v", "GPRD_ACT": "act", "GPRD_THREAT": "threat"}).dropna(subset=["v"])


GPR_COUNTRIES = ("RUS", "ZAF", "UKR", "MEX", "PER", "CHN", "USA")


def gpr_monthly(_start):
    """Monthly GPR with country-specific indices (share of articles about each country's geopolitical risk)."""
    r = get("https://www.matteoiacoviello.com/gpr_files/data_gpr_export.xls", timeout=120)
    df = pd.read_excel(io.BytesIO(r.content))
    df.index = pd.to_datetime(df["month"])
    cols = ["GPR"] + [f"GPRC_{c}" for c in GPR_COUNTRIES]
    return df[cols].dropna(subset=["GPR"]).rename(columns={"GPR": "v"})


def tpu_daily(_start):
    """Daily trade policy uncertainty (Caldara, Iacoviello, Molligo, Prestipino & Raffo), Federal Reserve Board staff."""
    r = get("https://www.matteoiacoviello.com/tpu_files/tpu_web_latest.xlsx", timeout=120)
    df = pd.read_excel(io.BytesIO(r.content), sheet_name="TPU_DAILY")
    return _frame(pd.to_datetime(df["DATE"]), df["TPUD_index"])


def epu_daily(_start):
    """Daily US economic policy uncertainty index, Baker, Bloom and Davis."""
    df = pd.read_csv(io.StringIO(get("https://www.policyuncertainty.com/media/All_Daily_Policy_Data.csv", timeout=90).text))
    df = df[df["year"] >= 2000]
    return _frame(pd.to_datetime(df[["year", "month", "day"]]), df["daily_policy_index"])


# --------------------------------------------------------------------------- positioning, stocks, demand

def cftc(code: str):
    """Managed-money positions and open interest, CFTC disaggregated futures-only report."""
    def fetch(start):
        since = (start or pd.Timestamp("2006-01-01")).strftime("%Y-%m-%dT00:00:00")
        url = ("https://publicreporting.cftc.gov/resource/72hh-3qpy.json?"
               "$select=report_date_as_yyyy_mm_dd,open_interest_all,m_money_positions_long_all,m_money_positions_short_all"
               f"&$where=cftc_contract_market_code='{code}' AND report_date_as_yyyy_mm_dd>='{since}'"
               "&$order=report_date_as_yyyy_mm_dd&$limit=5000")
        rows = get(url).json()
        df = pd.DataFrame(rows)
        df.index = pd.to_datetime(df.pop("report_date_as_yyyy_mm_dd"))
        df = df.astype(float)
        df.columns = ["oi", "mm_long", "mm_short"]
        return df
    return fetch


CME_STOCKS = {
    "silver": ("https://www.cmegroup.com/delivery_reports/Silver_stocks.xls", "SILVER"),
    "palladium": ("https://www.cmegroup.com/delivery_reports/PA-PL_Stck_Rprt.xls", "PALLADIUM"),
}


def cme_stocks(metal: str):
    """Today's COMEX/NYMEX depository stocks (troy ounces): registered, eligible, total.

    CME publishes only the latest day; the history is the board's own record of these snapshots.
    """
    url, head = CME_STOCKS[metal]

    def fetch(_start):
        x = pd.read_excel(io.BytesIO(get(url, timeout=60).content), header=None)
        col0 = x[0].astype(str).str.strip().str.upper()
        start = col0[col0 == head].index[0]
        block = x.iloc[start:]
        c0 = block[0].astype(str).str.strip().str.upper()
        act = next(str(v) for v in block[6].dropna() if "Activity Date" in str(v))
        day = pd.to_datetime(act.split(":")[1].strip(), format="%m/%d/%Y")
        val = lambda lab: float(block.loc[c0[c0 == lab].index[0], 7])  # noqa: E731
        return pd.DataFrame({"registered": [val("TOTAL REGISTERED")], "eligible": [val("TOTAL ELIGIBLE")],
                             "total": [val("COMBINED TOTAL")]}, index=pd.DatetimeIndex([day]))
    return fetch


def bea_light_vehicles(_start):
    """US light-vehicle sales, seasonally adjusted annual rate (millions), BEA (the series FRED calls ALTSALES)."""
    x = pd.read_excel(io.BytesIO(get("https://apps.bea.gov/national/xls/gap_hist.xlsx", timeout=120).content),
                      sheet_name="Table 6", header=None)
    x = x.iloc[5:]
    x = x[pd.to_numeric(x[1], errors="coerce").notna() & pd.to_numeric(x[8], errors="coerce").notna()]
    idx = pd.to_datetime(x[0].astype(str).str.strip() + " " + x[1].astype(int).astype(str), format="%B %Y")
    return _frame(idx, x[8])


# --------------------------------------------------------------------------- the gold board's own forecast (reference series)

GOLD_BOARD = "https://nikwall.github.io/gold-board/data/board.json"


def gold_board_forecast() -> dict | None:
    """Today's gold forecast fan from the gold board (same author, same method, scored daily there)."""
    b = get(GOLD_BOARD, timeout=60, tries=2).json()
    f = b.get("forecast", {}).get("today")
    if not f or not f.get("fan"):
        return None
    return {"o": f["o"], "S": f["S"], "fan": f["fan"], "by_h": f.get("by_h"), "url": "https://nikwall.github.io/gold-board/#forecasts"}


# --------------------------------------------------------------------------- statistics helpers

def asof(s: pd.Series, when: pd.Timestamp) -> float:
    s = s[s.index <= when]
    return float(s.iloc[-1]) if len(s) else float("nan")


def r(x, n=2):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), n)


def dates(idx) -> list[str]:
    return [d.strftime("%Y-%m-%d") for d in idx]


def pctile(s: pd.Series, x: float) -> float:
    return float((s < x).mean()) if len(s) else float("nan")


def since_text(s: pd.Series, high: bool) -> str:
    """'highest since Mar 2008' style context for the last value."""
    last, prior = s.iloc[-1], s.iloc[:-1]
    hit = prior[prior >= last] if high else prior[prior <= last]
    if hit.empty:
        return f"{'highest' if high else 'lowest'} since the series began ({s.index[0].year})"
    d = hit.index[-1]
    if (s.index[-1] - d).days < 120:
        return ""
    return f"{'highest' if high else 'lowest'} since {d.strftime('%b %Y')}"


def ols_nw(y: np.ndarray, x: np.ndarray, lags: int = 4):
    """OLS slope with Newey-West (Bartlett) standard error, small-sample scaled."""
    n = len(y)
    X = np.column_stack([np.ones(n), x])
    b, *_ = np.linalg.lstsq(X, y, rcond=None)
    e = y - X @ b
    xinv = np.linalg.inv(X.T @ X)
    Xe = X * e[:, None]
    S = Xe.T @ Xe
    for lag in range(1, lags + 1):
        w = 1 - lag / (lags + 1)
        G = Xe[lag:].T @ Xe[:-lag]
        S += w * (G + G.T)
    V = xinv @ S @ xinv * n / (n - 2)
    return float(b[1]), float(math.sqrt(V[1, 1])), n


def dump(path: pathlib.Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf-8")
