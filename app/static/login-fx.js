/* viralyze — estrela pontilhada (halftone) no centro */
(function () {
  const canvas = document.getElementById("auth-orbit");
  const dustCanvas = document.getElementById("auth-dust");
  const visual = document.querySelector(".auth-visual");
  const halo = document.getElementById("auth-halo");
  if (!canvas) return;

  const ctx = canvas.getContext("2d", { alpha: true });
  if (!ctx) return;
  canvas.dataset.fx = "1";

  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  /* login e cadastro: a estrela acompanha o tamanho do palco, sem o teto de 480px */
  const fluid = !!canvas.closest("[data-star-fluid]");
  const embed = visual && visual.classList.contains("auth-visual--embed");
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const mobile = window.matchMedia("(max-width: 900px)").matches;

  let W = 0;
  let H = 0;
  let t = 0;
  let last = performance.now();
  let dots = [];
  let starPath = null;

  let dustCtx = null;
  let dustW = 0;
  let dustH = 0;
  const stars = [];
  const mouse = { x: -9999, y: -9999, active: false };
  let dustUnbind = null;

  /** Estrela de 4 pontas com lados côncavos — proporção da referência */
  function buildStarPath(cx, cy, size) {
    const s = size;
    // pontas N/E/S/W; controle das curvas = “cintura” da estrela
    const tip = s * 0.48;
    const mid = s * 0.17;
    const path = new Path2D();
    path.moveTo(cx, cy - tip);
    path.bezierCurveTo(cx + mid * 0.35, cy - mid, cx + mid, cy - mid * 0.35, cx + tip, cy);
    path.bezierCurveTo(cx + mid, cy + mid * 0.35, cx + mid * 0.35, cy + mid, cx, cy + tip);
    path.bezierCurveTo(cx - mid * 0.35, cy + mid, cx - mid, cy + mid * 0.35, cx - tip, cy);
    path.bezierCurveTo(cx - mid, cy - mid * 0.35, cx - mid * 0.35, cy - mid, cx, cy - tip);
    path.closePath();
    return path;
  }

  function rebuildDots() {
    const cx = W * 0.5;
    const cy = H * 0.5;
    const size = Math.min(W, H) * 0.92;
    starPath = buildStarPath(cx, cy, size);

    /* no modo fluido, a malha cresce junto: mesmo desenho em qualquer tamanho */
    const k = fluid ? W / (mobile ? 280 : 480) : 1;
    const step = (embed ? (mobile ? 7.2 : 5.4) : (mobile ? 4.2 : 3.15)) * k;
    const hit = document.createElement("canvas").getContext("2d");
    dots = [];
    if (!hit) return;

    for (let y = cy - size * 0.5; y <= cy + size * 0.5; y += step) {
      for (let x = cx - size * 0.5; x <= cx + size * 0.5; x += step) {
        // offset hexagonal leve pra parecer malha impressa
        const ox = ((Math.floor(y / step) % 2) * step) * 0.5;
        const px = x + ox;
        const py = y;
        if (!hit.isPointInPath(starPath, px, py)) continue;

        // luz vinda do alto-esquerda (como na arte)
        const nx = (px - cx) / (size * 0.5);
        const ny = (py - cy) / (size * 0.5);
        const lit = Math.max(0, (-nx * 0.55 - ny * 0.75 + 0.35));
        const edge =
          1 -
          Math.min(
            1,
            Math.hypot(nx, ny) * 0.55 +
              Math.abs(Math.abs(nx) - Math.abs(ny)) * 0.15
          );

        dots.push({
          x: px,
          y: py,
          base: 0.22 + lit * 0.55 + edge * 0.2,
          r: (0.75 + lit * 0.85) * k,
          phase: (px * 0.07 + py * 0.05) % (Math.PI * 2),
        });
      }
    }
  }

  function spawnStar() {
    // Preferir áreas pretas (fora do centro da estrela grande)
    const edge = Math.random() > 0.35;
    let x = Math.random() * dustW;
    let y = Math.random() * dustH;
    if (edge) {
      const side = Math.floor(Math.random() * 4);
      if (side === 0) {
        x = Math.random() * dustW;
        y = Math.random() * dustH * 0.22;
      } else if (side === 1) {
        x = Math.random() * dustW;
        y = dustH * (0.72 + Math.random() * 0.28);
      } else if (side === 2) {
        x = Math.random() * dustW * 0.22;
        y = Math.random() * dustH;
      } else {
        x = dustW * (0.78 + Math.random() * 0.22);
        y = Math.random() * dustH;
      }
    }
    return {
      x,
      y,
      vx: (Math.random() - 0.5) * 0.22,
      vy: (Math.random() - 0.5) * 0.22,
      size: 0.35 + Math.random() * 0.9,
      a: 0.2 + Math.random() * 0.45,
      tw: Math.random() * Math.PI * 2,
      tws: 0.02 + Math.random() * 0.04,
      rot: Math.random() * Math.PI,
      spikes: Math.random() > 0.58 ? 4 : 0,
      drift: 0.08 + Math.random() * 0.18,
    };
  }

  function drawMiniStar(x, y, size, rot, alpha, spikes) {
    if (!dustCtx) return;
    dustCtx.save();
    dustCtx.translate(x, y);
    dustCtx.rotate(rot);
    dustCtx.globalAlpha = alpha;
    if (spikes) {
      dustCtx.beginPath();
      for (let i = 0; i < 8; i++) {
        const ang = (i * Math.PI) / 4;
        const r = i % 2 === 0 ? size : size * 0.28;
        const px = Math.cos(ang) * r;
        const py = Math.sin(ang) * r;
        if (i === 0) dustCtx.moveTo(px, py);
        else dustCtx.lineTo(px, py);
      }
      dustCtx.closePath();
      dustCtx.fillStyle = "#fff";
      dustCtx.fill();
    } else {
      const g = dustCtx.createRadialGradient(0, 0, 0, 0, 0, size * 2.2);
      g.addColorStop(0, "rgba(255,255,255,1)");
      g.addColorStop(0.35, "rgba(255,255,255,0.55)");
      g.addColorStop(1, "rgba(255,255,255,0)");
      dustCtx.beginPath();
      dustCtx.fillStyle = g;
      dustCtx.arc(0, 0, size * 2.2, 0, Math.PI * 2);
      dustCtx.fill();
      dustCtx.beginPath();
      dustCtx.fillStyle = "#fff";
      dustCtx.arc(0, 0, Math.max(0.45, size * 0.35), 0, Math.PI * 2);
      dustCtx.fill();
    }
    dustCtx.restore();
  }

  function initDust() {
    if (!dustCanvas || embed || (reduce && !fluid)) return;
    dustCtx = dustCanvas.getContext("2d", { alpha: true });
    if (!dustCtx || !visual) return;
    const rect = visual.getBoundingClientRect();
    dustW = Math.max(320, Math.floor(rect.width));
    dustH = Math.max(320, Math.floor(rect.height));
    dustCanvas.width = Math.floor(dustW * dpr);
    dustCanvas.height = Math.floor(dustH * dpr);
    dustCanvas.style.width = dustW + "px";
    dustCanvas.style.height = dustH + "px";
    dustCtx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const n = mobile ? 55 : 100;
    if (!stars.length) {
      for (let i = 0; i < n; i++) stars.push(spawnStar());
    } else {
      while (stars.length < n) stars.push(spawnStar());
      stars.length = n;
    }

    if (!dustUnbind) {
      const onMove = (e) => {
        const r = visual.getBoundingClientRect();
        mouse.x = e.clientX - r.left;
        mouse.y = e.clientY - r.top;
        mouse.active = true;
      };
      const onLeave = () => {
        mouse.active = false;
      };
      visual.addEventListener("pointermove", onMove);
      visual.addEventListener("pointerleave", onLeave);
      dustUnbind = () => {
        visual.removeEventListener("pointermove", onMove);
        visual.removeEventListener("pointerleave", onLeave);
      };
    }
  }

  function resize() {
    const stage = canvas.parentElement;
    const width = stage ? stage.clientWidth : 480;
    const css = fluid ? Math.max(120, width) : Math.max(240, Math.min(width, 480));
    W = css;
    H = css;
    canvas.style.width = css + "px";
    canvas.style.height = css + "px";
    canvas.width = Math.floor(css * dpr);
    canvas.height = Math.floor(css * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    rebuildDots();
    initDust();
    if (reduce && fluid) drawDust(0); // poeira parada
  }

  /* f = quadros de 60 Hz decorridos: mesma velocidade em 60, 120 e 144 Hz */
  function drawDust(f) {
    if (!dustCtx || !stars.length) return;
    dustCtx.clearRect(0, 0, dustW, dustH);
    for (let i = 0; i < stars.length; i++) {
      const s = stars[i];
      s.tw += s.tws * f;
      s.rot += s.tws * 0.15 * f;

      if (mouse.active) {
        const dx = s.x - mouse.x;
        const dy = s.y - mouse.y;
        const dist = Math.sqrt(dx * dx + dy * dy) || 1;
        if (dist < 140) {
          const force = (1 - dist / 140) * 0.35;
          s.vx += (dx / dist) * force * 0.15 * f;
          s.vy += (dy / dist) * force * 0.15 * f;
        }
      }

      const damp = Math.pow(0.985, f);
      s.vx *= damp;
      s.vy *= damp;
      s.x += (s.vx + Math.sin(s.tw) * s.drift) * f;
      s.y += (s.vy + Math.cos(s.tw * 0.85) * s.drift * 0.75) * f;

      if (s.x < -8) s.x = dustW + 8;
      if (s.x > dustW + 8) s.x = -8;
      if (s.y < -8) s.y = dustH + 8;
      if (s.y > dustH + 8) s.y = -8;

      const twinkle = 0.45 + 0.55 * Math.abs(Math.sin(s.tw));
      drawMiniStar(
        s.x,
        s.y,
        s.size * (0.75 + twinkle * 0.35),
        s.rot,
        s.a * twinkle,
        s.spikes
      );
    }
  }

  function draw(now) {
    if (!canvas.isConnected) return;
    const dt = Math.min(0.05, (now - last) / 1000);
    last = now;
    if (!reduce && !embed) t += dt;

    const pulse = reduce ? 1 : 0.92 + 0.08 * Math.sin(t * 0.65);
    if (halo) halo.style.opacity = String(0.7 + pulse * 0.3);

    ctx.clearRect(0, 0, W, H);

    const cx = W * 0.5;
    const cy = H * 0.5;
    const g = ctx.createRadialGradient(cx, cy, 4, cx, cy, W * 0.48);
    g.addColorStop(0, "rgba(255,255,255," + 0.1 * pulse + ")");
    g.addColorStop(0.45, "rgba(255,255,255," + 0.03 * pulse + ")");
    g.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);

    for (let i = 0; i < dots.length; i++) {
      const d = dots[i];
      const shimmer = reduce
        ? 1
        : 0.88 + 0.12 * Math.sin(t * 1.1 + d.phase);
      const a = Math.min(1, d.base * pulse * shimmer);
      ctx.beginPath();
      ctx.fillStyle = "rgba(255,255,255," + a + ")";
      ctx.arc(d.x, d.y, d.r, 0, Math.PI * 2);
      ctx.fill();
    }

    if (!reduce && !embed) drawDust(dt * 60);
    if (!embed) requestAnimationFrame(draw);
  }

  resize();
  window.addEventListener("resize", resize);
  requestAnimationFrame(draw);
})();
