(function () {
  function mountNewAutomation(root) {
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
    const nav = root.querySelector(".na-nav");
    const tabs = [...nav.querySelectorAll("a")];
    let active = tabs[0];
    let firstInvalid = null;
    const panel = (tab) => root.querySelector(tab.hash);
    nav.setAttribute("role", "tablist");
    tabs.forEach((tab) => {
      tab.id = "tab-" + tab.hash.slice(1);
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-controls", panel(tab).id);
      panel(tab).setAttribute("role", "tabpanel");
      panel(tab).setAttribute("aria-labelledby", tab.id);
    });

    function activate(tab, focus = false) {
      active = tab;
      for (const item of tabs) {
        const selected = item === tab;
        item.tabIndex = selected ? 0 : -1;
        item.setAttribute("aria-selected", String(selected));
        panel(item).hidden = !selected;
      }
      if (focus) tab.focus({ preventScroll: true });
    }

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
        stagger.checked && `+${form.elements.stagger_min_minutes.value}–${form.elements.stagger_max_minutes.value} min`,
        mode === "recurring" && jitter.checked && `±${form.elements.jitter_minutes.value} min`,
      ].filter(Boolean);
      root.querySelector("[data-na-rules]").textContent = timing.length ? `Ativo (${timing.join(", ")})` : "—";
      const loops = Number(form.elements.loop_max.value);
      root.querySelector("[data-na-loop]").textContent =
        form.elements.loop_enabled.checked && !root.querySelector("#loop-fieldset").style.display.includes("none")
          ? (loops ? `${loops} reinícios` : "Infinito") : "Desligado";
      root.querySelector("[data-na-reel-link]").hidden = !isReel;
      if (active.hidden) activate(tabs[0]);
      const note = root.querySelector("[data-na-interval-note]");
      note.hidden = mode === "recurring";
      note.textContent = mode === "calendar"
        ? "No calendário, os horários marcados são fixos. Variação de horário e descanso após lote valem no modo por intervalo."
        : "Variação de horário e descanso após lote valem no modo por intervalo.";
    }

    listen(root, "change", (event) => {
      if (event.target === camouflage && camouflage.files[0]) enabled.checked = true;
      sync();
    });
    listen(root, "input", event => {
      if (event.target.type !== "file") sync();
    });
    listen(document, "automation-media-changed", sync);
    listen(nav, "click", event => {
      const link = event.target.closest("a");
      if (!tabs.includes(link)) return;
      event.preventDefault();
      activate(link);
    });
    listen(nav, "keydown", (event) => {
      const visible = tabs.filter((tab) => !tab.hidden);
      const index = visible.indexOf(active);
      const offset = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
      const next = offset ? visible[(index + offset + visible.length) % visible.length]
        : event.key === "Home" ? visible[0] : event.key === "End" ? visible.at(-1) : null;
      if (!next) return;
      event.preventDefault();
      activate(next, true);
    });
    form.addEventListener("invalid", (event) => {
      const tab = tabs.find((item) => !item.hidden && panel(item).contains(event.target));
      if (tab && !firstInvalid) {
        firstInvalid = event.target;
        activate(tab);
        if (event.target.closest("details")) event.target.closest("details").open = true;
        queueMicrotask(() => { firstInvalid = null; });
      }
    }, { signal, capture: true });
    root.addEventListener("submit", () => {
      if (!media.files.length) activate(tabs.find((tab) => tab.hash === "#na-media"));
      else if (type.value === "reel" && enabled.checked && !camouflage.files.length) {
        activate(tabs.find((tab) => tab.hash === "#camouflage-wrap"));
      }
    }, { signal, capture: true });
    listen(document, "ib:page", () => {
      if (root.isConnected) return;
      lifecycle.abort();
      video.pause();
      video.removeAttribute("src");
      video.load();
      files.forEach(({ url }) => URL.revokeObjectURL(url));
    });
    activate(tabs[0]);
    sync();
  }

  function boot() {
    const root = document.querySelector(".new-auto");
    if (root) mountNewAutomation(root);
  }
  document.addEventListener("ib:page", boot);
  boot();
})();
