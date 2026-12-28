/* Gráfico "Evolução dos Reels" no estilo da ZayonBot: SVG no tamanho real do card
   (nada achatado), curva monótona com brilho, área degradê e tooltip no ponto.
   Lê os dados do <script data-zb-chart> que o servidor coloca no card. */
(function () {
  "use strict";
  var NS = "http://www.w3.org/2000/svg";
  var nf = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 1 });

  function svg(tag, attrs, parent) {
    var el = document.createElementNS(NS, tag);
    for (var k in attrs) el.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(el);
    return el;
  }

  function fmtAxis(v) {
    if (v >= 1000) {
      var k = v / 1000;
      return (Math.abs(k - Math.round(k)) < 0.05 ? String(Math.round(k)) : k.toFixed(1).replace(".", ",")) + "k";
    }
    return nf.format(v);
  }

  function monotonePath(pts) {
    var n = pts.length;
    if (!n) return "";
    if (n === 1) return "M" + pts[0].x + "," + pts[0].y;
    var dx = [], m = [], t = [], i;
    for (i = 0; i < n - 1; i++) {
      dx[i] = pts[i + 1].x - pts[i].x;
      m[i] = (pts[i + 1].y - pts[i].y) / dx[i];
    }
    t[0] = m[0];
    t[n - 1] = m[n - 2];
    for (i = 1; i < n - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2;
    for (i = 0; i < n - 1; i++) {
      if (m[i] === 0) { t[i] = 0; t[i + 1] = 0; continue; }
      var a = t[i] / m[i], b = t[i + 1] / m[i], s = a * a + b * b;
      if (s > 9) { var k = 3 / Math.sqrt(s); t[i] = k * a * m[i]; t[i + 1] = k * b * m[i]; }
    }
    var d = "M" + pts[0].x + "," + pts[0].y;
    for (i = 0; i < n - 1; i++) {
      var h = dx[i] / 3;
      d += " C" + (pts[i].x + h) + "," + (pts[i].y + t[i] * h) + " " +
        (pts[i + 1].x - h) + "," + (pts[i + 1].y - t[i + 1] * h) + " " +
        pts[i + 1].x + "," + pts[i + 1].y;
    }
    return d;
  }

  function draw(host, data, animate) {
    var W = Math.max(320, host.clientWidth);
    var H = Math.max(160, host.clientHeight || 300);
    host.innerHTML = "";
    host._zbSize = W + "x" + H;
    var ml = 48, mr = 14, mt = 18, mb = 32;
    var pw = W - ml - mr, ph = H - mt - mb;
    var values = (data.values || []).map(function (v) { return v == null ? null : Number(v) || 0; });
    var N = values.length;
    if (!N) return;
    var integer = values.every(function (v) { return v == null || Math.round(v) === v; });
    var peak = 0;
    values.forEach(function (v) { if (v != null && v > peak) peak = v; });
    var raw = Math.max(peak, 1) / 4;
    var e10 = Math.pow(10, Math.floor(Math.log10(raw)));
    var fr = raw / e10;
    var step = (fr <= 1 ? 1 : fr <= 2 ? 2 : fr <= 5 ? 5 : 10) * e10;
    if (integer) step = Math.max(1, Math.round(step));
    var nTicks = Math.max(1, Math.ceil(peak / step));
    var max = step * nTicks;
    var X = function (i) { return ml + (N > 1 ? (i / (N - 1)) * pw : pw / 2); };
    var Y = function (v) { return mt + ph - (v / max) * ph; };

    var root = svg("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, class: "zb-svg", role: "img", "aria-label": data.metric || "Reels" }, host);
    var defs = svg("defs", {}, root);
    var uid = "zb" + Math.random().toString(36).slice(2, 7);
    var lg = svg("linearGradient", { id: uid + "L", x1: "0", y1: "0", x2: "1", y2: "0" }, defs);
    svg("stop", { offset: "0%", "stop-color": "#cfcfd4" }, lg);
    svg("stop", { offset: "45%", "stop-color": "#ffffff" }, lg);
    svg("stop", { offset: "100%", "stop-color": "#e8e8ec" }, lg);
    var ag = svg("linearGradient", { id: uid + "A", x1: "0", y1: "0", x2: "0", y2: "1" }, defs);
    svg("stop", { offset: "0%", "stop-color": "#ffffff", "stop-opacity": "0.34" }, ag);
    svg("stop", { offset: "45%", "stop-color": "#c4c4cc", "stop-opacity": "0.14" }, ag);
    svg("stop", { offset: "100%", "stop-color": "#050505", "stop-opacity": "0" }, ag);
    var glow = svg("filter", { id: uid + "G", x: "-25%", y: "-60%", width: "150%", height: "220%" }, defs);
    svg("feGaussianBlur", { in: "SourceGraphic", stdDeviation: "3.2", result: "b" }, glow);
    var mg = svg("feMerge", {}, glow);
    svg("feMergeNode", { in: "b" }, mg);
    svg("feMergeNode", { in: "SourceGraphic" }, mg);

    for (var g = 0; g <= nTicks; g++) {
      var gv = step * g;
      svg("text", { x: ml - 10, y: Y(gv) + 4, "text-anchor": "end", class: "zb-axis" }, root).textContent = fmtAxis(gv);
    }
    var every = N <= 8 ? 1 : N <= 16 ? 2 : N <= 24 ? 3 : Math.ceil(N / 7);
    (data.points || []).forEach(function (label, i) {
      var rest = N - 1 - i;
      var regular = i % every === 0 && (rest === 0 || rest >= Math.ceil(every / 2));
      if (!regular && rest !== 0) return;
      svg("text", { x: X(i), y: H - 10, "text-anchor": i === 0 ? "start" : (rest === 0 ? "end" : "middle"), class: "zb-axis" }, root).textContent = label;
    });

    var pts = [];
    values.forEach(function (v, i) { if (v != null) pts.push({ x: X(i), y: Y(v), i: i, v: v }); });
    // Tudo zero: só os eixos, sem a linha chapada no chão.
    if (!pts.length || peak <= 0) return;

    var line = monotonePath(pts);
    var base = mt + ph;
    var area = line + " L" + pts[pts.length - 1].x + "," + base + " L" + pts[0].x + "," + base + " Z";
    svg("path", { d: area, fill: "url(#" + uid + "A)", class: animate ? "zb-area zb-area--in" : "zb-area" }, root);
    svg("path", { d: line, fill: "none", stroke: "#ffffff", "stroke-width": "6", "stroke-linecap": "round", opacity: "0.16", filter: "url(#" + uid + "G)", class: "zb-line-glow" }, root);
    var path = svg("path", { d: line, fill: "none", stroke: "url(#" + uid + "L)", "stroke-width": "2.1", "stroke-linecap": "round", "stroke-linejoin": "round", class: "zb-line" }, root);
    if (animate) {
      try {
        var len = path.getTotalLength();
        path.style.strokeDasharray = len;
        path.style.strokeDashoffset = len;
        path.getBoundingClientRect();
        path.style.transition = "stroke-dashoffset 1.1s cubic-bezier(.22,1,.36,1)";
        path.style.strokeDashoffset = "0";
      } catch (_) {}
    }

    var cursor = svg("line", { x1: 0, x2: 0, y1: mt, y2: base, class: "zb-cursor", opacity: "0" }, root);
    var dot = svg("circle", { cx: 0, cy: 0, r: 4.5, class: "zb-hover-dot", opacity: "0" }, root);
    var hit = svg("rect", { x: ml, y: mt, width: pw, height: ph, fill: "transparent" }, root);
    var tip = document.createElement("div");
    tip.className = "zb-tip";
    host.appendChild(tip);

    function show(e) {
      var rect = host.getBoundingClientRect();
      var idx = N > 1 ? Math.round(((e.clientX - rect.left - ml) / pw) * (N - 1)) : 0;
      idx = Math.max(0, Math.min(N - 1, idx));
      var best = pts[0], bd = Infinity;
      pts.forEach(function (p) { var dd = Math.abs(p.i - idx); if (dd < bd) { bd = dd; best = p; } });
      cursor.setAttribute("x1", best.x); cursor.setAttribute("x2", best.x); cursor.setAttribute("opacity", "1");
      dot.setAttribute("cx", best.x); dot.setAttribute("cy", best.y); dot.setAttribute("opacity", "1");
      var when = (data.tips && data.tips[best.i]) || (data.points || [])[best.i] || "";
      tip.innerHTML = '<span class="zb-tip__d"></span><strong></strong><span class="zb-tip__o"></span>';
      tip.children[0].textContent = when;
      tip.children[1].textContent = nf.format(best.v);
      tip.children[2].textContent = data.metric || "";
      tip.classList.add("is-on");
      var tw = tip.offsetWidth, th = tip.offsetHeight;
      var top = best.y - th - 16, left;
      if (top >= 0) {
        left = Math.max(4, Math.min(W - tw - 4, best.x - tw / 2));
      } else {
        top = Math.max(0, best.y - th / 2);
        left = best.x - tw - 14 >= 4 ? best.x - tw - 14 : best.x + 14;
      }
      tip.style.left = left + "px";
      tip.style.top = top + "px";
    }
    function hide() {
      cursor.setAttribute("opacity", "0");
      dot.setAttribute("opacity", "0");
      tip.classList.remove("is-on");
    }
    hit.addEventListener("mousemove", show);
    hit.addEventListener("mouseleave", hide);
    hit.addEventListener("touchmove", function (e) { if (e.touches[0]) show(e.touches[0]); }, { passive: true });
    hit.addEventListener("touchend", hide);
  }

  function mount(animate) {
    var root = document.getElementById("dash-chart-mount");
    if (!root) return;
    var series = root.querySelector("[data-chart-series]:not([hidden])") || root.querySelector("[data-chart-series]");
    var json = series && series.querySelector("script[data-zb-chart]");
    if (!json) return;
    var data;
    try { data = JSON.parse(json.textContent || "{}"); } catch (_) { return; }
    var host = series.querySelector(".zb-chart");
    if (!host) {
      host = document.createElement("div");
      host.className = "zb-chart";
      series.appendChild(host);
    }
    root.classList.add("has-zb-chart");
    host._zbData = data;
    draw(host, data, animate);
  }

  var rt = 0;
  function redrawIfResized() {
    clearTimeout(rt);
    rt = setTimeout(function () {
      var host = document.querySelector("#dash-chart-mount .zb-chart");
      if (!host || !host._zbData) return;
      var size = Math.max(320, host.clientWidth) + "x" + Math.max(160, host.clientHeight || 300);
      if (size !== host._zbSize) draw(host, host._zbData, false);
    }, 200);
  }

  var watched = null;
  // Liga no #dash-chart-mount atual. A navegação do site troca a página sem recarregar,
  // então o app.js chama isto de novo toda vez que monta a dash.
  function boot() {
    var root = document.getElementById("dash-chart-mount");
    if (!root) return;
    if (watched !== root) {
      watched = root;
      // O painel troca o conteúdo do card quando muda o período ou chega do carregamento preguiçoso.
      new MutationObserver(function () {
        if (!root.querySelector(".zb-chart")) mount(true);
      }).observe(root, { childList: true, subtree: true });
      if (window.ResizeObserver) new ResizeObserver(redrawIfResized).observe(root);
    }
    if (!root.querySelector(".zb-chart")) mount(true);
  }
  window.ZBChart = { mount: boot };
  window.addEventListener("resize", redrawIfResized);

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
  window.addEventListener("load", function () { if (document.getElementById("dash-chart-mount")) mount(false); });
})();
