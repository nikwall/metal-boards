"""Build data/research.json (lessons, papers, notes) and data/static/events.json
from the research runs in research/ (local only, git-ignored).

Run by hand after a research run:  python pipeline/research.py
The scheduled pipeline never touches these files.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "research"

# --------------------------------------------------------------------------- lessons
# Written for the board from research/01-04; every figure is from those files.
LESSONS = [
    dict(h="No one reliably forecasts the direction",
         p="Up to a year ahead, futures prices and analysts' targets do about as well as assuming no change. Silver futures missed by 0.98 to 1.03 times as much as a no-change forecast at horizons of one to twelve months. "
           "The LBMA survey's median missed the year's average price by about 9% (1997–2024); simply carrying last year's close forward missed by 10.5% for silver and 14.7% for palladium (2002–2025).",
         refs=["chinn2014", "kwas2021", "lamprecht2025"]),
    dict(h="The futures price is carry, not a view",
         p="Normally the curve sits above spot by about the interest rate, so it says little about direction. Backwardation and lease-rate spikes, as in palladium in January 2020 and London silver in October 2025 (lease rates near 39%), signal scarce metal today. "
           "Those are the moments when both metals are hardest to forecast: squeezes show up first as momentum and then as crash risk.",
         refs=["fama1987", "pindyck2001", "koijen2018", "radomski2026"]),
    dict(h="Where forecasting pays: volatility and tails",
         p="Volatility clusters and can be forecast; option-implied volatility helps where it exists (Cboe VXSLV for silver, nothing free for palladium). Tails are fat: days beyond four standard deviations are about eighty times as common as a normal curve implies. "
           "So the board forecasts a full distribution and is judged by the log score, which punishes a confident miss hardest, and by how often outcomes land inside its ranges.",
         refs=["szakmary2003", "corsi2009", "hansen2005", "gneiting2007a", "diebold1998"]),
    dict(metals=["silver"], h="Silver is high-beta gold, more so on the way down",
         p="Since 2000 silver has moved about 1.5 times gold's weekly move, with a correlation near 0.8; about 60% of its weekly variance is shared with gold. In weeks when gold fell the multiple was 1.65, against 1.31 when it rose. "
           "Gold does not lead silver at daily or weekly frequency: the two move together, so gold's price today does not forecast silver's tomorrow.",
         refs=["batten2015", "escribano1998", "lucey2006", "baur2014"]),
    dict(metals=["palladium"], h="Palladium is a car metal first",
         p="About four fifths of palladium goes into catalytic converters, and Russia mines about 40% of it. Its weekly correlation with gold since 2000 is only 0.40, and over rolling two-year windows it has ranged from about zero to 0.68. "
           "From 2016 to 2021 palladium rose 512% while gold rose 63%; from 2022 to 2024 it fell 69% while gold rose 32%. Beyond gold, equities explain most of its moves.",
         refs=["batten2015", "sensoy2013", "nornickel2019"]),
    dict(metals=["silver"], h="The gold/silver ratio drifts, and its pull back is slow",
         p="The ratio is about 84 today: high against 1973–2026 (median 64) but ordinary against the last ten years (median 81.5). Estimates of how fast it returns to normal range from a half-life of 14 to 40 months. "
           "Betting on that return has failed out of sample about as often as it has worked, so the board shows the ratio as a percentile, never as cheap or dear.",
         refs=["schweikert2018", "baur2020b", "silverinstitute2026"]),
    dict(h="Policy moves the metals when it surprises",
         p="Scheduled Fed decisions were priced in: on the 16 FOMC days of 2025–26 the metals moved no more than on other days. The unscheduled nomination of Kevin Warsh as Fed chair on 30 January 2026 coincided with silver's worst day since 1980 (−31%) and a 16% fall in palladium. "
           "Across commodities, a surprise tightening of 10 basis points lowers prices by about 0.6% at once, and metals respond more than farm goods.",
         refs=["scrimgeour_2015", "anzuini_lombardi_pagano_2013", "elder_miao_ramchander_2012"]),
    dict(h="The dollar matters; real yields less steadily than people think",
         p="Since 2006 a 1% stronger dollar has gone with weekly falls of about 2.6% in silver and 1.6% in palladium. The link to real yields is loose day to day: the 0.88-point rise in the 10-year real yield in 2026 implies a fall of about 2% in silver, against the 36% that happened. "
           "The fall was a shift in regime and positioning set off by policy news, not a stable sensitivity at work.",
         refs=["frankel_2014", "anzuini_lombardi_pagano_2013"]),
    dict(h="Geopolitics: who is involved matters more than how much is going on",
         p="On average a rise in global geopolitical risk barely moves either metal: since 2000 a one-standard-deviation jump has gone with weekly moves of +0.01% for silver and +0.24% for palladium, against typical weekly swings of about 5%. "
           "Wars that run through oil, interest rates and the dollar push both down, as the 2026 Iran war did (silver −19% and palladium −18% in its first month). Trade wars hit them as industrial metals: after the US tariffs of April 2025 silver fell 14% in four sessions, gold 6%. "
           "Palladium's own channel is Russian supply: it rose 14% to 22% in the 2014, 2018 and 2022 scares while gold stayed flat, and the premium faded within weeks once metal kept flowing.",
         refs=["caldara_iacoviello_2022", "baur2020", "yilanci_kilci_2021"]),
    dict(h="Trend and positioning: real premia, weak in one metal",
         p="Twelve-month trends have tended to continue in all 58 futures markets studied, silver and platinum among them (palladium was not in the sample), but the gain per market is small and partly reverses after a year. "
           "Hedgers' buying earns speculators a small premium over the following weeks. The board leans only slightly with the trend, and treats crowded positions as a warning, not a signal to time.",
         refs=["moskowitz2012", "kang2020", "gorton2013"]),
    dict(h="Deficits and targets are context, not forecasts",
         p="No study tests whether published supply deficits predict prices. Silver ran five years of deficits while its price rose almost fourfold and then fell by 60%. The board shows bank targets and balances with their sources and dates, but does not score or blend them.",
         refs=["lamprecht2025", "jacks2019"]),
    dict(h="Treat AI forecasts as unproven",
         p="In a large forecasting competition the six most accurate methods were statistical, and the best neural network lost to a simple ARIMA. Most machine-learning studies of precious metals compare one model with another, or report price-level errors without the no-change benchmark that would show whether they add anything.",
         refs=["makridakis2018", "pierdzioch2020"]),
]

NOTES = {
    "silver": {
        "method": "Silver has a daily option-implied volatility index (Cboe VXSLV, from SLV options, since 2022), so its forecast width blends recent and implied volatility, as on the gold board. "
                  "Two challengers run beside the board from 10 December 2026, fixed in advance and never retuned: 'heavy tails' (the board with Student t of 5 degrees of freedom at every horizon) and 'ratio' (the board plus a pull of the gold/silver ratio toward its long-run median, with a 36-month half-life). Their live scores appear once forecasts mature.",
        "gold": "Gold explains about 60% of silver's weekly moves, so silver's price chart carries gold as a light reference line. The link is strongest when rates and the dollar drive everything, as in 2026 (correlation 0.85), and weakest in squeezes, as in 2025 (0.62). A beta estimated in one regime misleads in the next.",
        "geopolitics": "Silver's supply is spread out (Mexico, Peru and China mine about half) and three quarters of it is a by-product of copper, lead, zinc and gold mining, so country risk has barely moved it. Its geopolitics runs through trade policy and the vaults: US tariff fears drew about 225 Moz into New York in 2025 and set up the London squeeze. In crises silver behaves as levered gold, with a beta near 1.9 in 2026, so it magnifies gold's move in either direction.",
        "policy": "For silver, three policy channels matter most today: the Fed's path and the dollar, India's import regime (a 15% duty since May 2026 and import permits since October), and the US threat of Section 232 tariffs, which pulled metal into New York in 2025 and drove the London squeeze. China's solar policy matters for the industrial half of demand.",
    },
    "palladium": {
        "method": "There is no free option-implied volatility for palladium, so its forecast width rests on recent realised volatility alone, reverting to the long-run level. Only the first two NYMEX contracts trade, so the 'futures' yardstick uses near-term carry and realised volatility. "
                  "One challenger runs beside the board from 10 December 2026, fixed in advance: 'heavy tails' (Student t of 5 degrees of freedom at every horizon). Its live scores appear once forecasts mature.",
        "gold": "Palladium's tie to gold is loose and unstable: correlation 0.40 since 2000, though 0.74 in 2026 as rates and the dollar pulled all metals down together. That tie has broken twice before. The platinum ratio says more about palladium than the gold ratio, because the two metals substitute in catalysts.",
        "geopolitics": "Russia and South Africa mined 79% of the world's palladium in 2025 (43% and 36%). Russia-specific scares lifted palladium sharply, by 22% in the days after the 2022 invasion, but the premium was gone within weeks as Nornickel found other routes; later sanctions and the US duty case moved it no more than ordinary weekly noise. With small surpluses expected for 2026 and 2027, a given disruption should move the price less than in 2022; that is an inference, not an estimate.",
        "policy": "For palladium, car rules dominate: US emissions standards were rolled back in 2026, the EU is softening its 2035 target, and China taxes new-energy vehicles again. Russia supplies about 40% of mined palladium and is not sanctioned; a US anti-dumping case failed at the ITC in May 2026.",
    },
}

# --------------------------------------------------------------------------- papers
SILVER_ONLY = {"escribano1998", "ciner2001", "lucey2006", "baur2014", "schweikert2018", "liu2019", "silverinstitute2026", "baur2020b",
               "mukherjee_mukherjee_das_2017", "zhang_et_al_2021_pv_silver", "radomski2026", "jacks2019"}
PALLADIUM_ONLY = {"pierdzioch2020", "xu2024", "nornickel2019", "huang2019"}
PREFER = {"batten2010": "02"}  # duplicate across runs: keep this run's entry
SKIP_PAPERS = {"baur_smales_2020"}  # same paper as baur2020
# geopolitics cards that repeat a driver series or a policy card
SKIP_EVENTS = {"gpr_global", "gpr_threats_acts", "russia_pgm_measures", "china_silver_exports", "us_metal_tariff_flows"}


CITE = {"silverinstitute2026": "Silver Institute", "nornickel2019": "Nornickel"}
PARTICLES = ("de", "van", "von", "del", "der", "della", "delle", "di", "le", "la")


def cite(p: dict) -> str:
    """Short in-text citation: 'Chinn & Coibion (2014)', 'Moskowitz et al. (2012)'."""
    if p["id"] in CITE:
        return f"{CITE[p['id']]} ({p['year']})"
    a = re.sub(r"\s*\(.*?\)", "", p["authors"]).strip()
    if re.search(r"^[^,]+, (?:[A-Z][a-z]?\.[ -]?)+", a):          # 'Surname, I. J., Surname, I. and Surname, I.'
        toks = [t.strip() for t in re.split(r",|\band\b|&", a) if t.strip()]
        names = [t for t in toks if not re.fullmatch(r"(?:[A-Z][a-z]?\.[ -]?)+", t)]
    else:                                                            # 'First Last, First Last and First Last'
        names = []
        for t in [t.strip() for t in re.split(r",|\band\b|&", a) if t.strip()]:
            w = t.split()
            i = len(w) - 1
            while i > 0 and w[i - 1].lower() in PARTICLES:
                i -= 1
            names.append(" ".join(w[i:]))
    names = [n[0].upper() + n[1:] for n in names]
    s = names[0] if len(names) == 1 else " & ".join(names) if len(names) == 2 else f"{names[0]} et al."
    return f"{s} ({p['year']})"


def blocks(path: Path) -> list:
    out = []
    for b in re.findall(r"```json\n(.*?)```", path.read_text(encoding="utf-8"), re.S):
        try:
            out.append(json.loads(b))
        except json.JSONDecodeError as e:
            print(f"  skipped a JSON block in {path.name}: {e}")
    return out


def main():
    papers, events = {}, []
    for f in sorted(RES.glob("0[1-4]_*.md")):
        run = f.name[:2]
        for j in blocks(f):
            if not isinstance(j, list) or not j or not isinstance(j[0], dict):
                continue
            if "authors" in j[0]:
                for p in j:
                    if p["id"] in SKIP_PAPERS:
                        continue
                    if p["id"] in papers and PREFER.get(p["id"]) != run:
                        continue
                    p = {k: p.get(k) for k in ("id", "group", "year", "authors", "title", "venue", "url", "question", "finding", "use")}
                    if p["id"] in SILVER_ONLY:
                        p["metals"] = ["silver"]
                    elif p["id"] in PALLADIUM_ONLY:
                        p["metals"] = ["palladium"]
                    if p["group"] in ("silver", "palladium"):
                        p["metals"] = [p["group"]]
                    p["cite"] = cite(p)
                    papers[p["id"]] = p
            elif "mechanism" in j[0]:
                events += j
    ids = set(papers)
    for l in LESSONS:
        miss = [r for r in l["refs"] if r not in ids]
        if miss:
            print("  lesson refs missing:", l["h"], miss)
            l["refs"] = [r for r in l["refs"] if r in ids]
    out = {"lessons": LESSONS, "papers": sorted(papers.values(), key=lambda p: (p["year"], p["id"])), "notes": NOTES}
    (ROOT / "data" / "research.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    seen, ev = set(), []
    for e in events:
        if e["id"] in seen or e["id"] in SKIP_EVENTS:
            continue
        seen.add(e["id"])
        ev.append(e)
    (ROOT / "data" / "static" / "events.json").write_text(json.dumps({"checked": "2026-12-10", "events": ev}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"research.json: {len(LESSONS)} lessons, {len(papers)} papers; events.json: {len(ev)} events "
          f"({sum(e['group'] == 'policy' for e in ev)} policy, {sum(e['group'] == 'geopolitics' for e in ev)} geopolitics)")


if __name__ == "__main__":
    main()
