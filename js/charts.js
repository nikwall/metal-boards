// Small SVG chart kit for the metal boards: one metal colour, light grey references, hairline grid, crosshair + tooltip.
const NS = "http://www.w3.org/2000/svg";
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const C = { ink: "#5f5f5f", ink2: "#767676", ref: "#ababab", line: "#ececec", line2: "#d9d9d9", white: "#ffffff" };
const metal = () => css("--c") || "#2f6aa3";
const wash = (a) => `rgba(${css("--c-rgb") || "47,106,163"},${a})`;
let clipN = 0;

function s(tag, attrs = {}, parent) {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(e);
  return e;
}

export const parseT = (d) => {
  const [y, m, dd] = d.split("-").map(Number);
  return Date.UTC(y, (m || 1) - 1, dd || 1);
};
export const fmtDay = (t) => { const d = new Date(t); return `${d.getUTCDate()} ${MON[d.getUTCMonth()]} ${d.getUTCFullYear()}`; };
export const fmtMonth = (t) => { const d = new Date(t); return `${MON[d.getUTCMonth()]} ${d.getUTCFullYear()}`; };

function niceTicks(min, max, n = 4) {
  if (min === max) { min -= 1; max += 1; }
  const step0 = (max - min) / n;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const e = step0 / mag;
  const step = (e >= 7.5 ? 10 : e >= 3.5 ? 5 : e >= 1.5 ? 2 : 1) * mag;
  const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = lo; v <= hi + step / 2; v += step) ticks.push(+v.toFixed(10));
  return { lo, hi, ticks };
}

function timeTicks(t0, t1, width) {
  const maxN = Math.max(2, Math.floor(width / 64));
  const days = (t1 - t0) / 864e5;
  const out = [];
  const y0 = new Date(t0).getUTCFullYear(), y1 = new Date(t1).getUTCFullYear();
  if (days > 730) {
    const step = [1, 2, 5, 10, 20, 25, 50].find((k) => (y1 - y0) / k <= maxN) || 50;
    for (let y = Math.ceil(y0 / step) * step; y <= y1; y += step) {
      const t = Date.UTC(y, 0, 1);
      if (t >= t0 && t <= t1) out.push([t, String(y)]);
    }
  } else if (days > 62) {
    const step = [1, 2, 3, 6].find((k) => days / 30.4 / k <= maxN) || 6;
    let d = new Date(t0); d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1));
    while (d.getTime() <= t1) {
      if (d.getUTCMonth() % step === 0) out.push([d.getTime(), d.getUTCMonth() === 0 ? String(d.getUTCFullYear()) : MON[d.getUTCMonth()]]);
      d = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1));
    }
  } else {
    const step = days / 7 <= maxN ? 7 : 14;
    for (let t = t0 + 864e5; t <= t1; t += 864e5) {
      const d = new Date(t);
      if (d.getUTCDay() === 1 && Math.round((t - t0) / 864e5) % step < 7) out.push([t, `${d.getUTCDate()} ${MON[d.getUTCMonth()]}`]);
    }
  }
  return out;
}

// Render `draw(width)` now and whenever the host's width changes (incl. becoming visible).
function mount(host, draw) {
  let w = 0;
  const run = () => {
    const nw = Math.round(host.clientWidth);
    if (nw > 0 && nw !== w) { w = nw; host.querySelector("svg")?.remove(); draw(nw); }
  };
  if (host._ro) host._ro.disconnect();
  host._ro = new ResizeObserver(run);
  host._ro.observe(host);
  host.querySelector("svg")?.remove();
  w = 0; run();
}

function tipFor(host) {
  let tip = host.querySelector(".tip");
  if (!tip) { tip = document.createElement("div"); tip.className = "tip"; host.appendChild(tip); }
  return tip;
}

function placeTip(host, tip, x, y) {
  const hw = tip.offsetWidth / 2, W = host.clientWidth;
  const cx = Math.min(Math.max(x, hw), W - hw);
  tip.style.left = `${cx}px`;
  tip.style.top = `${Math.max(y - 10, tip.offsetHeight)}px`;
}

function bisect(ts, t) {
  let lo = 0, hi = ts.length - 1;
  if (t <= ts[0]) return 0;
  if (t >= ts[hi]) return hi;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (ts[m] < t) lo = m; else hi = m; }
  return t - ts[lo] < ts[hi] - t ? lo : hi;
}

/* value of a step series at time t (last observation on or before t), or null */
function at(ts, ys, t) {
  if (!ts.length || t < ts[0]) return null;
  let lo = 0, hi = ts.length - 1;
  if (t >= ts[hi]) return ys[hi];
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (ts[m] <= t) lo = m; else hi = m; }
  return ys[lo];
}

/* linear interpolation inside a projection path */
function interp(ts, ys, t) {
  if (!ts.length) return null;
  if (t <= ts[0]) return ys[0];
  if (t >= ts[ts.length - 1]) return ys[ys.length - 1];
  let i = 1; while (ts[i] < t) i++;
  const a = (t - ts[i - 1]) / (ts[i] - ts[i - 1]);
  return ys[i - 1] == null || ys[i] == null ? null : ys[i - 1] + a * (ys[i] - ys[i - 1]);
}

const pathOf = (X, Y, ts, ys) => {
  let d = "", pen = false;
  ts.forEach((t, i) => {
    if (ys[i] == null || !isFinite(ys[i])) { pen = false; return; }
    d += `${pen ? "L" : "M"}${X(t).toFixed(1)},${Y(ys[i]).toFixed(1)}`; pen = true;
  });
  return d;
};
const bandOf = (X, Y, ts, lo, hi) => {
  let p = "";
  ts.forEach((t, i) => { if (hi[i] != null) p += `${p ? "L" : "M"}${X(t).toFixed(1)},${Y(hi[i]).toFixed(1)}`; });
  for (let i = ts.length - 1; i >= 0; i--) if (lo[i] != null) p += `L${X(ts[i]).toFixed(1)},${Y(lo[i]).toFixed(1)}`;
  return p ? p + "Z" : "";
};

/**
 * The board's main chart: the metal's price, its forecast fan, published forecasts, and light reference
 * series rebased to the metal's price at the forecast origin.
 * o = { t, y, fan:{t, q:[q05,q25,q50,q75,q95]}, marks:[{t,y,lo,hi,tip}], fmt, height, label,
 *       refs:[{label, t, y, pt, py, tipVal(i|t)}]   y/py already rebased; tipVal gives the reference's own value text }
 */
export function mainChart(host, o) {
  host.setAttribute("role", "img");
  if (o.label) host.setAttribute("aria-label", o.label);
  const H = o.height || 300, M = { t: 14, r: 50, b: 24, l: 2 };
  const fmt = o.fmt;
  mount(host, (W) => {
    const COL = metal();
    const ts = o.t, ys = o.y, F = o.fan, MK = o.marks || [], RF = o.refs || [];
    const t0 = ts[0], tNow = ts[ts.length - 1];
    const t1 = Math.max(tNow, F ? F.t[F.t.length - 1] : tNow, ...MK.map((m) => m.t)) + 6 * 864e5;
    const vals = [...ys, ...(F ? [...F.q[0], ...F.q[4]] : []), ...MK.flatMap((m) => [m.y, m.lo, m.hi])].filter((v) => v != null && isFinite(v));
    const yt = niceTicks(Math.min(...vals), Math.max(...vals), H < 200 ? 3 : 5);
    const X = (t) => M.l + ((t - t0) / (t1 - t0 || 1)) * (W - M.l - M.r);
    const Y = (v) => M.t + (1 - (v - yt.lo) / (yt.hi - yt.lo)) * (H - M.t - M.b);
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, height: H });
    host.prepend(svg);
    const cid = `clip${++clipN}`;
    s("rect", { x: M.l, y: M.t - 2, width: W - M.l - M.r, height: H - M.t - M.b + 4 }, s("clipPath", { id: cid }, s("defs", {}, svg)));
    // grid + y labels (right); a tick label gives way to the fan's end labels, which share the margin
    const fanY = F ? [4, 2, 0].map((k) => Y(F.q[k][F.t.length - 1])) : [];
    yt.ticks.forEach((v) => {
      s("line", { x1: M.l, x2: W - M.r, y1: Y(v), y2: Y(v), stroke: C.line, "stroke-width": 1 }, svg);
      if (fanY.some((fy) => Math.abs(fy - Y(v)) < 13)) return;
      const tx = s("text", { x: W - M.r + 8, y: Y(v) + 4, class: "tick-lbl" }, svg); tx.textContent = fmt(v, true);
    });
    timeTicks(t0, t1, W - M.r).forEach(([t, l]) => { const tx = s("text", { x: X(t), y: H - 6, "text-anchor": "middle" }, svg); tx.textContent = l; });
    // today
    s("line", { x1: X(tNow), x2: X(tNow), y1: M.t, y2: H - M.b, stroke: C.line2, "stroke-width": 1 }, svg);
    const tl = s("text", { x: X(tNow) + 4, y: M.t + 8 }, svg); tl.textContent = "today";
    // fan
    if (F) {
      s("path", { d: bandOf(X, Y, F.t, F.q[0], F.q[4]), fill: wash(0.09) }, svg);
      s("path", { d: bandOf(X, Y, F.t, F.q[1], F.q[3]), fill: wash(0.14) }, svg);
    }
    // references: light, clipped to the plot
    const g = s("g", { "clip-path": `url(#${cid})` }, svg);
    RF.forEach((rf) => {
      s("path", { d: pathOf(X, Y, rf.t, rf.y), fill: "none", stroke: C.ref, "stroke-width": 1.25, "stroke-linejoin": "round" }, g);
      if (rf.pt) s("path", { d: pathOf(X, Y, rf.pt, rf.py), fill: "none", stroke: C.ref, "stroke-width": 1.5, "stroke-dasharray": "0.1 3.5", "stroke-linecap": "round" }, g);
    });
    // reference labels at the end of their outlook, kept inside the plot and apart from each other
    const lab = RF.map((rf) => {
      const tt = rf.pt && rf.pt.length ? rf.pt : rf.t, yy = rf.pt && rf.pt.length ? rf.py : rf.y;
      const v = yy[yy.length - 1];
      return { rf, x: Math.min(X(tt[tt.length - 1]), W - M.r) - 3, y: Math.min(Math.max(Y(v), M.t + 8), H - M.b - 4) };
    }).sort((a, b) => a.y - b.y);
    for (let i = 1; i < lab.length; i++) if (lab[i].y - lab[i - 1].y < 12) lab[i].y = lab[i - 1].y + 12;
    lab.forEach((L) => { const tx = s("text", { x: L.x, y: L.y - 4, "text-anchor": "end", class: "rl" }, svg); tx.textContent = L.rf.label; });
    // metal
    s("path", { d: pathOf(X, Y, ts, ys), fill: "none", stroke: COL, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
    if (F) s("path", { d: pathOf(X, Y, F.t, F.q[2]), fill: "none", stroke: COL, "stroke-width": 2, "stroke-dasharray": "0.1 4.5", "stroke-linecap": "round" }, svg);
    // published forecasts: grey dot with range whisker
    MK.forEach((m) => {
      const x = X(m.t);
      if (m.lo != null && m.hi != null && m.hi > m.lo) s("line", { x1: x, x2: x, y1: Y(m.lo), y2: Y(m.hi), stroke: C.ink2, "stroke-width": 1.5, "stroke-linecap": "round" }, svg);
      if (m.hollow) s("circle", { cx: x, cy: Y(m.y), r: 3.6, fill: C.white, stroke: C.ink2, "stroke-width": 1.6 }, svg);
      else s("circle", { cx: x, cy: Y(m.y), r: 4, fill: C.ink2, stroke: C.white, "stroke-width": 1.5 }, svg);
    });
    s("circle", { cx: X(tNow), cy: Y(ys[ys.length - 1]), r: 4, fill: COL, stroke: C.white, "stroke-width": 2 }, svg);
    // direct labels at the fan's end: median and 90% range
    if (F) {
      const e = F.t.length - 1;
      const ly = [4, 2, 0].map((k) => [k, Y(F.q[k][e])]);
      for (let i = 1; i < ly.length; i++) if (ly[i][1] - ly[i - 1][1] < 12) ly[i][1] = ly[i - 1][1] + 12;
      ly.forEach(([k, yy]) => {
        const tx = s("text", { x: W - M.r + 8, y: yy + 4 }, svg);
        tx.textContent = fmt(F.q[k][e]);
        tx.setAttribute("style", `fill:${k === 2 ? C.ink : C.ink2}`);
      });
    }
    // crosshair
    const hg = s("g", { opacity: 0 }, svg);
    const vl = s("line", { y1: M.t, y2: H - M.b, stroke: C.line2, "stroke-width": 1 }, hg);
    const dot = s("circle", { r: 4.5, fill: COL, stroke: C.white, "stroke-width": 2 }, hg);
    const tip = tipFor(host);
    const hit = s("rect", { x: 0, y: 0, width: W - M.r + 8, height: H, fill: "transparent" }, svg);
    const G = (x) => `<span class="g">${x}</span>`;
    const move = (ev) => {
      const box = svg.getBoundingClientRect();
      const px = (ev.clientX - box.left) * (W / box.width);
      const t = t0 + ((px - M.l) / (W - M.l - M.r)) * (t1 - t0);
      const mk = MK.map((m) => [m, Math.abs(X(m.t) - px)]).filter(([, dx]) => dx < 14).sort((a, b) => a[1] - b[1])[0];
      let x, y, html;
      if (mk) {
        const m = mk[0]; x = X(m.t); y = Y(m.y); dot.setAttribute("fill", C.ink2);
        html = m.tip;
      } else if (F && t > tNow + (t1 - t0) * 0.004) {
        const j = bisect(F.t, t), tj = F.t[j];
        x = X(tj); y = Y(F.q[2][j]); dot.setAttribute("fill", COL);
        html = `${fmtDay(tj)} ${G("forecast")}<br>median <b>${fmt(F.q[2][j])}</b><br>${G(`half the chances: ${fmt(F.q[1][j])} to ${fmt(F.q[3][j])}`)}<br>${G(`nine in ten: ${fmt(F.q[0][j])} to ${fmt(F.q[4][j])}`)}`;
        RF.forEach((rf) => { const v = rf.tipVal(tj, true); if (v) html += `<br>${G(rf.label)} ${v}`; });
      } else {
        const i = bisect(ts, Math.min(t, tNow)), ti = ts[i];
        x = X(ti); y = Y(ys[i]); dot.setAttribute("fill", COL);
        html = `${fmtDay(ti)}<br><b>${fmt(ys[i])}</b>`;
        RF.forEach((rf) => { const v = rf.tipVal(ti, false); if (v) html += `<br>${G(rf.label)} ${v}`; });
      }
      vl.setAttribute("x1", x); vl.setAttribute("x2", x); dot.setAttribute("cx", x); dot.setAttribute("cy", y);
      hg.setAttribute("opacity", 1);
      tip.innerHTML = html; tip.classList.add("on");
      placeTip(host, tip, x * (box.width / W), y * (box.height / H));
    };
    const off = () => { hg.setAttribute("opacity", 0); tip.classList.remove("on"); };
    hit.addEventListener("pointermove", move);
    hit.addEventListener("pointerdown", move);
    hit.addEventListener("pointerleave", off);
  });
}

export { at as valueAt, interp };

/**
 * Line chart over time for a driver.
 * o = { t:[ms], y:[], fmt, height, label, zero, y2:{y:[], label}, y3:{y:[], label},
 *       proj:{t, y, lo, hi, label}, marks:[{t, y, lo, hi, tip}], band:{lo:[],hi:[]} }
 */
export function lineChart(host, o) {
  host.setAttribute("role", "img");
  if (o.label) host.setAttribute("aria-label", o.label);
  const H = o.height || 200, M = { t: 12, r: 46, b: 24, l: 2 };
  const fmt = o.fmt || ((v) => v.toLocaleString("en-US"));
  const dateFmt = o.dateFmt || fmtDay;
  mount(host, (W) => {
    const COL = metal();
    const idx = o.t.map((_, i) => i).filter((i) => o.y[i] != null);
    if (!idx.length) return;
    const ts = idx.map((i) => o.t[i]), ys = idx.map((i) => o.y[i]);
    const lo = o.band ? idx.map((i) => o.band.lo[i]) : null, hi = o.band ? idx.map((i) => o.band.hi[i]) : null;
    const y2 = o.y2 ? idx.map((i) => o.y2.y[i]) : null;
    const y3 = o.y3 ? idx.map((i) => o.y3.y[i]) : null;
    const P = o.proj, MK = o.marks || [];
    const num = (a) => (a || []).filter((v) => v != null && isFinite(v));
    const pVals = P ? [...num(P.y), ...num(P.lo), ...num(P.hi)] : [];
    const mVals = MK.flatMap((m) => num([m.y, m.lo, m.hi]));
    let mn = Math.min(...ys, ...num(lo), ...num(y2), ...num(y3), ...pVals, ...mVals), mx = Math.max(...ys, ...num(hi), ...num(y2), ...num(y3), ...pVals, ...mVals);
    if (o.zero) { mn = Math.min(mn, 0); mx = Math.max(mx, 0); }
    const yt = niceTicks(mn, mx, H < 160 ? 3 : 4);
    const t0 = ts[0], tLast = ts[ts.length - 1];
    const t1 = Math.max(tLast, ...(P ? P.t : []), ...MK.map((m) => m.t + 12 * 864e5));
    const X = (t) => M.l + ((t - t0) / (t1 - t0 || 1)) * (W - M.l - M.r);
    const Y = (v) => M.t + (1 - (v - yt.lo) / (yt.hi - yt.lo)) * (H - M.t - M.b);
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, height: H });
    host.prepend(svg);
    yt.ticks.forEach((v) => {
      s("line", { x1: M.l, x2: W - M.r, y1: Y(v), y2: Y(v), stroke: v === 0 && o.zero ? C.line2 : C.line, "stroke-width": 1 }, svg);
      const tx = s("text", { x: W - M.r + 8, y: Y(v) + 4, class: "tick-lbl" }, svg); tx.textContent = fmt(v, true);
    });
    timeTicks(t0, t1, W - M.r).forEach(([t, l]) => { const tx = s("text", { x: X(t), y: H - 6, "text-anchor": "middle" }, svg); tx.textContent = l; });
    if (lo) s("path", { d: bandOf(X, Y, ts, lo, hi), fill: wash(0.13) }, svg);
    if (P) {
      s("line", { x1: X(tLast), x2: X(tLast), y1: M.t, y2: H - M.b, stroke: C.line2, "stroke-width": 1, "stroke-dasharray": "2 3" }, svg);
      if (P.lo && P.hi) { const p = bandOf(X, Y, P.t, P.lo, P.hi); if (p) s("path", { d: p, fill: wash(0.11) }, svg); }
      s("path", { d: pathOf(X, Y, P.t, P.y), fill: "none", stroke: COL, "stroke-width": 2, "stroke-dasharray": "0.1 4.5", "stroke-linecap": "round" }, svg);
    }
    if (y3) s("path", { d: pathOf(X, Y, ts, y3), fill: "none", stroke: C.ref, "stroke-width": 1.5, "stroke-dasharray": "1 3", "stroke-linecap": "round" }, svg);
    if (y2) s("path", { d: pathOf(X, Y, ts, y2), fill: "none", stroke: C.ink2, "stroke-width": 1.5, "stroke-dasharray": "5 3", "stroke-linejoin": "round" }, svg);
    MK.forEach((m) => {
      const x = X(m.t);
      if (m.lo != null && m.hi != null && m.hi > m.lo) s("line", { x1: x, x2: x, y1: Y(m.lo), y2: Y(m.hi), stroke: C.ink2, "stroke-width": 1.5, "stroke-linecap": "round" }, svg);
      s("circle", { cx: x, cy: Y(m.y), r: 4, fill: C.ink2, stroke: C.white, "stroke-width": 1.5 }, svg);
    });
    s("path", { d: pathOf(X, Y, ts, ys), fill: "none", stroke: COL, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
    s("circle", { cx: X(tLast), cy: Y(ys[ys.length - 1]), r: 4, fill: COL, stroke: C.white, "stroke-width": 2 }, svg);
    const g = s("g", { opacity: 0 }, svg);
    const vl = s("line", { y1: M.t, y2: H - M.b, stroke: C.line2, "stroke-width": 1 }, g);
    const dot = s("circle", { r: 4.5, fill: COL, stroke: C.white, "stroke-width": 2 }, g);
    const tip = tipFor(host);
    const hit = s("rect", { x: 0, y: 0, width: W - M.r + 8, height: H, fill: "transparent" }, svg);
    const G = (x) => `<span class="g">${x}</span>`;
    const move = (ev) => {
      const box = svg.getBoundingClientRect();
      const px = (ev.clientX - box.left) * (W / box.width);
      const t = t0 + ((px - M.l) / (W - M.l - M.r)) * (t1 - t0);
      const mk = MK.map((m) => [m, Math.abs(X(m.t) - px)]).filter(([, dx]) => dx < 14).sort((a, b) => a[1] - b[1])[0];
      let x, y, html;
      if (mk) {
        const m = mk[0]; x = X(m.t); y = Y(m.y); dot.setAttribute("fill", C.ink2);
        html = m.tip || `${dateFmt(m.t)}<br><b>${fmt(m.y)}</b>`;
      } else if (P && t > tLast + (t1 - t0) * 0.004) {
        const j = bisect(P.t, t);
        x = X(P.t[j]); y = Y(P.y[j]); dot.setAttribute("fill", COL);
        html = `${dateFmt(P.t[j])} ${G(P.label || "projection")}<br><b>${fmt(P.y[j])}</b>`;
        if (P.lo && P.lo[j] != null) html += ` ${G(`(90%: ${fmt(P.lo[j])} to ${fmt(P.hi[j])})`)}`;
      } else {
        const i = bisect(ts, t);
        x = X(ts[i]); y = Y(ys[i]); dot.setAttribute("fill", COL);
        html = `${dateFmt(ts[i])}<br>${o.y1label ? G(o.y1label) + " " : ""}<b>${fmt(ys[i])}</b>`;
        if (lo && lo[i] != null) html += ` ${G(`(${fmt(lo[i])} to ${fmt(hi[i])})`)}`;
        if (y2 && y2[i] != null) html += `<br>${G(o.y2.label || "")} <b>${fmt(y2[i])}</b>`;
        if (y3 && y3[i] != null) html += `<br>${G(o.y3.label || "")} <b>${fmt(y3[i])}</b>`;
      }
      vl.setAttribute("x1", x); vl.setAttribute("x2", x); dot.setAttribute("cx", x); dot.setAttribute("cy", y);
      g.setAttribute("opacity", 1);
      tip.innerHTML = html; tip.classList.add("on");
      placeTip(host, tip, x * (box.width / W), y * (box.height / H));
    };
    const off = () => { g.setAttribute("opacity", 0); tip.classList.remove("on"); };
    hit.addEventListener("pointermove", move);
    hit.addEventListener("pointerdown", move);
    hit.addEventListener("pointerleave", off);
  });
}

/* Full-width tile sparkline: the last 12 months (or given points), with an optional dotted projection and band. */
export function tileSpark(host, vals, o = {}) {
  const v = vals.filter((x) => x != null);
  if (v.length < 2) return;
  mount(host, (W) => {
    const COL = metal();
    const H = o.height || 36, p = 3, Pj = o.proj;
    const svg = s("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, "aria-hidden": "true" }, host);
    const all = [...v, ...(Pj ? [...Pj.v, ...Pj.lo.filter((x) => x != null), ...Pj.hi.filter((x) => x != null)] : [])];
    if (o.ref != null) all.push(o.ref);
    const mn = Math.min(...all), mx = Math.max(...all);
    const hd = o.histDays || 365, pd = Pj ? Math.max(...Pj.days) : 0;
    const X = (day) => p + ((day + hd) / (hd + pd)) * (W - 2 * p);
    const Y = (x) => p + (1 - (x - mn) / (mx - mn || 1)) * (H - 2 * p);
    const hx = (i) => X(-hd + (i / (v.length - 1)) * hd);
    if (o.ref != null) s("line", { x1: 0, x2: W, y1: Y(o.ref), y2: Y(o.ref), stroke: C.line2, "stroke-width": 1, "stroke-dasharray": "3 3" }, svg);
    if (Pj) {
      let band = "";
      Pj.days.forEach((d, i) => { if (Pj.hi[i] != null) band += `${band ? "L" : "M"}${X(d).toFixed(1)},${Y(Pj.hi[i]).toFixed(1)}`; });
      for (let i = Pj.days.length - 1; i >= 0; i--) if (Pj.lo[i] != null) band += `L${X(Pj.days[i]).toFixed(1)},${Y(Pj.lo[i]).toFixed(1)}`;
      if (band) s("path", { d: band + "Z", fill: wash(0.12) }, svg);
      s("path", { d: Pj.days.map((d, i) => `${i ? "L" : "M"}${X(d).toFixed(1)},${Y(Pj.v[i]).toFixed(1)}`).join(""), fill: "none", stroke: COL, "stroke-width": 1.5, "stroke-dasharray": "0.1 3.5", "stroke-linecap": "round" }, svg);
    }
    s("path", { d: v.map((x, i) => `${i ? "L" : "M"}${hx(i).toFixed(1)},${Y(x).toFixed(1)}`).join(""), fill: "none", stroke: COL, "stroke-width": 1.5, "stroke-linejoin": "round" }, svg);
    s("circle", { cx: hx(v.length - 1), cy: Y(v[v.length - 1]), r: 2.6, fill: COL }, svg);
  });
}
