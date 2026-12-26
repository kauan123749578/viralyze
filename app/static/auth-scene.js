/* Login e cadastro — ícones em órbita inclinada, atrás e na frente da estrela. */
(function () {
  const stage = document.getElementById("as-stage");
  if (!stage) return;
  const badges = Array.from(stage.querySelectorAll(".as-badge"));
  const compact = window.matchMedia("(max-width: 900px)");
  const SPEED = 0.22; // rad/s
  const STEP = (Math.PI * 2) / badges.length;

  let radius = 0;
  let angle = 0;
  let last = 0;
  let frame = 0;

  function place() {
    const tilt = compact.matches ? 0.4 : 0.34;
    badges.forEach(function (badge, i) {
      const a = angle + i * STEP;
      const depth = (Math.sin(a) + 1) / 2; // 0 = fundo, 1 = frente
      const x = Math.cos(a) * radius;
      const y = Math.sin(a) * radius * tilt;
      badge.style.transform =
        "translate(-50%, -50%) translate3d(" + x.toFixed(2) + "px," + y.toFixed(2) + "px,0) scale(" + (0.72 + 0.28 * depth).toFixed(3) + ")";
      badge.style.opacity = (0.3 + 0.6 * depth).toFixed(3);
      badge.style.zIndex = Math.sin(a) < 0 ? "2" : "6";
    });
  }

  function measure() {
    /* no celular o ícone não pode passar da borda da tela */
    const area = stage.parentElement;
    radius = Math.min(stage.clientWidth / 2, (area.clientWidth - badges[0].offsetWidth) / 2);
    place();
  }

  function tick(now) {
    const dt = last ? Math.min((now - last) / 1000, 0.05) : 0;
    last = now;
    angle = (angle + SPEED * dt) % (Math.PI * 2);
    place();
    frame = requestAnimationFrame(tick);
  }

  /* Gira também com "reduzir movimento" ligado (decisão do produto); só a aba oculta pausa. */
  function sync() {
    cancelAnimationFrame(frame);
    last = 0;
    if (!document.hidden) frame = requestAnimationFrame(tick);
  }

  new ResizeObserver(measure).observe(stage);
  document.addEventListener("visibilitychange", sync);
  measure();
  sync();
})();
