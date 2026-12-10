import { mainChart, lineChart, tileSpark, parseT, fmtDay, fmtMonth, valueAt, interp } from "./charts.js?v=20261210g";

/* ------------------------------------------------------------------ setup */
const METAL = document.documentElement.dataset.metal;
const CFG = {
  silver: { name: "Silver", nd: 2, live: "XAG", sib: ["palladium", "Palladium"] },
  palladium: { name: "Palladium", nd: 0, live: "XPD", sib: ["silver", "Silver"] },
}[METAL];
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = (d = 0) => new Intl.NumberFormat("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const MINUS = "−";
const sign = (v) => (v > 0 ? "+" : v < 0 ? MINUS : "");
const pct = (v, d = 1) => (v == null ? "n/a" : `${sign(+v.toFixed(d))}${nf(d).format(Math.abs(v))}%`);
const num = (v, d = 0) => (v < 0 ? MINUS : "") + nf(d).format(Math.abs(v));
const mfix = (t) => String(t).replace(/(^|[\s(])-(?=\d)/g, `$1${MINUS}`);
const money = (v, d = CFG.nd) => (v == null ? "n/a" : (v < 0 ? MINUS : "") + "$" + nf(d).format(Math.abs(v)));
const tickMoney = (v) => "$" + nf(Number.isInteger(v) ? 0 : CFG.nd).format(v);
const day = (s) => fmtDay(parseT(s));
const sent = (x) => (x ? (/[.!?]$/.test(x.trim()) ? x.trim() : `${x.trim()}.`) : "");
const G = (x) => `<span class="g">${x}</span>`;

let B, R;
const state = { range: localStorage.getItem(`mb-range-${METAL}`) || "1Y", refs: JSON.parse(localStorage.getItem("mb-refs") || '{"gold":true,"msci":true,"us10y":true}'), group: "all" };

const COLV = () => getComputedStyle(document.documentElement).getPropertyValue("--c").trim();
const RGB = () => getComputedStyle(document.documentElement).getPropertyValue("--c-rgb").trim();
const LG = {
  line: () => `<svg width="18" height="8" aria-hidden="true"><line x1="1" y1="4" x2="17" y2="4" stroke="${COLV()}" stroke-width="2" stroke-linecap="round"/></svg>`,
  dots: () => `<svg width="18" height="8" aria-hidden="true"><line x1="2" y1="4" x2="17" y2="4" stroke="${COLV()}" stroke-width="2" stroke-dasharray="0.1 4.5" stroke-linecap="round"/></svg>`,
  band50: () => `<svg width="14" height="10" aria-hidden="true"><rect width="14" height="10" fill="rgba(${RGB()},0.23)"/></svg>`,
  band90: () => `<svg width="14" height="10" aria-hidden="true"><rect width="14" height="10" fill="rgba(${RGB()},0.10)"/></svg>`,
  mark: () => '<svg width="10" height="14" aria-hidden="true"><line x1="5" y1="1" x2="5" y2="13" stroke="#767676" stroke-width="1.5" stroke-linecap="round"/><circle cx="5" cy="7" r="3.5" fill="#767676" stroke="#fff" stroke-width="1"/></svg>',
  ring: () => '<svg width="10" height="14" aria-hidden="true"><circle cx="5" cy="7" r="3.4" fill="#fff" stroke="#767676" stroke-width="1.5"/></svg>',
  ref: () => '<svg width="18" height="8" aria-hidden="true"><line x1="1" y1="4" x2="9" y2="4" stroke="#ababab" stroke-width="1.5"/><line x1="11" y1="4" x2="17" y2="4" stroke="#ababab" stroke-width="1.5" stroke-dasharray="0.1 3" stroke-linecap="round"/></svg>',
  grey: () => '<svg width="18" height="8" aria-hidden="true"><line x1="1" y1="4" x2="17" y2="4" stroke="#767676" stroke-width="1.5" stroke-dasharray="5 3"/></svg>',
  grey2: () => '<svg width="18" height="8" aria-hidden="true"><line x1="1" y1="4" x2="17" y2="4" stroke="#ababab" stroke-width="1.5" stroke-dasharray="1 3" stroke-linecap="round"/></svg>',
};
const legend = (items) => `<div class="legend">${items.map(([k, t]) => `<span>${LG[k]()}${t}</span>`).join("")}</div>`;
const SIG = { 1: ["t", "Tailwind"], 0: ["n", "Neutral"], "-1": ["h", "Headwind"], null: ["x", "Context"] };
const sigHTML = (s) => { const k = SIG[s] || SIG.null; return `<span class="sig"><i class="mk ${k[0]}"></i>${k[1]}</span>`; };
const GROUPS = [["geopolitics", "Geopolitics"], ["policy", "Policy"], ["market", "Market"]];
const GROUP_INTRO = {
  geopolitics: "Wars, sanctions and threats, read from newspaper-based indices; for supply-concentrated metals, who is involved matters more than how much is going on.",
  policy: "Central banks, trade and industrial policy: the Fed's path, real yields, the dollar, tariffs, duties and rules on what cars and solar panels must contain.",
  market: "Prices, positioning and physical demand: gold, the industrial cycle, relative prices, the trend, hedge funds and exchange stocks.",
};

const surname = (n) => n.trim().match(/((?:[Dd]e |[Vv]an |[Vv]on |[Dd]el )?\S+)$/)[1];
const shortRef = (p) => {
  if (p.cite) return p.cite;
  const names = p.authors.split(/, | and | & /).map(surname);
  return `${names.length > 2 ? `${names[0]} et al.` : names.join(" & ")} (${p.year})`;
};
const refLink = (id) => { const p = (R.papers || []).find((x) => x.id === id); return p ? `<a href="#research/p-${id}">${esc(shortRef(p))}</a>` : ""; };
let drawPapers = () => {};

async function init() {
  try {
    const [b, r] = await Promise.all([
      fetch(`../data/${METAL}/board.json`, { cache: "no-cache" }).then((x) => x.json()),
      fetch("../data/research.json", { cache: "no-cache" }).then((x) => x.json()).catch(() => ({ papers: [], lessons: [] })),
    ]);
    B = b; R = r;
  } catch (e) {
    $("#app").innerHTML = '<p class="err wrap">The data could not be loaded. Please try again in a minute.</p>';
    return;
  }
  stamp(); renderNow(); renderDrivers(); renderResearch();
  route(); window.addEventListener("hashchange", route);
  live(); setInterval(() => { if (!document.hidden) live(); }, 60000);
}

function stamp() {
  const d = new Date(B.updated);
  $("#stamp").innerHTML = `updated ${d.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}<a class="sib" href="../${CFG.sib[0]}/">${CFG.sib[1]}</a><a class="sib" href="https://nikwall.github.io/gold-board/">Gold</a>`;
}

function route() {
  const id = (location.hash || "#now").slice(1).split("/")[0];
  const view = ["now", "drivers", "research"].includes(id) ? id : "now";
  $$("section.view").forEach((s) => s.classList.toggle("on", s.id === `v-${view}`));
  $$("nav.tabs a").forEach((a) => { if (a.getAttribute("href") === `#${view}`) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  const anchor = location.hash.split("/")[1];
  if (anchor && view === "research" && state.group !== "all") { state.group = "all"; drawPapers(); }
  if (anchor) { const el = document.getElementById(anchor); if (el) { el.scrollIntoView({ block: "start" }); return; } }
  window.scrollTo(0, 0);
}

/* ------------------------------------------------------------------ now */
function renderNow() {
  const v = $("#v-now");
  const refBtn = (k, l) => `<button data-ref="${k}" aria-pressed="${state.refs[k] !== false}">${LG.ref()}${l}</button>`;
  v.innerHTML = `
  <div class="block hero">
    <div class="label">${CFG.name}, US dollars per troy ounce</div>
    <div class="price" id="price"></div>
    <div class="chgs" id="chgs"></div>
    <div class="small" id="rec" style="margin-top:8px"></div>
    <div class="live" id="live" hidden></div>
  </div>
  <div class="block">
    <div class="chart-head"><h2>Price and outlook</h2>
      <span class="seg" id="rng">${["6M", "1Y", "5Y", "10Y"].map((r) => `<button data-r="${r}">${r}</button>`).join("")}</span></div>
    <div class="chart" id="c-main"></div>
    <div class="legend">
      <span>${LG.line()}${CFG.name}</span><span>${LG.dots()}Board forecast (median)</span>
      <span>${LG.band50()}Half the chances</span><span>${LG.band90()}Nine in ten</span><span>${LG.mark()}Published: end of period</span><span>${LG.ring()}Published: period average</span>
    </div>
    <div class="legend" id="reftog">${refBtn("gold", "Gold")}${refBtn("msci", "MSCI World")}${refBtn("us10y", "US 10-year yield")}</div>
    <p class="note" id="n-main"></p>
  </div>
  <div class="block">
    <div class="chart-head"><h2>Drivers</h2><a class="small" href="#drivers">Detail, rules and sources</a></div>
    ${[GROUPS[2], GROUPS[1], GROUPS[0]].map(([g, t]) => driverGroup(g, t)).join("")}
    ${eventsShort()}
    <p class="note" style="margin-top:14px">Each tile: the trajectory over the last 12 months (two years for monthly series) and, dotted, the path a market or forecaster publishes, with its band where one exists. Each driver is marked by one fixed rule written on the Drivers tab; "context" means the evidence gives no reliable direction. The count is not a forecast and not a recommendation.</p>
  </div>
  <div class="block">
    <div class="kicker">In brief</div>
    ${B.summary.map((s, i) => `<p class="${i ? "" : "lead"}">${esc(s)}</p>`).join("")}
  </div>
  ${forecastBlock()}`;
  $("#rng").addEventListener("click", (e) => { const r = e.target.closest("button")?.dataset.r; if (r) { state.range = r; localStorage.setItem(`mb-range-${METAL}`, r); priceChart(); } });
  $("#reftog").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    const k = b.dataset.ref; state.refs[k] = !(state.refs[k] !== false);
    b.setAttribute("aria-pressed", state.refs[k]); localStorage.setItem("mb-refs", JSON.stringify(state.refs)); priceChart();
  });
  B.drivers.forEach((d) => {
    const host = $(`.ts[data-id="${d.id}"]`);
    if (host && d.spark) tileSpark(host, d.spark, { proj: tileProj(d), histDays: d.id === "cars" || d.id.startsWith("gpr_") ? 730 : 365 });
  });
  hero(); priceChart();
}

function hero() {
  const p = B.price;
  $("#price").textContent = money(p.last);
  $("#chgs").innerHTML = [["d1", "day"], ["m1", "1 month"], ["ytd", "this year"], ["y1", "1 year"], ["y5", "5 years"]]
    .map(([k, l]) => `<span><b>${pct(p.chg[k])}</b><i>${l}</i></span>`).join("");
  $("#rec").textContent = p.dd > -1 ? `Record close, ${day(p.date)}.`
    : `${pct(p.dd, 0)} from the record ${money(p.ath)} (${day(p.ath_date)}). Latest close ${day(p.date)}.`;
}

/* rebased reference series for the main chart */
function refSeries(k, t0, tNow, S) {
  const R0 = B.refs[k]; if (!R0) return null;
  const ts = R0.series.t.map(parseT), vs = R0.series.v;
  const r0 = valueAt(ts, vs, tNow); if (!r0) return null;
  const keep = ts.map((t, i) => (t >= t0 && t <= tNow ? i : -1)).filter((i) => i >= 0);
  const out = { label: { gold: "gold", msci: "MSCI World", us10y: "10y yield" }[k], t: keep.map((i) => ts[i]), y: keep.map((i) => (S * vs[i]) / r0) };
  const P = R0.proj;
  let pt = null, pv = null;
  if (P && P.t && P.t.length > 1) {
    pt = [tNow, ...P.t.slice(1).map(parseT)];
    pv = P.v.slice();
    out.pt = pt; out.py = [S, ...pv.slice(1).map((x) => (S * x) / pv[0])];
  }
  const isY = k === "us10y";
  const fmtR = (x) => (isY ? `${nf(2).format(x)}%` : k === "gold" ? `$${nf(0).format(x)}` : nf(0).format(x));
  const chg = (x, base) => (isY ? `${sign(+(x - base).toFixed(2))}${nf(2).format(Math.abs(x - base))} pp` : pct(100 * (x / base - 1)));
  out.tipVal = (t, future) => {
    if (!future) { const x = valueAt(ts, vs, t); return x == null ? "" : `<b>${fmtR(x)}</b> ${G(`(${chg(x, r0)} to today)`)}`; }
    if (!pt) return "";
    const x = interp([parseT(P.t[0]), ...pt.slice(1)], pv, t);
    return x == null ? "" : `<b>${fmtR(x)}</b> ${G(`(${chg(x, pv[0])})`)}`;
  };
  return out;
}

function priceChart() {
  $$("#rng button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.r === state.range));
  const P = B.price.series, t = P.t.map(parseT), y = P.v;
  const tNow = t[t.length - 1], S = y[y.length - 1];
  const back = { "6M": 183, "1Y": 366, "5Y": 1827, "10Y": 3653 }[state.range] * 864e5;
  const i0 = t.findIndex((x) => x >= tNow - back);
  const F = B.forecast?.today;
  // the fan starts at the forecast origin (last settled close); anchor it at today's point
  let fan = null;
  if (F) {
    const ft = F.fan.t.map(parseT);
    const k = ft.map((x, i) => (x > tNow ? i : -1)).filter((i) => i >= 0);
    const sc = S / F.S;  // keep the fan's percentage spread, centred on today's close
    fan = { t: [tNow, ...k.map((i) => ft[i])], q: F.fan.q.map((row) => [S, ...k.map((i) => row[i] * sc)]) };
  }
  const TG = B.targets;
  // published forecasts up to the end of the board's own horizon (later ones are listed on the Drivers tab)
  const tMax = fan ? fan.t[fan.t.length - 1] + 45 * 864e5 : Infinity;
  const marks = (TG?.groups || []).filter((g) => parseT(g.t) <= tMax && parseT(g.t) > tNow)
    .map((g) => ({ t: parseT(g.t), y: g.med, lo: g.lo, hi: g.hi, tip: targetTip(g), hollow: g.type === "avg" }));
  const refs = ["gold", "msci", "us10y"].filter((k) => state.refs[k] !== false).map((k) => refSeries(k, t[i0], tNow, S)).filter(Boolean);
  mainChart($("#c-main"), {
    t: t.slice(i0), y: y.slice(i0), fan, marks, refs, height: 300,
    fmt: (v, tick) => (tick ? tickMoney(v) : money(v)),
    label: `${CFG.name} price, ${state.range} history and one-year forecast with bands, published forecasts and rebased reference series`,
  });
  const g = B.refs.gold.proj, m = B.refs.msci.proj, u = B.refs.us10y.proj;
  const nm = CFG.name.toLowerCase();
  $("#n-main").innerHTML = `Shaded: the board's own forecast, remade every day from the last settled close and scored against what happens (<a href="#research/method">method</a>). `
    + `Grey dots: published forecasts, median and range across sources; filled for a price at the end of a period, hollow for an average over a period; tap one for the sources. `
    + `Light grey: gold, the MSCI World index and the US 10-year yield, scaled to ${nm}'s price today so they show percentage moves (for the yield, moves in its level); tap a name to hide it. `
    + `Their dotted outlooks come from <a href="${esc(g?.url || "https://nikwall.github.io/gold-board/")}">the gold board</a>, ${esc(m?.what || "")} for MSCI World, and ${u ? `<a href="${esc(u.url)}">${esc(u.what)}</a>` : "the Survey of Professional Forecasters"} for the yield. `
    + `${esc(B.price.source)}; weekly closes before the last three years.`;
}

function targetTip(g) {
  const list = (B.targets.list || []).filter((x) => x.type === g.type && x.date === g.t);
  const head = `${esc(g.horizon)}${g.type === "avg" && !/average/.test(g.horizon) ? " average" : ""} · ${g.n} ${g.n > 1 ? "sources" : "source"}<br><b>${money(g.med)}</b>${g.n > 1 ? ` median ${G(`(${money(g.lo)} to ${money(g.hi)})`)}` : ""}`;
  return `${head}<br>${list.map((x) => G(`${esc(x.bank)} ${money(x.value)}`)).join("<br>")}`;
}

/* the first year of a driver's published path, for the tile */
function tileProj(d) {
  if (!d.proj || !d.proj.t || d.proj.t.length < 2) return null;
  const t0 = parseT(d.proj.t[0]);
  const pts = d.proj.t.map((x, i) => [(parseT(x) - t0) / 864e5, d.proj.v[i], d.proj.lo?.[i], d.proj.hi?.[i]]).filter(([dd, v]) => dd <= 370 && v != null);
  return pts.length < 2 ? null : { days: pts.map((p) => p[0]), v: pts.map((p) => p[1]), lo: pts.map((p) => p[2] ?? null), hi: pts.map((p) => p[3] ?? null) };
}

function fmtDriver(d) {
  return (v, tick) => {
    if (v == null) return "n/a";
    if (d.unit === "$") return `$${nf(0).format(v)}`;
    if (d.unit === "$/lb") return `$${nf(2).format(v)}`;
    if (d.unit === "%") return `${num(v, tick ? (Number.isInteger(v) ? 0 : 1) : 2)}%`;
    if (d.unit === "% OI") return `${num(v, 0)}%`;
    if (d.unit === "% of articles") return `${num(v, tick ? 1 : 2)}%`;
    if (d.unit === "m") return `${nf(1).format(v)}m`;
    if (d.unit === "Moz") return `${nf(v < 10 ? 2 : 0).format(v)}`;
    if (d.unit === "x") return nf(v < 10 ? 2 : 0).format(v);
    if (d.id === "trend") return money(v);
    return num(v, Math.abs(v) < 10 ? 1 : 0);
  };
}

/* one-line outlook text from a driver's published path */
function outlook(d) {
  const P = d.proj;
  if (!P || !P.t || P.t.length < 2) return "";
  const f = fmtDriver(d);
  const tEnd = parseT(P.t[0]) + 365 * 864e5;
  let j = P.t.map(parseT).findIndex((x) => x >= tEnd - 20 * 864e5);
  if (j < 0) j = P.t.length - 1;
  const who = { gold: "Gold board", real10: "Markets", y2: "Markets", copper: "Futures", ratio: "Futures", subst: "Futures" }[d.id] || "Outlook";
  const band = P.lo && P.lo[j] != null ? ` (${f(P.lo[j])} to ${f(P.hi[j])})` : "";
  return `${who}: ${f(P.v[j])} by ${fmtMonth(parseT(P.t[j]))}${band}`;
}

function driverGroup(g, title) {
  const b = B.balance[g];
  const parts = [];
  if (b.tail) parts.push(`${b.tail} tailwind${b.tail > 1 ? "s" : ""}`);
  if (b.head) parts.push(`${b.head} headwind${b.head > 1 ? "s" : ""}`);
  if (b.neutral) parts.push(`${b.neutral} neutral`);
  if (b.context) parts.push(`${b.context} context`);
  const tiles = B.drivers.filter((d) => d.group === g).map((d) => `
    <a class="tile" href="#drivers/d-${d.id}">
      <span class="tn">${esc(d.name)}</span>
      <span class="tv">${esc(mfix(d.value))}</span>
      <span class="tc">${esc(mfix(d.change))}</span>
      <span class="ts" data-id="${d.id}"></span>
      <span class="to">${esc(mfix(outlook(d)))}</span>
      ${sigHTML(d.signal)}
    </a>`).join("");
  return `<div class="dg"><div class="dg-head"><span>${title}</span><span class="small">${parts.join(" · ")}</span></div><div class="dgrid">${tiles}</div></div>`;
}

function eventsShort() {
  const ev = (B.events || []).filter((e) => e.importance === "high");
  if (!ev.length) return "";
  return `<div class="dg"><div class="dg-head"><span>Decisions and events to watch</span><a class="small" href="#drivers/events">All</a></div>
    <ul class="ev">${ev.slice(0, 6).map((e) => `<li><b>${esc(e.name)}</b> ${G(`· ${esc(e.group)}`)}<span class="small">${esc(sent(e.watch || e.projection || e.state))}</span></li>`).join("")}</ul></div>`;
}

const HZ = [["1w", "1 week"], ["1m", "1 month"], ["1y", "1 year"]];
function forecastBlock() {
  const F = B.forecast; if (!F) return "";
  const T = F.today, L = F.live, BT = F.backtest;
  const tg = B.targets?.groups || [];
  const pubFor = (Tdate) => {
    const t = parseT(Tdate);
    const g = tg.filter((x) => Math.abs(parseT(x.t) - t) < 75 * 864e5).sort((a, b) => Math.abs(parseT(a.t) - t) - Math.abs(parseT(b.t) - t))[0];
    return g ? `${money(g.med)} <span class="small">(${g.n}, ${esc(g.horizon)})</span>` : '<span class="small">none near this date</span>';
  };
  const rows = HZ.map(([h, l]) => {
    const x = T.by_h[h], q = x.q;
    return `<tr><td>${l}<br><span class="small">${day(x.T)}</span></td>
      <td><b>${money(q.board[2])}</b><br><span class="small nw">${money(q.board[0])} to ${money(q.board[4])}</span></td>
      <td>${money(q.market[2])}<br><span class="small nw">${money(q.market[0])} to ${money(q.market[4])}</span></td>
      <td>${money(q.rw[2])}<br><span class="small nw">${money(q.rw[0])} to ${money(q.rw[4])}</span></td>
      <td>${h === "1y" ? pubFor(x.T) : '<span class="small">n/a</span>'}</td></tr>`;
  }).join("");
  const nats = (o) => (o ? `${sign(o.d)}${nf(2).format(Math.abs(o.d))} <span class="small nw">(${num(o.lo, 2)} to ${num(o.hi, 2)})</span>` : "n/a");
  const bt = HZ.map(([h, l]) => { const x = BT.by_h[h]; return x ? `<tr><td>${l}</td><td>${nats(x.board_vs_rw)}</td><td>${nats(x.market_vs_rw)}</td><td>${nf(0).format(100 * x.board.cov90)}%</td></tr>` : ""; }).join("");
  const live = HZ.map(([h, l]) => { const x = L.by_h[h]; return `${l}: ${x.n} scored, ${x.open} open${x.next ? `, next ${day(x.next)}` : ""}${x.board_vs_rw ? `, board vs random walk ${nats(x.board_vs_rw)} nats` : ""}`; }).join("; ");
  return `<div class="block" id="forecasts">
    <div class="chart-head"><h2>Forecasts</h2><a class="small" href="#research/method">How the board forecasts</a></div>
    <p class="small">Median and the range with nine chances in ten, from the close of ${day(T.o)} (${money(T.S)}).</p>
    <div class="scroll"><table class="src num"><thead><tr><th>Horizon</th><th>Board</th><th>Futures and options</th><th>Random walk</th><th>Published</th></tr></thead><tbody>${rows}</tbody></table></div>
    <p class="note">Inputs today: ${T.inputs.iv != null ? `implied volatility ${nf(1).format(T.inputs.iv)}%, ` : ""}recent realised volatility ${nf(1).format(T.inputs.ewma)}%, long-run ${nf(1).format(T.inputs.lr_vol)}% a year; Treasury bill ${nf(2).format(T.inputs.bill)}%; 12-month trend ${T.inputs.trend > 0 ? "positive" : "negative"}.</p>
    <h3 style="font-size:16px;margin:18px 0 4px">How it scores</h3>
    <p class="small">Backtest ${day(BT.from)} to ${day(BT.to)}, every trading day: average log score gain over a random walk in nats per forecast (90% interval, Newey-West), and how often the outcome fell inside the board's nine-in-ten range.</p>
    <div class="scroll"><table class="src num"><thead><tr><th>Horizon</th><th>Board vs random walk</th><th>Futures vs random walk</th><th>Inside 90% range</th></tr></thead><tbody>${bt}</tbody></table></div>
    <p class="note">Live since ${L.started ? day(L.started) : "the first scheduled run"}: ${live}. The parameters were fixed on ${day(F.model.fixed)} before the backtest was run; the live log is append-only.</p>
    ${challengerBlock(F)}
  </div>`;
}

const CH = {
  heavy: ["Heavy tails", "the board with fat tails at every horizon (Student t, 5 degrees of freedom); identical at one week"],
  har: ["HAR volatility", "the board's centre, with the width forecast by a regression on the past day's, week's and month's volatility"],
  ratio: ["Ratio pull", "the board plus a slow pull of the gold/silver ratio toward its median since 2000"],
};
function challengerBlock(F) {
  const T = F.today.by_h["1y"].q, L = F.live.by_h;
  const ms = Object.keys(CH).filter((m) => T[m]);
  if (!ms.length) return "";
  const score = (m) => {
    const hs = HZ.filter(([h]) => L[h] && L[h][`${m}_vs_board`]).map(([h, l]) => { const x = L[h][`${m}_vs_board`]; return `${l} ${sign(x.d)}${nf(2).format(Math.abs(x.d))} <span class="small nw">(${num(x.lo, 2)} to ${num(x.hi, 2)})</span>`; });
    return hs.length ? hs.join(", ") : '<span class="small">no scores yet</span>';
  };
  return `<h3 style="font-size:16px;margin:18px 0 4px">Challengers</h3>
    <p class="small">Other models suggested by the research, fixed on ${day(F.model.challengers.from)} and logged beside the board from that day only, with no backtest to tune them on. Each is scored against the board in nats per forecast; positive means the challenger did better.</p>
    <div class="scroll"><table class="src num"><thead><tr><th>Challenger</th><th>1 year</th><th>Live score vs board</th></tr></thead><tbody>
    ${ms.map((m) => `<tr><td>${CH[m][0]}<br><span class="small">${CH[m][1]}</span></td><td>${money(T[m][2])}<br><span class="small nw">${money(T[m][0])} to ${money(T[m][4])}</span></td><td>${score(m)}</td></tr>`).join("")}
    </tbody></table></div>`;
}

async function live() {
  const el = $("#live");
  try {
    const j = await fetch(`https://api.gold-api.com/price/${CFG.live}`, { cache: "no-store" }).then((r) => r.json());
    if (!j || !j.price) return;
    const t = new Date(j.updatedAt);
    el.hidden = false;
    el.innerHTML = `<span class="dot"></span>Spot ${money(j.price)} at ${t.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })} · gold-api.com`;
  } catch (e) { /* live spot is optional */ }
}

/* ------------------------------------------------------------------ drivers */
function renderDrivers() {
  const v = $("#v-drivers");
  const evs = B.events || [];
  v.innerHTML = GROUPS.map(([g, title]) => {
    const ds = B.drivers.filter((d) => d.group === g);
    const es = evs.filter((e) => e.group === g);
    return `<div class="block" id="g-${g}">
      <h2 class="sec">${title}</h2>
      <p class="small">${GROUP_INTRO[g]}</p>
      ${ds.map(driverCard).join("")}
      ${es.length ? `<div id="${g === "policy" ? "events" : `ev-${g}`}"><div class="kicker" style="margin-top:22px">${title}: decisions and events</div>${es.map(eventCard).join("")}</div>` : ""}
    </div>`;
  }).join("") + `<div class="block"><p class="note">Event cards come from the board's research runs (checked ${B.events_checked ? day(B.events_checked) : "by hand"}); their state is updated by hand, the series above on every run. Every dotted line is someone else's published path; only the bands' method is the board's, and each is stated.</p></div>`;
  B.drivers.forEach((d) => {
    const host = $(`#dc-${d.id}`);
    if (!host || !d.hist) return;
    const P = d.proj;
    const proj = P && P.t ? { t: P.t.map(parseT), y: P.v, lo: P.lo || null, hi: P.hi || null, label: d.id === "gold" ? "gold board forecast" : "published path" } : null;
    const marks = (P?.marks || []).map((m) => ({ t: parseT(m.t), y: m.v, lo: m.lo, hi: m.hi, tip: `${esc(m.label)}<br><b>${nf(2).format(m.v)}%</b> median ${G(`(range ${nf(2).format(m.lo)} to ${nf(2).format(m.hi)})`)}` }));
    const o = { t: d.hist.t.map(parseT), y: d.hist.v, proj, marks, fmt: fmtDriver(d), height: 190, label: `${d.name}, history${proj ? " and published path" : ""}`, zero: d.unit === "% OI" };
    if (d.extra) {
      const tt = d.hist.t;
      const mapTo = (h) => { const m = new Map(h.t.map((x, i) => [x, h.v[i]])); return tt.map((x) => m.get(x) ?? null); };
      o.y2 = { y: mapTo(d.extra.threat), label: "threats" }; o.y3 = { y: mapTo(d.extra.act), label: "acts" }; o.y1label = "total";
    }
    lineChart(host, o);
  });
}

function driverCard(d) {
  const P = d.proj;
  const leg = [["line", "History"]];
  if (P) leg.push(["dots", d.id === "gold" ? "Gold board forecast" : "Published path"]);
  if (P?.marks) leg.push(["mark", "FOMC projections"]);
  if (d.extra) leg.push(["grey", "Threats"], ["grey2", "Acts"]);
  const refs = (d.refs || []).map(refLink).filter(Boolean).join("");
  const ol = outlook(d);
  return `<div class="card" id="d-${d.id}">
    <div class="top"><div><h3>${esc(d.name)}</h3><div class="num">${esc(mfix(d.value))}<small>${esc(mfix(d.change))}</small></div></div>${sigHTML(d.signal)}</div>
    ${d.hist ? `<div class="chart" id="dc-${d.id}"></div>${legend(leg)}` : ""}
    <p class="read">${esc(sent(d.reading))}</p>
    ${ol ? `<p class="small">${esc(mfix(ol))}. ${P.what ? esc(sent(P.what)) : ""} ${P.band ? esc(sent(P.band)) : ""} ${P.src ? `Source: ${esc(P.src)}.` : ""}</p>` : ""}
    <p class="rule">Rule: ${esc(sent(d.rule))}</p>
    <p class="rule">Data: ${esc(d.source)}, latest ${esc(d.date)}.</p>
    ${refs ? `<div class="refs">Research: ${refs}</div>` : ""}
  </div>`;
}

function eventCard(e) {
  const src = (e.sources || []).slice(0, 4).map((u, i) => `<a href="${esc(u)}" rel="noopener">${i + 1}</a>`).join(" ");
  const ind = e.indicator && e.indicator.name ? `${e.indicator.url ? `<a href="${esc(e.indicator.url)}" rel="noopener">${esc(e.indicator.name)}</a>` : esc(e.indicator.name)}${e.indicator.publisher ? `, ${esc(e.indicator.publisher)}` : ""}${e.indicator.frequency ? ` (${esc(e.indicator.frequency)})` : ""}` : "";
  return `<div class="card" id="e-${esc(e.id)}">
    <div class="top"><div><h3>${esc(e.name)}</h3></div><span class="imp">${esc(e.importance)} importance</span></div>
    <p class="read">${esc(sent(e.mechanism))}</p>
    <dl>
      <dt>Now</dt><dd>${esc(sent(e.state))}${e.state_date ? ` ${G(`(${day(e.state_date)})`)}` : ""}</dd>
      ${e.trajectory ? `<dt>Trajectory</dt><dd>${esc(sent(e.trajectory))}</dd>` : ""}
      ${e.projection ? `<dt>Outlook</dt><dd>${esc(sent(e.projection))}${e.projection_source ? ` ${G(esc(e.projection_source))}` : ""}</dd>` : ""}
      ${e.evidence ? `<dt>Evidence</dt><dd>${esc(sent(e.evidence))}</dd>` : ""}
      ${ind ? `<dt>Track it</dt><dd>${ind}</dd>` : ""}
      ${src ? `<dt>Sources</dt><dd>${src}</dd>` : ""}
    </dl>
  </div>`;
}

/* ------------------------------------------------------------------ research */
function renderResearch() {
  const v = $("#v-research");
  const lessons = (R.lessons || []).filter((l) => !l.metals || l.metals.includes(METAL));
  const GL = B.gold_link;
  const F = B.forecast;
  const groups = [["all", "All"], ...[["method", "Forecasting"], ["commodities", "Commodities"], [METAL, CFG.name], ["gold-link", "Link to gold"], ["policy", "Policy"], ["geopolitics", "Geopolitics"]]
    .filter(([g]) => (R.papers || []).some((p) => p.group === g))];
  const notes = (R.notes || {})[METAL] || {};
  v.innerHTML = `
  <div class="block">
    <div class="kicker">What the research says</div>
    <h2 class="sec">How to think about the ${CFG.name.toLowerCase()} price</h2>
    ${lessons.length ? `<ol class="lessons">${lessons.map((l) => `<li><h3>${esc(l.h)}</h3><p>${esc(l.p)} ${(l.refs || []).map(refLink).filter(Boolean).join(", ")}</p></li>`).join("")}</ol>` : '<p class="small">The research summary is being compiled.</p>'}
  </div>
  <div class="block" id="method">
    <h2 class="sec">How the board forecasts</h2>
    <p>Every trading day the board turns the last settled close into a full probability distribution for the price in one week, one month and one year, and logs it before the outcome is known. When the date arrives it scores the forecast by the log score: the log of the probability density it gave to what happened. Higher is better; a forecast that is confident and wrong is punished hardest.</p>
    <p>The board's model is deliberately simple. The centre is the Treasury bill rate (what futures charge for carrying metal) plus a small lean, ${nf(2).format(F?.model.tilt ?? 0.2)} of a standard deviation a year, in the direction of the past twelve months' trend. The width starts from recent volatility${METAL === "silver" ? ", blended half and half with the implied volatility of silver options (Cboe VXSLV)" : " (no option-implied index is published for palladium)"}, and drifts back toward the metal's long-run volatility with a half-life of about three months; the long-run level is computed from all data up to each day, so the backtest never peeks. Tails are fatter than normal for short horizons (Student t with ${"ν"} = 4 + days/5).</p>
    <p>Two benchmarks run beside it and are scored the same way: futures and options (drift = carry, width = implied or recent volatility) and a random walk (no drift, last year's volatility). Beating the random walk at all is hard; the literature finds little predictability in metal prices beyond volatility, and the backtest table on the Now tab shows how much there is here.</p>
    ${notes.method ? `<p>${esc(notes.method)}</p>` : ""}
    <p class="note">Parameters fixed ${F ? day(F.model.fixed) : ""} before any backtest was run, following the gold board's method of 8 December 2026. A new model is added beside these, never swapped in: the log keeps every forecast as it was made.</p>
  </div>
  <div class="block" id="gold">
    <h2 class="sec">${CFG.name} and gold</h2>
    <p>Over the past two years ${CFG.name.toLowerCase()} has moved <b>${nf(2).format(GL.last.b)}</b> times gold's weekly percentage move (90% interval ${nf(2).format(GL.last.lo)} to ${nf(2).format(GL.last.hi)}), with a correlation of ${nf(2).format(GL.last.corr)}.</p>
    <div class="chart" id="c-beta"></div>
    ${legend([["line", "Beta to gold, rolling two years"], ["band90", "90% interval"]])}
    <div class="scroll"><table class="src num"><thead><tr><th>Period</th><th>Beta to gold</th><th>90% interval</th><th>Correlation</th></tr></thead><tbody>
      ${GL.eras.map((e) => `<tr><td>${e.label}</td><td>${nf(2).format(e.b)}</td><td>${nf(2).format(e.lo)} to ${nf(2).format(e.hi)}</td><td>${nf(2).format(e.corr)}</td></tr>`).join("")}
    </tbody></table></div>
    <h3 style="font-size:16px;margin:16px 0 4px">${esc(GL.ratio.name)}</h3>
    <p class="small">Ounces of ${CFG.name.toLowerCase()} per ounce of gold: ${nf(METAL === "silver" ? 0 : 2).format(GL.ratio.last)} today, percentile ${nf(0).format(100 * GL.ratio.pct)} since ${GL.ratio.since} (median ${GL.ratio.median}).</p>
    <div class="chart" id="c-ratio"></div>
    ${notes.gold ? `<p>${esc(notes.gold)}</p>` : ""}
    <p class="note">Weekly log returns, ordinary least squares with Newey-West standard errors (four lags). Beta = percentage move of ${CFG.name.toLowerCase()} per 1% move in gold in the same week.</p>
  </div>
  ${notes.policy ? `<div class="block"><h2 class="sec">Policy</h2><p>${esc(notes.policy)}</p></div>` : ""}
  ${notes.geopolitics ? `<div class="block"><h2 class="sec">Geopolitics</h2><p>${esc(notes.geopolitics)}</p></div>` : ""}
  <div class="block" id="papers">
    <h2 class="sec">The papers</h2>
    <p class="small">Executive summaries of the studies behind the board, each with what it means here.</p>
    <div class="filters seg" id="pf">${groups.map(([g, l]) => `<button data-g="${g}">${l}</button>`).join("")}</div>
    <div id="plist"></div>
  </div>
  <div class="block" id="data">
    <h2 class="sec">Data</h2>
    <div class="scroll"><table class="src"><thead><tr><th>Source</th><th>Latest</th><th>Status</th></tr></thead><tbody>
      ${Object.entries(B.status || {}).filter(([k]) => !k.startsWith("forecast_") || k === `forecast_${METAL}`).map(([k, s]) => `<tr><td>${esc(k.replace(/^snap_/, "").replace(/_/g, " "))}</td><td class="nw">${esc(s.last || "")}</td><td>${s.ok ? "ok" : s.ok === false ? `failed: ${esc(s.note || "")}` : "cached"}</td></tr>`).join("")}
    </tbody></table></div>
    <p class="note">All data are free and public. Prices and implied volatility via Yahoo Finance (CME and Cboe data); yields from the US Treasury; the dollar from the Federal Reserve; geopolitical and trade policy uncertainty from Caldara, Iacoviello and co-authors; positions from the CFTC; vault stocks from CME Group; car sales from the BEA; the 10-year outlook from the Philadelphia Fed's Survey of Professional Forecasters; Fed projections from the FOMC. Raw series are not republished; only derived figures are. Not investment advice.</p>
  </div>`;
  lineChart($("#c-beta"), { t: GL.beta.t.map(parseT), y: GL.beta.b, band: { lo: GL.beta.lo, hi: GL.beta.hi }, fmt: (x) => nf(1).format(x), height: 180, label: `Rolling two-year beta of ${CFG.name.toLowerCase()} to gold` });
  lineChart($("#c-ratio"), { t: GL.ratio.series.t.map(parseT), y: GL.ratio.series.v, fmt: (x) => nf(METAL === "silver" ? 0 : 1).format(x), height: 180, label: GL.ratio.name });
  drawPapers = () => {
    $$("#pf button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.g === state.group));
    const ps = (R.papers || []).filter((p) => (state.group === "all" ? (!p.metals || p.metals.includes(METAL)) : p.group === state.group)).sort((a, b) => a.year - b.year);
    $("#plist").innerHTML = ps.map((p) => `
      <div class="paper" id="p-${esc(p.id)}">
        <div class="meta">${esc(p.year)} · ${esc(p.venue)}</div>
        <h3><a href="${esc(p.url)}" rel="noopener">${esc(p.title)}</a></h3>
        <div class="au">${esc(p.authors)}</div>
        <p class="q"><b>Question.</b> ${esc(p.question)}</p>
        <p>${esc(p.finding)}</p>
        <p class="u"><b>On this board.</b> ${esc(p.use)}</p>
      </div>`).join("") || '<p class="small">No papers in this group yet.</p>';
  };
  $("#pf").addEventListener("click", (e) => { const g = e.target.closest("button")?.dataset.g; if (g) { state.group = g; drawPapers(); } });
  drawPapers();
}

init();
