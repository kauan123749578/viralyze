export function mountNewAutomation(root) {
  if (root.dataset.previewBound) return;
  root.dataset.previewBound = "1";
  const form = root.querySelector("form");
  const type = root.querySelector("#content-type");
  const video = root.querySelector("[data-na-video]");
  const image = root.querySelector("[data-na-image]");
  const overlay = root.querySelector("[data-na-overlay]");
  const opacity = root.querySelector("#camouflage-opacity");
  const cover = root.querySelector("#thumb-input");
  const media = root.querySelector("#video-input");
  const camouflage = root.querySelector("#camouflage-cover-input");
  const enabled = root.querySelector("#camouflage-enabled");
  const lifecycle = new AbortController();
  const { signal } = lifecycle;
  const listen = (target, event, handler) => target.addEventListener(event, handler, { signal });
  const files = new Map();

  function source(el, file, attribute = "src") {
    const previous = files.get(attribute === "poster" ? "poster" : el);
    if (previous?.file === file || (!previous && !file)) return;
    if (previous) URL.revokeObjectURL(previous.url);
    const key = attribute === "poster" ? "poster" : el;
    files.delete(key);
    if (!file) {
      if (el === video && attribute === "src") video.pause();
      el.removeAttribute(attribute);
      if (el === video && attribute === "src") video.load();
      return;
    }
    const url = URL.createObjectURL(file);
    files.set(key, { file, url });
    el.setAttribute(attribute, url);
  }

  function sync() {
    const isReel = type.value === "reel";
    const mode = form.querySelector('input[name="schedule_mode"]:checked')?.value;
    const first = media.files[0];
    const thumb = isReel ? cover.files[0] : null;
    const isVideo = first && (first.type.startsWith("video/") || /\.(mp4|mov|webm|m4v|mkv)$/i.test(first.name));
    const showOverlay = isReel && enabled.checked && Boolean(camouflage.files[0]);
    root.querySelector("#camouflage-options").hidden = !enabled.checked;
    root.querySelector("#camouflage-cover-label").textContent = camouflage.files[0]?.name || "Escolha a imagem que vai por cima de cada Reel";
    root.querySelector("#camouflage-opacity-val").textContent = `${opacity.value}%`;
    overlay.style.opacity = String(Number(opacity.value) / 100);
    source(video, isVideo ? first : null);
    source(video, thumb, "poster");
    const still = !isVideo && (first || thumb);
    source(image, still);
    source(overlay, showOverlay ? camouflage.files[0] : null);
    video.hidden = !isVideo;
    image.hidden = !still;
    overlay.hidden = !showOverlay;
    root.querySelector("[data-na-placeholder]").hidden = Boolean(isVideo || still || showOverlay);
    root.querySelector("#na-preview-title").textContent = isReel ? "Preview do Reel (9:16)" : "Prévia da publicação (9:16)";
    const caption = root.querySelector("[data-na-caption]");
    caption.textContent = type.value === "story" ? "" : form.elements.caption.value;
    caption.hidden = !caption.textContent.trim();
    root.querySelector("[data-na-type]").textContent = type.selectedOptions[0].textContent;
    root.querySelector("[data-na-frequency]").textContent = mode === "calendar" ? "Calendário BRT" : mode === "now" ? "Postar agora" : `A cada ${form.elements.interval_minutes.value} min`;
    const stagger = form.elements.stagger_enabled;
    const jitter = form.elements.jitter_enabled;
    const timing = [
      mode === "recurring" && stagger.checked && `+${form.elements.stagger_min_minutes.value}–${form.elements.stagger_max_minutes.value} min`,
      mode === "recurring" && jitter.checked && `±${form.elements.jitter_minutes.value} min`,
    ].filter(Boolean);
    root.querySelector("[data-na-rules]").textContent = timing.length ? `Ativo (${timing.join(", ")})` : "—";
    const loops = Number(form.elements.loop_max.value);
    root.querySelector("[data-na-loop]").textContent =
      form.elements.loop_enabled.checked && !root.querySelector("#loop-fieldset").style.display.includes("none")
        ? (loops ? `${loops} reinícios` : "Infinito") : "Desligado";
    root.querySelector("[data-na-reel-link]").hidden = !isReel;
    root.querySelector("[data-na-rules-link]").hidden = mode !== "recurring";
  }

  listen(root, "change", sync);
  listen(root, "input", event => {
    if (event.target.type !== "file") sync();
  });
  listen(document, "automation-media-changed", sync);
  listen(root, "click", event => {
    const link = event.target.closest(".na-nav a");
    const section = link && root.querySelector(link.hash);
    if (!section) return;
    event.preventDefault();
    section.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth", block: "start" });
  });
  listen(document, "ib:page", () => {
    if (root.isConnected) return;
    lifecycle.abort();
    video.pause();
    video.removeAttribute("src");
    video.load();
    files.forEach(({ url }) => URL.revokeObjectURL(url));
  });
  sync();
}
