/* Métricas — desenha os cards e gráficos (SVG) e troca período/conta sem recarregar */
const NS = "http://www.w3.org/2000/svg";
const TREND = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 17l6-6 4 4 8-8M15 7h6v6"/></svg>';
const DONE = '<span class="mx-ok" aria-label="Publicado"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg></span>';
let uid = 0;

function fmt(n) {
  const v = Number(n) || 0;
  const abs = Math.abs(v);
  const cut = (x, d) => x.toFixed(d).replace(/\.?0+$/, "").replace(".", ",");
  if (abs >= 1e6) return cut(v / 1e6, 2) + "M";
  if (abs >= 1e4) return cut(v / 1e3, 1) + "K";
  if (abs >= 1e3) return cut(v / 1e3, 2) + "K";
  return String(Math.round(v));
}
const full = (n) => (Number(n) || 0).toLocaleString("pt-BR");
const pct = (n) => (n === null || n === undefined ? "—" : String(n).replace(".", ",") + "%");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function svg(w, h, cls) {
  const el = document.createElementNS(NS, "svg");
  el.setAttribute("viewBox", `0 0 ${w} ${h}`);
  el.setAttribute("preserveAspectRatio", "none");
  if (cls) el.setAttribute("class", cls);
  el.setAttribute("aria-hidden", "true");
  return el;
}
function node(parent, tag, attrs) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
  parent.appendChild(el);
  return el;
}
function gradient(defs, id, stops, vertical = true) {
  const g = node(defs, "linearGradient", vertical ? { id, x1: 0, y1: 0, x2: 0, y2: 1 } : { id, x1: 0, y1: 0, x2: 1, y2: 0 });
  for (const [off, color, op] of stops) node(g, "stop", { offset: off, "stop-color": color, "stop-opacity": op ?? 1 });
  return `url(#${id})`;
}

/* Curva suave monotônica (não passa abaixo de zero nem cria picos falsos) */
function smooth(pts) {
  const n = pts.length;
  if (!n) return "";
  if (n === 1) return `M${pts[0][0]},${pts[0][1]}`;
  const dx = [], m = [], t = new Array(n);
  for (let i = 0; i < n - 1; i++) {
    dx[i] = pts[i + 1][0] - pts[i][0];
    m[i] = dx[i] ? (pts[i + 1][1] - pts[i][1]) / dx[i] : 0;
  }
  t[0] = m[0];
  t[n - 1] = m[n - 2];
  for (let i = 1; i < n - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2;
  for (let i = 0; i < n - 1; i++) {
    if (!m[i]) { t[i] = 0; t[i + 1] = 0; continue; }
    const a = t[i] / m[i], b = t[i + 1] / m[i], h = a * a + b * b;
    if (h > 9) { const k = 3 / Math.sqrt(h); t[i] = k * a * m[i]; t[i + 1] = k * b * m[i]; }
  }
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 0; i < n - 1; i++) {
    const h = dx[i] / 3;
    d += ` C${pts[i][0] + h},${pts[i][1] + t[i] * h} ${pts[i + 1][0] - h},${pts[i + 1][1] - t[i + 1] * h} ${pts[i + 1][0]},${pts[i + 1][1]}`;
  }
  return d;
}
function points(values, w, h, top = 6, bottom = 2, max) {
  const m = max ?? Math.max(1, ...values);
  const n = values.length;
  return values.map((v, i) => [n === 1 ? w / 2 : (i / (n - 1)) * w, top + (1 - (Number(v) || 0) / m) * (h - top - bottom)]);
}

function badge(el, delta) {
  if (!el) return;
  if (delta === null || delta === undefined) { el.textContent = ""; return; }
  el.textContent = (delta >= 0 ? "+" : "") + String(delta).replace(".", ",") + "%";
  el.classList.toggle("is-down", delta < 0);
}

function drawRing(box, t) {
  box.innerHTML = "";
  const id = `mxr${++uid}`;
  const s = svg(132, 132);
  s.setAttribute("preserveAspectRatio", "xMidYMid meet");
  const defs = node(s, "defs");
  const grad = gradient(defs, id, [["0", "#2563eb"], ["1", "#0ea5e9"]], false);
  const f = node(defs, "filter", { id: id + "g", x: "-30%", y: "-30%", width: "160%", height: "160%" });
  node(f, "feGaussianBlur", { stdDeviation: "3.5", result: "b" });
  const m = node(f, "feMerge");
  node(m, "feMergeNode", { in: "b" });
  node(m, "feMergeNode", { in: "SourceGraphic" });
  const prev = t.views_delta === null ? null : t.views / (1 + t.views_delta / 100);
  const ratio = t.views ? (prev ? Math.min(1, t.views / Math.max(t.views, prev)) : 1) : 0;
  const eng = t.engagement ? Math.min(1, t.engagement / 12) : 0;
  const ring = (r, w, frac, color, glow) => {
    const c = 2 * Math.PI * r;
    node(s, "circle", { cx: 66, cy: 66, r, fill: "none", stroke: "#16161d", "stroke-width": w });
    if (frac <= 0) return;
    const arc = node(s, "circle", {
      cx: 66, cy: 66, r, fill: "none", stroke: color, "stroke-width": w, "stroke-linecap": "round",
      "stroke-dasharray": `${c * frac} ${c}`, transform: "rotate(-90 66 66)",
    });
    if (glow) arc.setAttribute("filter", `url(#${id}g)`);
  };
  ring(58, 9, ratio, grad, true);
  ring(45, 3, eng, "#60a5fa", false);
  box.appendChild(s);
  const center = document.createElement("div");
  center.className = "mx-ring__center";
  const d = t.views_delta;
  const waiting = !t.views && t.reels > 0 && !t.with_views;
  center.innerHTML = waiting
    ? `<strong>—</strong><span class="is-wait">views a caminho</span>`
    : `<strong>${fmt(t.views)}</strong>${d === null ? "" : `<span class="${d < 0 ? "is-down" : ""}">${d >= 0 ? "+" : ""}${String(d).replace(".", ",")}%</span>`}`;
  box.appendChild(center);
}

function drawBars(box, series) {
  box.innerHTML = "";
  const vals = series.reels;
  const n = vals.length;
  const W = 300, H = 70;
  const s = svg(W, H);
  const defs = node(s, "defs");
  const silver = gradient(defs, `mxb${++uid}`, [["0", "#e4e4e7", 0.95], ["1", "#52525b", 0.35]]);
  const blue = gradient(defs, `mxb${++uid}`, [["0", "#60a5fa"], ["1", "#2563eb", 0.5]]);
  const max = Math.max(1, ...vals);
  const top = vals.indexOf(Math.max(...vals));
  const gap = n > 40 ? 1 : 3;
  const bw = Math.max(1, (W - gap * (n - 1)) / n);
  vals.forEach((v, i) => {
    const h = v ? Math.max(3, (v / max) * (H - 2)) : 1.5;
    node(s, "rect", { x: i * (bw + gap), y: H - h, width: bw, height: h, rx: Math.min(2, bw / 2), fill: v && i === top ? blue : silver, opacity: v ? 1 : 0.35 });
  });
  box.appendChild(s);
  const x = document.createElement("div");
  x.className = "mx-bars__x";
  const L = series.labels;
  const picks = n <= 1 ? [0] : [0, Math.round((n - 1) / 3), Math.round((2 * (n - 1)) / 3), n - 1];
  x.innerHTML = picks.map((i) => `<span>${esc(L[i])}</span>`).join("");
  box.appendChild(x);
}

function drawWave(box, values) {
  box.innerHTML = "";
  const W = 300, H = 56;
  const s = svg(W, H);
  const defs = node(s, "defs");
  const fill = gradient(defs, `mxw${++uid}`, [["0", "#d4d4d8", 0.35], ["1", "#d4d4d8", 0]]);
  const pts = points(values.length > 1 ? values : [0, ...values], W, H, 6, 1);
  const line = smooth(pts);
  node(s, "path", { d: `${line} L${W},${H} L0,${H} Z`, fill });
  node(s, "path", { d: line, fill: "none", stroke: "#e4e4e7", "stroke-width": 1.6, "vector-effect": "non-scaling-stroke" });
  box.appendChild(s);
}

function spark(values) {
  const W = 84, H = 22;
  const s = svg(W, H);
  const pts = points(values.length > 1 ? values : [0, ...values], W, H, 3, 2);
  node(s, "path", { d: smooth(pts), fill: "none", stroke: "#a1a1aa", "stroke-width": 1.4, "vector-effect": "non-scaling-stroke" });
  return s.outerHTML;
}

function drawTimeline(root, data, state) {
  const box = root.querySelector("[data-mx-chart]");
  const tip = root.querySelector("[data-mx-tip]");
  const xaxis = root.querySelector("[data-mx-xaxis]");
  box.querySelectorAll(":scope > :not([data-mx-tip])").forEach((el) => el.remove());
  tip.hidden = true;
  const { labels, views, likes, tops, reels } = data.series;
  const n = labels.length;
  const total = views.reduce((a, b) => a + b, 0);
  const picks = n <= 12 ? labels.map((_, i) => i) : Array.from({ length: 10 }, (_, k) => Math.round((k * (n - 1)) / 9));
  xaxis.innerHTML = [...new Set(picks)].map((i) => `<span>${esc(labels[i])}</span>`).join("");
  if (!total) {
    const empty = document.createElement("div");
    empty.className = "mx-chart__empty";
    empty.textContent = data.totals.reels ? "Os números de views da Meta ainda estão chegando." : "Nenhum reel publicado neste período.";
    box.prepend(empty);
    return;
  }
  const legend = root.querySelector(".mx-legend li");
  if (legend) legend.lastChild.textContent = data.hourly ? "Visualizações por hora" : "Visualizações diárias";
  const W = Math.max(320, box.clientWidth || 900);
  const H = box.clientHeight || 230;
  const s = svg(W, H);
  s.setAttribute("preserveAspectRatio", "none");
  const defs = node(s, "defs");
  const id = `mxt${++uid}`;
  const area = gradient(defs, id, [["0", "#3b82f6", 0.45], ["0.6", "#2563eb", 0.12], ["1", "#060608", 0]]);
  const stroke = gradient(defs, id + "s", [["0", "#2563eb"], ["0.5", "#3b82f6"], ["1", "#60a5fa"]], false);
  const f = node(defs, "filter", { id: id + "g", x: "-10%", y: "-30%", width: "120%", height: "160%" });
  node(f, "feGaussianBlur", { stdDeviation: "4", result: "b" });
  const mg = node(f, "feMerge");
  node(mg, "feMergeNode", { in: "b" });
  node(mg, "feMergeNode", { in: "SourceGraphic" });

  const top = 34, bottom = 8;
  const vmax = Math.max(...views) * 1.12;
  for (let k = 1; k <= 3; k++) {
    const y = top + ((H - top - bottom) * k) / 4;
    node(s, "line", { x1: 0, x2: W, y1: y, y2: y, stroke: "#15151b", "stroke-width": 1 });
  }
  const pv = points(views, W, H, top, bottom, vmax);
  const pl = points(likes, W, H, top + 30, bottom, Math.max(1, ...likes) * 1.1);
  const line = smooth(pv);
  node(s, "path", { d: `${line} L${W},${H} L0,${H} Z`, fill: area });
  node(s, "path", { d: smooth(pl), fill: "none", stroke: "#71717a", "stroke-width": 1.4, "stroke-dasharray": "4 4" });
  node(s, "path", { d: line, fill: "none", stroke, "stroke-width": 2.4, filter: `url(#${id}g)` });

  const avg = data.totals.avg_views;
  const avgY = top + (1 - avg / vmax) * (H - top - bottom);
  node(s, "line", { x1: 0, x2: W, y1: avgY, y2: avgY, stroke: "#3f3f46", "stroke-width": 1, "stroke-dasharray": "2 5" });

  const peak = data.peak;
  if (peak) {
    const [px, py] = pv[peak.index];
    node(s, "line", { x1: px, x2: px, y1: py, y2: H - bottom, stroke: "#60a5fa", "stroke-width": 1, "stroke-dasharray": "3 4", opacity: 0.7 });
    node(s, "circle", { cx: px, cy: py, r: 9, fill: "#3b82f6", opacity: 0.25 });
    node(s, "circle", { cx: px, cy: py, r: 5, fill: "#60a5fa", stroke: "#fff", "stroke-width": 1.5 });
  }
  const hoverLine = node(s, "line", { y1: top - 10, y2: H - bottom, stroke: "#52525b", "stroke-width": 1, opacity: 0 });
  const hoverDot = node(s, "circle", { r: 4.5, fill: "#3b82f6", stroke: "#fff", "stroke-width": 1.5, opacity: 0 });
  box.prepend(s);

  const tag = (x, y, html) => {
    const t = document.createElement("div");
    t.className = "mx-tag";
    t.innerHTML = html;
    t.style.left = `${Math.min(Math.max(x, 70), W - 70)}px`;
    t.style.top = `${y}px`;
    box.appendChild(t);
  };
  if (peak) tag(pv[peak.index][0], pv[peak.index][1] - 14, `Pico: <b>${esc(peak.label)}</b> · ${fmt(peak.views)} views`);
  tag(W * 0.78, avgY - 6, `Média: <b>${fmt(avg)}</b>/${data.hourly ? "hora" : "dia"}`);

  const show = (i) => {
    const [x, y] = pv[i];
    hoverLine.setAttribute("x1", x); hoverLine.setAttribute("x2", x); hoverLine.setAttribute("opacity", 1);
    hoverDot.setAttribute("cx", x); hoverDot.setAttribute("cy", y); hoverDot.setAttribute("opacity", 1);
    const t = tops[i];
    tip.innerHTML = `<p class="mx-tip__d">${esc(labels[i])}${data.hourly ? "" : ""} · ${reels[i]} reel${reels[i] === 1 ? "" : "s"}</p>
      ${t ? `<p class="mx-tip__t">${esc(t.title)}</p><p>@${esc(t.account)}</p>` : ""}
      <p>Views: <b>${full(views[i])}</b> · Curtidas: <b>${full(likes[i])}</b></p>`;
    tip.hidden = false;
    const tw = tip.offsetWidth;
    tip.style.left = `${Math.min(Math.max(x - tw / 2, 0), W - tw)}px`;
    tip.style.top = `${Math.max(0, y - tip.offsetHeight - 16)}px`;
  };
  const hide = () => { tip.hidden = true; hoverLine.setAttribute("opacity", 0); hoverDot.setAttribute("opacity", 0); };
  s.addEventListener("pointermove", (e) => {
    const r = s.getBoundingClientRect();
    const rel = (e.clientX - r.left) / r.width;
    show(Math.min(n - 1, Math.max(0, Math.round(rel * (n - 1)))));
  }, { signal: state.signal });
  s.addEventListener("pointerleave", hide, { signal: state.signal });
}

function render(root, data, state) {
  const t = data.totals;
  const set = (key, value) => { const el = root.querySelector(`[data-mx="${key}"]`); if (el) el.textContent = value; };
  const prevWord = data.hourly ? "ontem" : "período anterior";
  drawRing(root.querySelector("[data-mx-ring]"), t);
  set("likes", fmt(t.likes));
  set("engagement", pct(t.engagement));
  set("reels", full(t.reels));
  badge(root.querySelector('[data-mx-badge="reels_delta"]'), t.reels_delta);
  set("reels_vs", t.reels_prev ? `${t.reels - t.reels_prev >= 0 ? "+" : ""}${t.reels - t.reels_prev} vs. ${prevWord}` : `Sem reels no ${prevWord}`);
  set("likes_big", fmt(t.likes));
  badge(root.querySelector('[data-mx-badge="likes_delta"]'), t.likes_delta);
  set("likes_vs", t.engagement_prev !== null ? `Engajamento antes: ${pct(t.engagement_prev)}` : `Curtidas dos reels do período`);
  set("engagement_duo", pct(t.engagement));
  set("avg_likes_reel", fmt(t.avg_likes_reel));
  set("followers", t.followers === null ? "—" : fmt(t.followers));
  set("followers_vs", t.followers === null ? "Sem dados de seguidores ainda" : `Somando ${t.followers_accounts} conta${t.followers_accounts === 1 ? "" : "s"}`);
  set("avg_followers", t.avg_followers === null ? "—" : fmt(t.avg_followers));
  set("accounts", full(t.accounts));
  for (const key of ["reels", "likes"]) {
    const el = root.querySelector(`[data-mx-trend="${key}"]`);
    if (!el) continue;
    el.innerHTML = TREND;
    el.classList.toggle("is-down", (t[`${key}_delta`] ?? 0) < 0);
  }
  const fol = root.querySelector("[data-mx-fol]");
  const fmax = Math.max(1, ...t.top_followers.map((a) => a.followers));
  fol.innerHTML = t.top_followers.map((a) => `<li><span>@${esc(a.username)}</span><b>${fmt(a.followers)}</b><i style="width:${Math.max(6, (a.followers / fmax) * 100)}%"></i></li>`).join("");

  drawBars(root.querySelector("[data-mx-bars]"), data.series);
  drawWave(root.querySelector("[data-mx-wave]"), data.series.likes);
  drawTimeline(root, data, state);

  const tbody = root.querySelector("[data-mx-matrix]");
  tbody.innerHTML = data.matrix.length
    ? data.matrix.map((r) => `<tr><td>@${esc(r.username)}</td><td>${full(r.posts)}</td><td>${fmt(r.views)}</td><td>${pct(r.engagement)}</td><td>${spark(r.spark)}</td></tr>`).join("")
    : `<tr><td class="mx-empty" colspan="5">Nenhuma conta publicou reels neste período.</td></tr>`;
  const more = root.querySelector("[data-mx-matrix-more]");
  more.hidden = data.matrix_total <= data.matrix.length;
  more.textContent = `Mostrando ${data.matrix.length} de ${data.matrix_total} contas — use Exportar para ver todas.`;

  const list = root.querySelector("[data-mx-top]");
  list.innerHTML = data.top.length
    ? data.top.map((r) => {
        const inner = `<span class="mx-thumb">${DONE}</span>
          <span class="mx-top__name"><strong>${esc(r.title)}</strong><span>@${esc(r.account)} · ${esc(r.posted)}</span></span>
          <span class="mx-top__num">${r.views === null
            ? `<strong>♥ ${fmt(r.likes)}</strong><span>views a caminho</span>`
            : `<strong>${fmt(r.views)} views</strong><span>♥ ${fmt(r.likes)}</span>`}</span>`;
        return r.url ? `<li><a href="${esc(r.url)}" target="_blank" rel="noopener noreferrer">${inner}</a></li>` : `<li><div>${inner}</div></li>`;
      }).join("")
    : `<li class="mx-top__empty">Os reels mais vistos aparecem aqui.</li>`;

  root.querySelector("[data-mx-insights-list]").innerHTML = data.insights
    .map((i) => `<li><strong>${esc(i.title)}</strong><span>${esc(i.text)}</span></li>`).join("");
  const upd = root.querySelector("[data-mx-updated]");
  if (upd) upd.textContent = `Atualizado às ${data.updated_at}`;
}

export function mountMetrics(root) {
  const holder = root.querySelector("[data-mx-data]");
  if (!holder) return () => {};
  let data = JSON.parse(holder.textContent);
  const life = new AbortController();
  let drawLife = new AbortController();
  const opt = { signal: life.signal };
  const body = root.querySelector("[data-mx-body]");
  const segBtns = [...root.querySelectorAll("[data-period]")];
  const custom = root.querySelector("[data-mx-custom]");
  const startIn = root.querySelector("[data-mx-start]");
  const endIn = root.querySelector("[data-mx-end]");
  const accBtn = root.querySelector("[data-mx-acc-btn]");
  const accMenu = root.querySelector("[data-mx-acc-menu]");
  const accList = root.querySelector("[data-mx-acc-list]");
  const accSearch = root.querySelector("[data-mx-acc-search]");
  const accLabel = root.querySelector("[data-mx-acc-label]");
  const insBtn = root.querySelector("[data-mx-insights-btn]");
  const insPanel = root.querySelector("[data-mx-insights]");
  const exportLink = root.querySelector("[data-mx-export]");
  const state = { period: data.period, account: data.account_id, start: data.start, end: data.end };

  const query = () => {
    const p = new URLSearchParams({ periodo: state.period });
    if (state.account) p.set("conta", state.account);
    if (state.period === "custom") { p.set("inicio", state.start); p.set("fim", state.end); }
    return p.toString();
  };
  const sync = () => {
    segBtns.forEach((b) => b.classList.toggle("is-on", b.dataset.period === state.period));
    const acc = data.accounts.find((a) => a.id === state.account);
    accLabel.textContent = acc ? `@${acc.username}` : `Todas as contas (${data.accounts.length})`;
    exportLink.href = `/metricas/exportar?${query()}`;
    startIn.value = data.start;
    endIn.value = data.end;
  };
  const paint = () => {
    drawLife.abort();
    drawLife = new AbortController();
    render(root, data, { signal: drawLife.signal });
    sync();
  };
  const closeAll = (except) => {
    for (const [panel, btn] of [[custom, null], [accMenu, accBtn], [insPanel, insBtn]]) {
      if (panel === except) continue;
      panel.hidden = true;
      btn?.setAttribute("aria-expanded", "false");
    }
  };
  let seq = 0;
  const load = async () => {
    const mine = ++seq;
    body.classList.add("is-loading");
    try {
      const res = await fetch(`/metricas/dados?${query()}`, { headers: { Accept: "application/json" }, signal: life.signal });
      if (!res.ok) throw new Error(String(res.status));
      const next = await res.json();
      if (mine !== seq) return;
      data = next;
      state.period = data.period;
      state.account = data.account_id;
      history.replaceState(history.state, "", `/metricas?${query()}`);
      paint();
    } catch (err) {
      if (err.name !== "AbortError") console.warn("[metricas]", err);
    } finally {
      if (mine === seq) body.classList.remove("is-loading");
    }
  };

  segBtns.forEach((b) => b.addEventListener("click", () => {
    if (b.dataset.period === "custom") {
      const open = custom.hidden;
      closeAll(custom);
      custom.hidden = !open;
      return;
    }
    closeAll();
    if (state.period === b.dataset.period) return;
    state.period = b.dataset.period;
    load();
  }, opt));
  root.querySelector("[data-mx-apply]").addEventListener("click", () => {
    if (!startIn.value || !endIn.value) return;
    state.period = "custom";
    state.start = startIn.value;
    state.end = endIn.value;
    custom.hidden = true;
    load();
  }, opt);

  const fillAccounts = () => {
    const q = accSearch.value.trim().toLowerCase().replace(/^@/, "");
    const items = [{ id: null, username: null }, ...data.accounts.filter((a) => !q || a.username.toLowerCase().includes(q))];
    accList.innerHTML = items.map((a) => `<li><button type="button" role="option" data-acc="${a.id ?? ""}" class="${(a.id ?? null) === (state.account ?? null) ? "is-on" : ""}">${a.id ? "@" + esc(a.username) : `Todas as contas (${data.accounts.length})`}</button></li>`).join("");
  };
  accBtn.addEventListener("click", () => {
    const open = accMenu.hidden;
    closeAll(accMenu);
    accMenu.hidden = !open;
    accBtn.setAttribute("aria-expanded", String(open));
    if (open) { accSearch.value = ""; fillAccounts(); accSearch.focus(); }
  }, opt);
  accSearch.addEventListener("input", fillAccounts, opt);
  accList.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-acc]");
    if (!btn) return;
    const id = btn.dataset.acc ? Number(btn.dataset.acc) : null;
    closeAll();
    if (id === (state.account ?? null)) return;
    state.account = id;
    load();
  }, opt);
  insBtn.addEventListener("click", () => {
    const open = insPanel.hidden;
    closeAll(insPanel);
    insPanel.hidden = !open;
    insBtn.setAttribute("aria-expanded", String(open));
  }, opt);
  document.addEventListener("pointerdown", (e) => {
    if (!root.querySelector(".mx-controls").contains(e.target)) closeAll();
  }, opt);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeAll(); }, opt);

  let rz;
  window.addEventListener("resize", () => {
    clearTimeout(rz);
    rz = setTimeout(() => { drawLife.abort(); drawLife = new AbortController(); drawTimeline(root, data, { signal: drawLife.signal }); }, 150);
  }, opt);

  paint();
  return () => { life.abort(); drawLife.abort(); clearTimeout(rz); };
}
