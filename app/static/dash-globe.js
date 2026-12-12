/* Viralyze — globo pontilhado (canvas) + drag + switch Girar + partículas do hero */
(function () {
  let raf = 0;
  let onResize = null;
  let unbindPointer = null;
  let initGen = 0;
  let landCache = null;

  let fxRaf = 0;
  let fxResize = null;
  let fxUnbind = null;
  let fxGen = 0;

  function stopHeroFx() {
    if (fxRaf) cancelAnimationFrame(fxRaf);
    fxRaf = 0;
    if (fxResize) {
      window.removeEventListener("resize", fxResize);
      fxResize = null;
    }
    if (fxUnbind) {
      fxUnbind();
      fxUnbind = null;
    }
  }

  window.initDashHeroFx = function initDashHeroFx() {
    stopHeroFx();
    const myGen = ++fxGen;
    const hero = document.getElementById("ib2-hero");
    const canvas = document.getElementById("dash-hero-fx");
    if (!hero || !canvas) return;
    const ctx = canvas.getContext("2d", { alpha: true });
    if (!ctx) return;

    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    let W = 0;
    let H = 0;
    const mouse = { x: -9999, y: -9999, active: false };
    const COUNT = reduce ? 40 : 110;
    const stars = [];

    function spawn() {
      const right = Math.random() > 0.22;
      return {
        x: right ? W * (0.35 + Math.random() * 0.65) : Math.random() * W * 0.45,
        y: Math.random() * H,
        vx: (Math.random() - 0.5) * 0.22,
        vy: (Math.random() - 0.5) * 0.22,
        size: 0.35 + Math.random() * 0.85,
        a: 0.18 + Math.random() * 0.42,
        tw: Math.random() * Math.PI * 2,
        tws: 0.02 + Math.random() * 0.04,
        rot: Math.random() * Math.PI,
        spikes: Math.random() > 0.62 ? 4 : 0,
        drift: 0.08 + Math.random() * 0.18,
      };
    }

    function drawStar(x, y, size, rot, alpha, spikes) {
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(rot);
      ctx.globalAlpha = alpha;
      if (spikes) {
        // Cruz / estrelinha de 4 pontas
        ctx.beginPath();
        for (let i = 0; i < 8; i++) {
          const ang = (i * Math.PI) / 4;
          const r = i % 2 === 0 ? size : size * 0.28;
          const px = Math.cos(ang) * r;
          const py = Math.sin(ang) * r;
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.closePath();
        ctx.fillStyle = "#fff";
        ctx.fill();
      } else {
        // Ponto brilhante com glow
        const g = ctx.createRadialGradient(0, 0, 0, 0, 0, size * 2.2);
        g.addColorStop(0, "rgba(255,255,255,1)");
        g.addColorStop(0.35, "rgba(255,255,255,0.55)");
        g.addColorStop(1, "rgba(255,255,255,0)");
        ctx.beginPath();
        ctx.fillStyle = g;
        ctx.arc(0, 0, size * 2.2, 0, Math.PI * 2);
        ctx.fill();
        ctx.beginPath();
        ctx.fillStyle = "#fff";
        ctx.arc(0, 0, Math.max(0.45, size * 0.35), 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    function resize() {
      const rect = hero.getBoundingClientRect();
      W = Math.max(1, Math.floor(rect.width));
      H = Math.max(1, Math.floor(rect.height));
      canvas.width = Math.floor(W * dpr);
      canvas.height = Math.floor(H * dpr);
      canvas.style.width = W + "px";
      canvas.style.height = H + "px";
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (!stars.length) {
        for (let i = 0; i < COUNT; i++) stars.push(spawn());
      }
    }

    function onMove(e) {
      const rect = hero.getBoundingClientRect();
      mouse.x = e.clientX - rect.left;
      mouse.y = e.clientY - rect.top;
      mouse.active = true;
    }
    function onLeave() {
      mouse.active = false;
    }

    hero.addEventListener("pointermove", onMove);
    hero.addEventListener("pointerleave", onLeave);
    fxUnbind = function () {
      hero.removeEventListener("pointermove", onMove);
      hero.removeEventListener("pointerleave", onLeave);
    };

    function tick() {
      if (myGen !== fxGen) return;
      ctx.clearRect(0, 0, W, H);

      for (let i = 0; i < stars.length; i++) {
        const s = stars[i];
        s.tw += s.tws;
        s.rot += s.tws * 0.15;

        if (mouse.active) {
          const dx = s.x - mouse.x;
          const dy = s.y - mouse.y;
          const dist = Math.sqrt(dx * dx + dy * dy) || 1;
          if (dist < 140) {
            const force = (1 - dist / 140) * 0.35;
            s.vx += (dx / dist) * force * 0.15;
            s.vy += (dy / dist) * force * 0.15;
          }
        }

        s.vx *= 0.985;
        s.vy *= 0.985;
        s.x += s.vx + Math.sin(s.tw) * s.drift;
        s.y += s.vy + Math.cos(s.tw * 0.85) * s.drift * 0.75;

        if (s.x < -8) s.x = W + 8;
        if (s.x > W + 8) s.x = -8;
        if (s.y < -8) s.y = H + 8;
        if (s.y > H + 8) s.y = -8;

        const twinkle = 0.45 + 0.55 * Math.abs(Math.sin(s.tw));
        drawStar(s.x, s.y, s.size * (0.75 + twinkle * 0.35), s.rot, s.a * twinkle, s.spikes);
      }

      fxRaf = requestAnimationFrame(tick);
    }

    fxResize = resize;
    resize();
    window.addEventListener("resize", fxResize);
    if (myGen === fxGen) fxRaf = requestAnimationFrame(tick);
  };

  const BRAZIL_ID = "076";

  const FLAGS = {
    br: '<svg class="ib2-flag__svg" viewBox="0 0 28 20" aria-hidden="true"><rect width="28" height="20" rx="2" fill="#009b3a"/><polygon points="14,2 26,10 14,18 2,10" fill="#fedf00"/><circle cx="14" cy="10" r="4.2" fill="#002776"/><path d="M10.2 9.2c1.6-1 3.4-1.2 5.6-.6" fill="none" stroke="#fff" stroke-width="0.7"/></svg>',
    us: '<svg class="ib2-flag__svg" viewBox="0 0 28 20" aria-hidden="true"><rect width="28" height="20" rx="2" fill="#bf0a30"/><rect y="1.5" width="28" height="1.7" fill="#fff"/><rect y="5" width="28" height="1.7" fill="#fff"/><rect y="8.5" width="28" height="1.7" fill="#fff"/><rect y="12" width="28" height="1.7" fill="#fff"/><rect y="15.5" width="28" height="1.7" fill="#fff"/><rect width="12" height="10.5" fill="#002868"/></svg>',
    pt: '<svg class="ib2-flag__svg" viewBox="0 0 28 20" aria-hidden="true"><rect width="11" height="20" rx="2" fill="#006600"/><rect x="11" width="17" height="20" fill="#ff0000"/><circle cx="11" cy="10" r="3.2" fill="#ffcc00"/><circle cx="11" cy="10" r="1.8" fill="#fff"/><circle cx="11" cy="10" r="1.1" fill="#ff0000"/></svg>',
    gb: '<svg class="ib2-flag__svg" viewBox="0 0 28 20" aria-hidden="true"><rect width="28" height="20" rx="2" fill="#012169"/><path d="M0 0l28 20M28 0L0 20" stroke="#fff" stroke-width="3"/><path d="M0 0l28 20M28 0L0 20" stroke="#c8102e" stroke-width="1.5"/><path d="M14 0v20M0 10h28" stroke="#fff" stroke-width="5"/><path d="M14 0v20M0 10h28" stroke="#c8102e" stroke-width="2.5"/></svg>',
    mx: '<svg class="ib2-flag__svg" viewBox="0 0 28 20" aria-hidden="true"><rect width="9.5" height="20" rx="2" fill="#006847"/><rect x="9.5" width="9" height="20" fill="#fff"/><rect x="18.5" width="9.5" height="20" fill="#ce1126"/><circle cx="14" cy="10" r="2" fill="#8b4513"/></svg>',
  };

  const MARKERS_FALLBACK = [
    { lat: -15.8, lon: -47.9, code: "br", label: "Brasil", focus: true },
    { lat: 40.7, lon: -74.0, code: "us", label: "EUA" },
    { lat: 19.4, lon: -99.1, code: "mx", label: "México" },
    { lat: 38.7, lon: -9.1, code: "pt", label: "Portugal" },
    { lat: 51.5, lon: -0.12, code: "gb", label: "UK" },
  ];

  function parseDelivery(root) {
    try {
      const raw = root.getAttribute("data-delivery");
      if (raw) return JSON.parse(raw);
    } catch (_) {}
    return { period_days: 7, total_pubs: 0, total_views: 0, regions: [] };
  }

  function formatViews(n) {
    const v = Number(n) || 0;
    if (v >= 1e6) return (v / 1e6).toFixed(1).replace(".0", "") + "M";
    if (v >= 1e3) return (v / 1e3).toFixed(1).replace(".0", "") + "k";
    return String(v);
  }

  function markerDefsFromDelivery(delivery) {
    const regions = (delivery && delivery.regions) || [];
    if (regions.length) {
      return regions.slice(0, 6).map(function (r, i) {
        const suffix = r.pubs ? " · " + r.pubs : "";
        return {
          lat: r.lat,
          lon: r.lon,
          code: r.flag || "",
          label: (r.label || r.code || "") + suffix,
          focus: i === 0,
          pubs: r.pubs || 0,
        };
      });
    }
    return MARKERS_FALLBACK;
  }

  function renderGlobeLegend(delivery) {
    const leg = document.getElementById("dash-globe-legend");
    if (!leg) return;
    const days = delivery.period_days || 7;
    if (!delivery.total_pubs) {
      leg.innerHTML =
        '<p class="ib2-globe-legend__empty">Sem publicações nos últimos ' +
        days +
        " dias — os pontos mostram de onde cada conta publica (geo do proxy).</p>";
      return;
    }
    let html =
      '<p class="ib2-globe-legend__title">Onde está saindo conteúdo · ' +
      days +
      "d · <strong>" +
      delivery.total_pubs +
      "</strong> posts";
    if (delivery.total_views > 0) {
      html += " · " + formatViews(delivery.total_views) + " views";
    }
    html += '</p><ul class="ib2-globe-legend__list">';
    const regions = delivery.regions || [];
    for (let i = 0; i < Math.min(5, regions.length); i++) {
      const r = regions[i];
      html +=
        "<li><span>" +
        (r.label || r.code) +
        "</span><strong>" +
        r.pubs +
        "</strong></li>";
    }
    html +=
      '</ul><p class="ib2-globe-legend__hint">Região da conta (proxy). Audiência real no app do Instagram.</p>';
    leg.innerHTML = html;
  }

  function stop() {
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    if (onResize) {
      window.removeEventListener("resize", onResize);
      onResize = null;
    }
    if (unbindPointer) {
      unbindPointer();
      unbindPointer = null;
    }
    stopHeroFx();
  }

  function project(lat, lon, yaw, tilt) {
    const x = Math.cos(lat) * Math.sin(lon + yaw);
    const y = Math.sin(lat);
    const z = Math.cos(lat) * Math.cos(lon + yaw);
    return {
      x: x,
      y: y * Math.cos(tilt) - z * Math.sin(tilt),
      z: y * Math.sin(tilt) + z * Math.cos(tilt),
    };
  }

  function pointInRing(lon, lat, ring) {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const xi = ring[i][0];
      const yi = ring[i][1];
      const xj = ring[j][0];
      const yj = ring[j][1];
      const intersect =
        yi > lat !== yj > lat &&
        lon < ((xj - xi) * (lat - yi)) / (yj - yi + 1e-12) + xi;
      if (intersect) inside = !inside;
    }
    return inside;
  }

  function pointInPolygon(lon, lat, rings) {
    if (!rings || !rings.length) return false;
    if (!pointInRing(lon, lat, rings[0])) return false;
    for (let h = 1; h < rings.length; h++) {
      if (pointInRing(lon, lat, rings[h])) return false;
    }
    return true;
  }

  function sampleLandDots(geo) {
    const dots = [];
    for (let fi = 0; fi < geo.features.length; fi++) {
      const f = geo.features[fi];
      const id = String(f.id || (f.properties && f.properties.id) || "");
      const isBr = id === BRAZIL_ID;
      const g = f.geometry;
      if (!g) continue;
      const polys =
        g.type === "Polygon"
          ? [g.coordinates]
          : g.type === "MultiPolygon"
            ? g.coordinates
            : [];

      for (let p = 0; p < polys.length; p++) {
        const rings = polys[p];
        const outer = rings[0];
        if (!outer || outer.length < 3) continue;

        let minLon = Infinity;
        let maxLon = -Infinity;
        let minLat = Infinity;
        let maxLat = -Infinity;
        for (let i = 0; i < outer.length; i++) {
          const lon = outer[i][0];
          const lat = outer[i][1];
          if (lon < minLon) minLon = lon;
          if (lon > maxLon) maxLon = lon;
          if (lat < minLat) minLat = lat;
          if (lat > maxLat) maxLat = lat;
        }

        // Borda densificada
        const edgeStep = isBr ? 2 : 4;
        for (let i = 0; i < outer.length - 1; i += edgeStep) {
          dots.push({
            lon: (outer[i][0] * Math.PI) / 180,
            lat: (outer[i][1] * Math.PI) / 180,
            br: isBr,
          });
        }

        // Interior em grade
        const spanLon = Math.max(0.4, maxLon - minLon);
        const spanLat = Math.max(0.4, maxLat - minLat);
        const step = isBr
          ? Math.max(0.35, Math.min(spanLon, spanLat) / 28)
          : Math.max(0.55, Math.min(spanLon, spanLat) / 16);

        for (let lat = minLat; lat <= maxLat; lat += step) {
          for (let lon = minLon; lon <= maxLon; lon += step) {
            // jitter leve pra não parecer grade rígida
            const jLon = lon + ((Math.sin(lat * 12.3 + lon) * 0.5 + 0.5) - 0.5) * step * 0.35;
            const jLat = lat + ((Math.cos(lon * 9.1 + lat) * 0.5 + 0.5) - 0.5) * step * 0.35;
            if (!pointInPolygon(jLon, jLat, rings)) continue;
            dots.push({
              lon: (jLon * Math.PI) / 180,
              lat: (jLat * Math.PI) / 180,
              br: isBr,
            });
          }
        }
      }
    }
    return dots;
  }

  async function loadLandDots() {
    if (landCache) return landCache;
    const res = await fetch("/static/world-countries.json");
    const geo = await res.json();
    landCache = sampleLandDots(geo);
    return landCache;
  }

  window.initDashGlobe = async function initDashGlobe() {
    stop();
    const myGen = ++initGen;
    const root = document.getElementById("dash-globe");
    const canvas = document.getElementById("dash-globe-canvas");
    const flagsEl = document.getElementById("dash-globe-flags");
    if (!root || !canvas || !flagsEl) return;

    const ctx = canvas.getContext("2d", { alpha: true });
    if (!ctx) return;

    flagsEl.innerHTML = "";
    root.title = "Arraste · hover gira · switch = sempre girando";
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const SPIN_KEY = "viralyze_globe_spin";

    let dragging = false;
    let dragMoved = false;
    let hovering = false;
    let locked = false;
    let alwaysSpin = false;
    let clickTimer = null;
    let lastX = 0;
    let lastY = 0;
    let velYaw = 0;
    let globeTilt = 0.32;
    let rot = 0.95;
    const TILT_MIN = -0.45;
    const TILT_MAX = 0.7;

    function setLocked(on) {
      locked = !!on;
      root.classList.toggle("is-spin-locked", locked);
    }

    function shouldSpin() {
      return !reduce && !dragging && (alwaysSpin || hovering || locked);
    }

    const spinToggle = document.getElementById("dash-globe-spin");
    try {
      alwaysSpin = localStorage.getItem(SPIN_KEY) === "1";
    } catch (_) {}
    if (spinToggle) {
      spinToggle.checked = alwaysSpin;
      spinToggle.onchange = function () {
        alwaysSpin = !!spinToggle.checked;
        try {
          localStorage.setItem(SPIN_KEY, alwaysSpin ? "1" : "0");
        } catch (_) {}
        if (alwaysSpin) setLocked(false);
      };
    }

    function pointerPos(e) {
      if (e.touches && e.touches[0]) {
        return { x: e.touches[0].clientX, y: e.touches[0].clientY };
      }
      return { x: e.clientX, y: e.clientY };
    }

    function onPointerDown(e) {
      const p = pointerPos(e);
      dragging = true;
      dragMoved = false;
      lastX = p.x;
      lastY = p.y;
      velYaw = 0;
      root.classList.add("is-dragging");
      e.preventDefault();
    }

    function onPointerMove(e) {
      if (!dragging) return;
      const p = pointerPos(e);
      const dx = p.x - lastX;
      const dy = p.y - lastY;
      if (Math.abs(dx) + Math.abs(dy) > 2) dragMoved = true;
      lastX = p.x;
      lastY = p.y;
      rot += dx * 0.0055;
      globeTilt = Math.max(TILT_MIN, Math.min(TILT_MAX, globeTilt + dy * 0.0035));
      velYaw = dx * 0.09;
      e.preventDefault();
    }

    function onPointerUp(e) {
      if (!dragging) return;
      dragging = false;
      root.classList.remove("is-dragging");
      if (!dragMoved && e && e.type === "mouseup") {
        if (clickTimer) {
          clearTimeout(clickTimer);
          clickTimer = null;
          setLocked(true);
        } else {
          clickTimer = setTimeout(function () {
            clickTimer = null;
            setLocked(false);
            velYaw = 0;
          }, 260);
        }
      }
    }

    function onTouchMove(e) {
      if (dragging) onPointerMove(e);
    }
    function onEnter() {
      hovering = true;
    }
    function onLeave() {
      hovering = false;
    }
    function preventDrag(e) {
      e.preventDefault();
    }
    function preventDbl(e) {
      e.preventDefault();
    }

    root.addEventListener("mousedown", onPointerDown);
    window.addEventListener("mousemove", onPointerMove);
    window.addEventListener("mouseup", onPointerUp);
    root.addEventListener("mouseenter", onEnter);
    root.addEventListener("mouseleave", onLeave);
    root.addEventListener("touchstart", onPointerDown, { passive: false });
    window.addEventListener("touchmove", onTouchMove, { passive: false });
    window.addEventListener("touchend", onPointerUp);
    root.addEventListener("dragstart", preventDrag);
    root.addEventListener("dblclick", preventDbl);

    unbindPointer = function () {
      root.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("mousemove", onPointerMove);
      window.removeEventListener("mouseup", onPointerUp);
      root.removeEventListener("mouseenter", onEnter);
      root.removeEventListener("mouseleave", onLeave);
      root.removeEventListener("touchstart", onPointerDown);
      window.removeEventListener("touchmove", onTouchMove);
      window.removeEventListener("touchend", onPointerUp);
      root.removeEventListener("dragstart", preventDrag);
      root.removeEventListener("dblclick", preventDbl);
      if (clickTimer) clearTimeout(clickTimer);
    };

    let land;
    try {
      land = await loadLandDots();
    } catch (err) {
      console.warn("globo: falha ao carregar pontos", err);
      return;
    }
    if (myGen !== initGen) return;

    flagsEl.innerHTML = "";
    const deliveryData = parseDelivery(root);
    const deliveryRegions = (deliveryData.regions || []).filter(function (r) {
      return (r.pubs || 0) > 0;
    });
    let maxDeliveryPubs = 1;
    for (let i = 0; i < deliveryRegions.length; i++) {
      maxDeliveryPubs = Math.max(maxDeliveryPubs, deliveryRegions[i].pubs || 0);
    }
    renderGlobeLegend(deliveryData);

    const markerDefs = markerDefsFromDelivery(deliveryData);
    const markers = markerDefs.map(function (m) {
      const el = document.createElement("div");
      el.className = "ib2-flag" + (m.focus ? " is-focus" : "");
      const flagSvg = m.code ? FLAGS[m.code] || "" : "";
      const codeFallback = m.code
        ? ""
        : '<span class="ib2-flag__code">' + (m.label || "").slice(0, 2) + "</span>";
      el.innerHTML =
        flagSvg +
        codeFallback +
        '<span class="ib2-flag__text">' +
        m.label +
        "</span>";
      flagsEl.appendChild(el);
      return {
        lat: (m.lat * Math.PI) / 180,
        lon: (m.lon * Math.PI) / 180,
        focus: !!m.focus,
        el: el,
      };
    });

    let W = 0;
    let H = 0;
    let R = 0;
    let last = performance.now();

    function resize() {
      const rect = root.getBoundingClientRect();
      const size = Math.max(300, Math.floor(Math.min(rect.width, rect.height, 640)));
      W = size;
      H = size;
      canvas.style.width = size + "px";
      canvas.style.height = size + "px";
      canvas.width = Math.floor(size * dpr);
      canvas.height = Math.floor(size * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      R = size * 0.48;
    }

    function draw(now) {
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;

      if (!dragging && !reduce) {
        if (shouldSpin()) {
          rot += dt * 0.085;
        } else if (Math.abs(velYaw) > 0.00015) {
          rot += velYaw * dt;
          velYaw *= Math.pow(0.05, dt);
          if (Math.abs(velYaw) < 0.00015) velYaw = 0;
        }
      }

      const cx = W * 0.5;
      // Esfera um pouco mais baixa no canvas → encosta na base do card
      const cy = H * 0.52;
      ctx.clearRect(0, 0, W, H);

      // Esfera mate — sem halo externo
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      const ball = ctx.createRadialGradient(
        cx - R * 0.32,
        cy - R * 0.38,
        R * 0.08,
        cx,
        cy,
        R
      );
      ball.addColorStop(0, "#18181b");
      ball.addColorStop(0.55, "#0a0a0c");
      ball.addColorStop(1, "#050506");
      ctx.fillStyle = ball;
      ctx.fill();

      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, R - 0.5, 0, Math.PI * 2);
      ctx.clip();

      // Grade lat/lon sutil (só face frontal)
      ctx.strokeStyle = "rgba(255,255,255,0.035)";
      ctx.lineWidth = 1;
      for (let i = -3; i <= 3; i++) {
        const lat = (i * 18 * Math.PI) / 180;
        ctx.beginPath();
        let started = false;
        for (let j = 0; j <= 64; j++) {
          const lon = (j / 64) * Math.PI * 2 - Math.PI;
          const pr = project(lat, lon, rot, globeTilt);
          if (pr.z < 0.18) {
            started = false;
            continue;
          }
          const px = cx + pr.x * R;
          const py = cy - pr.y * R;
          if (!started) {
            ctx.moveTo(px, py);
            started = true;
          } else ctx.lineTo(px, py);
        }
        ctx.stroke();
      }
      for (let i = 0; i < 12; i++) {
        const lon0 = (i / 12) * Math.PI * 2;
        ctx.beginPath();
        let started = false;
        for (let j = 0; j <= 48; j++) {
          const lat = ((j / 48) * 160 - 80) * (Math.PI / 180);
          const pr = project(lat, lon0, rot, globeTilt);
          if (pr.z < 0.18) {
            started = false;
            continue;
          }
          const px = cx + pr.x * R;
          const py = cy - pr.y * R;
          if (!started) {
            ctx.moveTo(px, py);
            started = true;
          } else ctx.lineTo(px, py);
        }
        ctx.stroke();
      }

      // Continentes pontilhados — fade forte no limbo (evita anel de pontos)
      for (let i = 0; i < land.length; i++) {
        const d = land[i];
        const pr = project(d.lat, d.lon, rot, globeTilt);
        if (pr.z < 0.14) continue;
        const radial = Math.sqrt(pr.x * pr.x + pr.y * pr.y);
        if (radial > 0.97) continue;
        const limb = Math.max(0, Math.min(1, (0.97 - radial) / 0.16));
        const depth = Math.min(1, pr.z);
        const fade = depth * limb;
        if (fade < 0.08) continue;
        const px = cx + pr.x * R;
        const py = cy - pr.y * R;
        const size = d.br ? 1.0 + depth * 0.4 : 0.55 + depth * 0.22;
        const a = (d.br ? 0.28 + depth * 0.5 : 0.05 + depth * 0.18) * limb;
        ctx.beginPath();
        ctx.fillStyle = d.br
          ? "rgba(255,255,255," + a.toFixed(3) + ")"
          : "rgba(150,150,155," + a.toFixed(3) + ")";
        ctx.arc(px, py, size, 0, Math.PI * 2);
        ctx.fill();
      }

      // Pulses — volume de publicação por região
      const pulseT = now * 0.0022;
      for (let di = 0; di < deliveryRegions.length; di++) {
        const r = deliveryRegions[di];
        const pr = project((r.lat * Math.PI) / 180, (r.lon * Math.PI) / 180, rot, globeTilt);
        if (pr.z < 0.16) continue;
        const px = cx + pr.x * R;
        const py = cy - pr.y * R;
        const w = (r.pubs || 0) / maxDeliveryPubs;
        const phase = pulseT + di * 0.65;
        for (let ring = 0; ring < 2; ring++) {
          const p = (phase + ring * 0.55) % 1;
          const rad = (5 + w * 18) * (0.35 + p * 0.95);
          const a = (1 - p) * 0.38 * w * Math.min(1, pr.z);
          ctx.beginPath();
          ctx.arc(px, py, rad, 0, Math.PI * 2);
          ctx.strokeStyle = "rgba(255,255,255," + a.toFixed(3) + ")";
          ctx.lineWidth = 1.1;
          ctx.stroke();
        }
        ctx.beginPath();
        ctx.fillStyle = "rgba(255,255,255," + (0.45 + w * 0.5).toFixed(3) + ")";
        ctx.arc(px, py, 2 + w * 3.2, 0, Math.PI * 2);
        ctx.fill();
      }

      if (!deliveryRegions.length) {
        const pin = project((-15.8 * Math.PI) / 180, (-47.9 * Math.PI) / 180, rot, globeTilt);
        if (pin.z > 0.18) {
          const px = cx + pin.x * R;
          const py = cy - pin.y * R;
          ctx.beginPath();
          ctx.fillStyle = "rgba(255,255,255,0.35)";
          ctx.arc(px, py, 2, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // Specular suave
      const shine = ctx.createRadialGradient(
        cx - R * 0.4,
        cy - R * 0.42,
        0,
        cx - R * 0.05,
        cy - R * 0.05,
        R * 0.9
      );
      shine.addColorStop(0, "rgba(255,255,255,0.08)");
      shine.addColorStop(0.35, "rgba(255,255,255,0.02)");
      shine.addColorStop(1, "rgba(0,0,0,0)");
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.fillStyle = shine;
      ctx.fill();

      // Vinheta no limbo — mata qualquer resto de anel
      const rim = ctx.createRadialGradient(cx, cy, R * 0.72, cx, cy, R);
      rim.addColorStop(0, "rgba(5,5,6,0)");
      rim.addColorStop(0.7, "rgba(5,5,6,0)");
      rim.addColorStop(1, "rgba(5,5,6,0.55)");
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.fillStyle = rim;
      ctx.fill();

      const shade = ctx.createLinearGradient(cx - R * 0.2, cy, cx + R, cy);
      shade.addColorStop(0, "rgba(0,0,0,0)");
      shade.addColorStop(0.55, "rgba(0,0,0,0)");
      shade.addColorStop(1, "rgba(0,0,0,0.22)");
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.fillStyle = shade;
      ctx.fill();
      ctx.restore();

      // Contorno: só uma linha fina (sem glow / sombra externa)
      ctx.beginPath();
      ctx.arc(cx, cy, R - 0.5, 0, Math.PI * 2);
      ctx.strokeStyle = "rgba(255,255,255,0.22)";
      ctx.lineWidth = 0.85;
      ctx.stroke();

      // Flags
      for (let i = 0; i < markers.length; i++) {
        const m = markers[i];
        const p = project(m.lat, m.lon, rot, globeTilt);
        if (p.z < (m.focus ? 0.1 : 0.35)) {
          m.el.style.opacity = "0";
          continue;
        }
        const px = cx + p.x * R;
        const py = cy - p.y * R;
        const sc = (m.focus ? 0.96 : 0.72) + p.z * 0.18;
        const baseOp = m.focus ? 0.55 + p.z * 0.45 : 0.18 + p.z * 0.28;
        m.el.style.opacity = String(baseOp);
        m.el.style.transform =
          "translate(" + px + "px," + py + "px) translate(-50%,-135%) scale(" + sc + ")";
        m.el.style.zIndex = String(100 + Math.floor(p.z * 100) + (m.focus ? 50 : 0));
      }

      raf = requestAnimationFrame(draw);
    }

    if (myGen !== initGen) return;
    onResize = resize;
    resize();
    window.addEventListener("resize", onResize);
    raf = requestAnimationFrame(draw);
    if (typeof window.initDashHeroFx === "function") window.initDashHeroFx();
  };
})();
