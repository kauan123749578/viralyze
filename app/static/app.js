(function () {
  "use strict";

  (function syncAppVersion() {
    try {
      const meta = document.querySelector('meta[name="ib-app-v"]');
      const v = meta?.content || "";
      if (!v) return;
      const key = "ib_app_v";
      const prev = sessionStorage.getItem(key);
      if (prev && prev !== v) {
        sessionStorage.setItem(key, v);
        window.location.reload();
        return;
      }
      sessionStorage.setItem(key, v);
    } catch (_) {
      /* ignore */
    }
  })();

  function csrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && meta.content) return meta.content;
    const hidden = document.querySelector('input[name="csrf_token"]');
    return hidden && hidden.value ? hidden.value : "";
  }

  function ensureCsrfOnForm(form) {
    if (!form || form.method.toLowerCase() === "get") return;
    const token = csrfToken();
    if (!token) return;
    let input = form.querySelector('input[name="csrf_token"]');
    if (!input) {
      input = document.createElement("input");
      input.type = "hidden";
      input.name = "csrf_token";
      form.appendChild(input);
    }
    input.value = token;
  }

  const _fetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    init = init ? { ...init } : {};
    const method = (init.method || "GET").toUpperCase();
    if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
      const headers = new Headers(init.headers || {});
      const token = csrfToken();
      if (token && !headers.has("X-CSRF-Token")) {
        headers.set("X-CSRF-Token", token);
      }
      init.headers = headers;
      if (init.body instanceof FormData && token && !init.body.has("csrf_token")) {
        init.body.append("csrf_token", token);
      }
    }
    return _fetch(input, init);
  };

  document.addEventListener(
    "submit",
    (ev) => {
      const form = ev.target;
      if (!form || form.tagName !== "FORM") return;
      ensureCsrfOnForm(form);

      // Multipart com arquivo: submit nativo NÃO manda X-CSRF-Token.
      // Se o middleware tentar request.form() pra ler o token, o body
      // some no endpoint. Converte pra fetch (header injetado no wrapper).
      // #automation-form: Reels/Story/Foto tratam no initAutomationForm.
      // #profile-edit-form: tratado em initProfileEditForm (loading + HTML).
      // [data-playlist-upload-form]: tratado em initAutomationPlaylistUploads.
      if (form.id === "automation-form") return;
      if (form.id === "profile-edit-form") return;
      if (form.hasAttribute("data-playlist-upload-form")) return;
      if (form.dataset.nativeSubmit === "1") return;
      if (ev.defaultPrevented) return;
      const method = (form.getAttribute("method") || "get").toLowerCase();
      if (method === "get" || method === "") return;
      if (!form.querySelector('input[type="file"]')) return;

      ev.preventDefault();
      const action = form.getAttribute("action") || window.location.href;
      const btn = form.querySelector('[type="submit"], button:not([type="button"])');
      if (btn) btn.disabled = true;
      fetch(action, {
        method: method.toUpperCase(),
        body: new FormData(form),
        credentials: "same-origin",
        redirect: "follow",
        headers: { "X-Requested-With": "fetch" },
      })
        .then(async (res) => {
          const ctype = (res.headers.get("content-type") || "").toLowerCase();
          if (ctype.includes("text/html")) {
            const html = await res.text();
            document.open();
            document.write(html);
            document.close();
            return;
          }
          if (res.redirected || res.ok) {
            window.location.href = res.url;
            return;
          }
          let msg = "Falha no envio.";
          try {
            const payload = await res.json();
            if (typeof payload.detail === "string" && payload.detail) msg = payload.detail;
            else if (typeof payload.error === "string" && payload.error) msg = payload.error;
            else if (Array.isArray(payload.detail) && payload.detail[0]?.msg) {
              msg = payload.detail[0].msg;
            }
          } catch (_) {}
          throw new Error(msg);
        })
        .catch((err) => {
          alert(err?.message || "Falha no envio. Recarregue a página e tente de novo.");
          if (btn) btn.disabled = false;
        });
    },
    true
  );

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("form").forEach(ensureCsrfOnForm);
  });

  const appContent = document.getElementById("app-content");
  const drawer = document.getElementById("mobile-drawer");
  const drawerOpen = document.getElementById("drawer-open");
  const drawerBackdrop = document.getElementById("drawer-backdrop");
  const sidebar = document.getElementById("sidebar");
  const sidebarPinBtn = document.getElementById("sidebar-pin-btn");
  const SIDEBAR_PIN_KEY = "viralyze_sidebar_pinned";
  let notifPollTimer = null;

  const appShell = document.querySelector(".app");
  const mainWrap = appShell?.querySelector(".main-wrap");
  const sidebarMotion = window.matchMedia("(min-width: 769px) and (prefers-reduced-motion: no-preference)");
  let sidebarCloseTimer = 0;
  let sidebarLayoutAnimation = null;

  function syncSidebarExpanded(animate = false) {
    if (!sidebar || !appShell) return;
    const pinned = sidebar.classList.contains("is-pinned");
    const open = pinned || sidebar.classList.contains("is-open");
    const changed = appShell.classList.contains("sidebar-expanded") !== open;
    const from = animate && changed && sidebarMotion.matches && mainWrap?.animate
      ? mainWrap.getBoundingClientRect() : null;
    if (changed) {
      sidebarLayoutAnimation?.cancel();
      sidebarLayoutAnimation = null;
    }
    appShell.classList.toggle("sidebar-expanded", open);
    appShell.classList.toggle("sidebar-pinned", pinned);
    if (!from) return;
    // O layout final é calculado uma vez. A transição usa só a composição.
    const to = mainWrap.getBoundingClientRect();
    if (!to.width || !from.width) return;
    sidebarLayoutAnimation = mainWrap.animate([
      { transform: `translateX(${from.left - to.left}px) scaleX(${from.width / to.width})` },
      { transform: "none" },
    ], { duration: 180, easing: "cubic-bezier(0.2, 0.7, 0.3, 1)" });
  }

  function applySidebarPin(pinned, animate = false) {
    if (!sidebar) return;
    sidebar.classList.toggle("is-pinned", pinned);
    if (pinned) sidebar.classList.add("is-open");
    else if (!sidebar.matches(":hover")) sidebar.classList.remove("is-open");
    syncSidebarExpanded(animate);
    if (!sidebarPinBtn) return;
    sidebarPinBtn.classList.toggle("is-active", pinned);
    sidebarPinBtn.setAttribute("aria-pressed", pinned ? "true" : "false");
    sidebarPinBtn.title = pinned ? "Desafixar sidebar" : "Fixar sidebar";
    const label = sidebarPinBtn.querySelector(".sidebar-pin-label");
    if (label) label.textContent = pinned ? "Desafixar sidebar" : "Fixar sidebar";
    const icon = sidebarPinBtn.querySelector("[data-lucide]");
    if (icon) {
      icon.setAttribute("data-lucide", pinned ? "panel-left-close" : "panel-left");
      try {
        if (window.lucide) lucide.createIcons({ nodes: [sidebarPinBtn] });
      } catch (_) {}
    }
  }

  try {
    applySidebarPin(localStorage.getItem(SIDEBAR_PIN_KEY) === "1");
  } catch (_) {
    applySidebarPin(false);
  }

  // O painel muda de largura uma vez por abertura ou fechamento.
  if (sidebar && window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
    sidebar.addEventListener("mouseenter", () => {
      if (sidebarCloseTimer) {
        clearTimeout(sidebarCloseTimer);
        sidebarCloseTimer = 0;
      }
      if (sidebar.classList.contains("is-open")) return;
      pauseIb2CardBeams(220);
      sidebar.classList.add("is-open");
      syncSidebarExpanded(true);
    });
    sidebar.addEventListener("mouseleave", () => {
      if (sidebar.classList.contains("is-pinned")) return;
      sidebarCloseTimer = window.setTimeout(() => {
        sidebarCloseTimer = 0;
        if (sidebar.classList.contains("is-pinned")) return;
        pauseIb2CardBeams(220);
        sidebar.classList.remove("is-open");
        syncSidebarExpanded(true);
      }, 60);
    });
  }

  sidebarPinBtn?.addEventListener("click", () => {
    const next = !sidebar?.classList.contains("is-pinned");
    try { localStorage.setItem(SIDEBAR_PIN_KEY, next ? "1" : "0"); } catch (_) {}
    applySidebarPin(next, true);
  });

  function closeDrawer() { drawer?.classList.remove("open"); }

  function refreshCurrentScreen() {
    const drawerBtn = document.getElementById("drawer-refresh-btn");
    drawerBtn?.classList.add("is-spinning");
    // Hard reload para pegar KPIs / logs / status atualizados do servidor.
    window.location.reload();
  }

  document.getElementById("drawer-refresh-btn")?.addEventListener("click", () => {
    closeDrawer();
    refreshCurrentScreen();
  });

  (function bindPullToRefresh() {
    const scroller = document.getElementById("app-content");
    if (!scroller) return;
    const mobile = window.matchMedia("(max-width: 768px)");
    let startY = 0;
    let startX = 0;
    let pulling = false;
    let armed = false;
    const threshold = 72;
    let hint = document.getElementById("pull-refresh");
    if (!hint) {
      hint = document.createElement("div");
      hint.id = "pull-refresh";
      hint.className = "pull-refresh";
      hint.setAttribute("aria-hidden", "true");
      hint.textContent = "Puxe para atualizar";
      document.body.appendChild(hint);
    }
    function hide() {
      hint.classList.remove("is-visible", "is-armed");
      hint.style.transform = "";
    }
    function show(dy) {
      const dist = Math.max(0, Math.min(dy, 96));
      hint.style.transform = "translate(-50%, " + dist + "px)";
      hint.classList.add("is-visible");
      hint.classList.toggle("is-armed", dy >= threshold);
      hint.textContent = dy >= threshold ? "Solte para atualizar" : "Puxe para atualizar";
    }
    scroller.addEventListener("touchstart", (e) => {
      if (!mobile.matches || e.touches.length !== 1) return;
      if (document.querySelector(".mobile-drawer.open")) return;
      startY = e.touches[0].clientY;
      startX = e.touches[0].clientX;
      pulling = scroller.scrollTop <= 0;
      armed = false;
    }, { passive: true });
    scroller.addEventListener("touchmove", (e) => {
      if (!pulling || !e.touches.length) return;
      const dy = e.touches[0].clientY - startY;
      const dx = e.touches[0].clientX - startX;
      if (Math.abs(dx) > Math.abs(dy) && Math.abs(dx) > 10) {
        pulling = false;
        hide();
        return;
      }
      if (dy <= 0 || scroller.scrollTop > 0) {
        pulling = false;
        hide();
        return;
      }
      if (dy > 8) e.preventDefault();
      armed = dy >= threshold;
      show(dy);
    }, { passive: false });
    function finish() {
      if (pulling && armed) {
        hint.textContent = "Atualizando…";
        hint.classList.add("is-visible", "is-armed");
        window.location.reload();
        return;
      }
      pulling = false;
      armed = false;
      hide();
    }
    scroller.addEventListener("touchend", finish);
    scroller.addEventListener("touchcancel", finish);
  })();

  drawerOpen?.addEventListener("click", () => drawer?.classList.add("open"));
  drawerBackdrop?.addEventListener("click", closeDrawer);
  document.getElementById("drawer-close")?.addEventListener("click", closeDrawer);

  document.getElementById("mobile-menu-btn")?.addEventListener("click", () => {
    sidebar?.classList.toggle("mobile-open");
  }, true);

  function setActiveNav(path) {
    const els = Array.from(document.querySelectorAll("[data-nav]"));
    const hrefOf = (el) => el.getAttribute("data-nav") || el.getAttribute("href");
    // Se houver match exato, só ele fica ativo (evita /accounts acender junto de /accounts/connected)
    const hasExact = els.some((el) => hrefOf(el) === path);
    els.forEach((el) => {
      const href = hrefOf(el);
      const isActive = hasExact
        ? path === href
        : path === href || (href !== "/" && path.startsWith(href));
      el.classList.toggle("active", isActive);
      if (el.closest("#sidebar nav")) {
        if (isActive) el.setAttribute("aria-current", "page");
        else el.removeAttribute("aria-current");
      }
    });
  }
  setActiveNav(window.location.pathname);

  let navAbort = null;
  let navInFlight = null;

  function syncTopbarFromPartial(doc) {
    const pairs = [
      [".topbar-left", ".topbar-left"],
      [".topbar-center", ".topbar-center"],
    ];
    pairs.forEach(([sel]) => {
      const remote = doc.querySelector(sel);
      const local = document.querySelector(sel);
      if (remote && local) local.innerHTML = remote.innerHTML;
    });
    const remoteTitle = doc.querySelector("title")?.textContent?.trim();
    if (remoteTitle) document.title = remoteTitle;
  }

  function stylesheetHref(link) {
    return link.getAttribute("href") || "";
  }

  function waitForStylesheet(link) {
    try {
      if (link.sheet) return Promise.resolve();
    } catch (_) {}
    return new Promise((resolve) => {
      let settled = false;
      const done = () => {
        if (settled) return;
        settled = true;
        resolve();
      };
      link.addEventListener("load", done, { once: true });
      link.addEventListener("error", done, { once: true });
      window.setTimeout(done, 2500);
    });
  }

  function ensureStylesFromPartial(doc) {
    const pending = [];
    doc.querySelectorAll("head link[rel='stylesheet']").forEach((link) => {
      const href = stylesheetHref(link);
      if (!href) return;
      const exists = [...document.querySelectorAll("head link[rel='stylesheet']")].some(
        (item) => stylesheetHref(item) === href
      );
      if (exists) return;
      const el = document.createElement("link");
      el.rel = "stylesheet";
      let sameOrigin = true;
      try {
        sameOrigin = new URL(href, window.location.origin).origin === window.location.origin;
      } catch (_) {}
      if (sameOrigin) pending.push(waitForStylesheet(el));
      el.href = href;
      document.head.appendChild(el);
    });
    return Promise.all(pending);
  }

  let ib2BeamsPaused = false;
  let ib2BeamResumeTimer = 0;

  const CARD_BEAM_SEL = [
    ".og-glass-card",
    ".pf-card",
    ".ib2-card",
    ".form-card",
    ".panel",
    ".dash-glow-card",
    ".shark-kpi-card",
    ".shark-card",
    ".shark-chart-card",
    ".rtm-card",
    ".members-card",
    ".modal-card",
    ".billing-lock-card",
  ].join(", ");

  function stopIb2CardBeams(scope) {
    const root = scope || document;
    root.querySelectorAll(CARD_BEAM_SEL.split(", ").map((s) => s + "[data-beam-timer]").join(", ")).forEach((card) => {
      const id = Number(card.dataset.beamTimer || 0);
      if (id) clearTimeout(id);
      delete card.dataset.beamTimer;
      card.style.setProperty("--og-beam-opacity", "0");
    });
  }

  function pauseIb2CardBeams(ms) {
    ib2BeamsPaused = true;
    document.querySelectorAll(CARD_BEAM_SEL).forEach((card) => {
      card.style.setProperty("--og-beam-opacity", "0");
    });
    if (ib2BeamResumeTimer) clearTimeout(ib2BeamResumeTimer);
    ib2BeamResumeTimer = window.setTimeout(() => {
      ib2BeamResumeTimer = 0;
      ib2BeamsPaused = false;
    }, ms || 160);
  }

  function startIb2CardBeams(scope) {
    const root = scope || document;
    const cards = [...root.querySelectorAll(CARD_BEAM_SEL)].filter(
      (card) => !card.classList.contains("form-card") && !card.classList.contains("form-card--connect")
    );
    if (!cards.length) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      cards.forEach((card) => {
        card.style.setProperty("--og-beam-angle", "210deg");
        card.style.setProperty("--og-beam-opacity", "1");
      });
      return;
    }
    const corners = [35, 125, 215, 305];
    function rand(min, max) {
      return min + Math.random() * (max - min);
    }
    cards.forEach((card, idx) => {
      card.dataset.beamJs = "1";
      if (card.dataset.beamTimer) {
        clearTimeout(Number(card.dataset.beamTimer));
      }
      let prevIdx = -1;
      let raf = 0;
      function schedule(delay) {
        const tid = window.setTimeout(runSweep, delay);
        card.dataset.beamTimer = String(tid);
      }
      function runSweep() {
        if (ib2BeamsPaused) {
          schedule(700);
          return;
        }
        let nextIdx = Math.floor(Math.random() * corners.length);
        if (nextIdx === prevIdx) nextIdx = (nextIdx + 1 + Math.floor(Math.random() * 3)) % corners.length;
        prevIdx = nextIdx;
        const start = corners[nextIdx] + rand(-14, 14);
        const dir = Math.random() < 0.5 ? 1 : -1;
        const travel = rand(55, 110);
        const dur = rand(2400, 4200);
        const t0 = performance.now();
        card.style.setProperty("--og-beam-angle", `${start}deg`);
        card.style.setProperty("--og-beam-opacity", "0");
        if (raf) cancelAnimationFrame(raf);
        function tick(now) {
          if (ib2BeamsPaused) {
            card.style.setProperty("--og-beam-opacity", "0");
            schedule(700);
            return;
          }
          const p = Math.min(1, (now - t0) / dur);
          const e = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
          const ang = start + dir * travel * e;
          card.style.setProperty("--og-beam-angle", `${ang}deg`);
          let op = 1;
          if (p < 0.14) op = p / 0.14;
          else if (p > 0.7) op = Math.max(0, (1 - p) / 0.3);
          card.style.setProperty("--og-beam-opacity", String(op));
          if (p < 1) {
            raf = requestAnimationFrame(tick);
          } else {
            card.style.setProperty("--og-beam-opacity", "0");
            schedule(rand(1000, 3200));
          }
        }
        raf = requestAnimationFrame(tick);
      }
      schedule(350 + idx * 650 + rand(0, 800));
    });
  }

  function runIb2DashboardBoot(root) {
    const scope = root || document.getElementById("app-content") || document;
    stopIb2CardBeams(document);
    startIb2CardBeams(document);
    if (!scope.querySelector || !scope.querySelector(".ib2")) return;
    const nodes = scope.querySelectorAll(".ib2 [data-count-up]");
    if (!nodes.length) return;
    function easeOut(t) {
      return 1 - Math.pow(1 - t, 3);
    }
    nodes.forEach((el) => {
      const to = parseFloat(el.getAttribute("data-to") || "0");
      const decimals = parseInt(el.getAttribute("data-decimals") || "0", 10);
      const dur = 900;
      const t0 = performance.now();
      function tick(now) {
        const p = Math.min(1, (now - t0) / dur);
        const v = to * easeOut(p);
        el.textContent = decimals > 0 ? v.toFixed(decimals) : String(Math.round(v));
        if (p < 1) requestAnimationFrame(tick);
      }
      requestAnimationFrame(tick);
    });
  }

  document.addEventListener("ib:page", () => {
    runIb2DashboardBoot(document.getElementById("app-content") || document);
  });

  const dashScroller = document.getElementById("app-content");
  dashScroller?.addEventListener(
    "scroll",
    () => {
      if (!document.querySelector(".ib2")) return;
      pauseIb2CardBeams(180);
    },
    { passive: true }
  );

  const navHtmlCache = new Map();

  function navFullReload(url) {
    return (
      url.startsWith("/automations/story-studio") ||
      url.startsWith("/reels-editor") ||
      url.startsWith("/accounts/notes") ||
      url.startsWith("/camuflagem")
    );
  }

  function prefetchNav(url) {
    if (!url || url.startsWith("http") || navFullReload(url)) return;
    if (document.body.classList.contains("is-view-as")) return;
    const hit = navHtmlCache.get(url);
    if (hit && Date.now() - hit.at < 20000) return;
    const pending = fetch(url, {
      headers: { "X-Partial": "1" },
      credentials: "same-origin",
    }).then((resp) => (resp.ok ? resp.text() : null)).then((html) => {
      if (!html) return null;
      const doc = new DOMParser().parseFromString(html, "text/html");
      doc.querySelectorAll("head link[rel='stylesheet']").forEach((link) => {
        const href = stylesheetHref(link);
        if (!href) return;
        const exists = [...document.querySelectorAll("head link[rel='stylesheet']")].some(
          (item) => stylesheetHref(item) === href
        );
        if (exists) return;
        const el = document.createElement("link");
        el.rel = "stylesheet";
        el.href = href;
        document.head.appendChild(el);
      });
      return html;
    }).catch(() => null);
    navHtmlCache.set(url, { at: Date.now(), pending });
    if (navHtmlCache.size > 8) {
      const first = navHtmlCache.keys().next().value;
      navHtmlCache.delete(first);
    }
  }

  async function navigateTo(url, push = true) {
    // Em "Ver como", força reload completo para todas as abas usarem o usuário alvo.
    if (document.body.classList.contains("is-view-as")) {
      window.location.href = url;
      return;
    }
    if (
      url.startsWith("/automations/story-studio") ||
      url.startsWith("/reels-editor") ||
      url.startsWith("/accounts/notes") ||
      url.startsWith("/camuflagem")
    ) {
      window.location.href = url;
      return;
    }
    if (!appContent) { window.location.href = url; return; }

    stopPageRuntime();

    // Cancela navegação SPA anterior (evita sidebar "travada" com fetch pendurado).
    if (navAbort) {
      try { navAbort.abort(); } catch (_) {}
    }
    navAbort = typeof AbortController !== "undefined" ? new AbortController() : null;
    const abort = navAbort;
    const timeoutId = window.setTimeout(() => {
      try { abort?.abort(); } catch (_) {}
    }, 12000);

    appContent.classList.add("content-loading");
    const run = (async () => {
      try {
        const cached = navHtmlCache.get(url);
        let html = null;
        if (cached && Date.now() - cached.at < 20000) {
          html = await cached.pending;
        }
        if (!html) {
          const resp = await fetch(url, {
            headers: { "X-Partial": "1" },
            signal: abort?.signal,
            credentials: "same-origin",
          });
          if (!resp.ok) throw new Error(String(resp.status));
          html = await resp.text();
        }
        const doc = new DOMParser().parseFromString(html, "text/html");
        const remoteVer = doc.querySelector('meta[name="ib-app-v"]')?.content;
        const localVer = document.querySelector('meta[name="ib-app-v"]')?.content;
        if (remoteVer && localVer && remoteVer !== localVer) {
          window.location.href = url;
          return;
        }
        const newContent = doc.getElementById("app-content");
        if (!newContent) throw new Error("missing-app-content");
        const navPath = new URL(url, window.location.origin).pathname || "/";
        const dashHtml = newContent.innerHTML.trim();
        if (
          (navPath === "/" && !newContent.querySelector(".ib2")) ||
          (navPath === "/" && !dashHtml)
        ) {
          window.location.href = url;
          return;
        }
        // Só aplica se esta ainda for a navegação vigente.
        if (abort && navAbort !== abort) return;
        await ensureStylesFromPartial(doc);
        if (abort && navAbort !== abort) return;
        syncTopbarFromPartial(doc);
        appContent.innerHTML = newContent.innerHTML;
        void appContent.offsetHeight;
        delete document.body.dataset.pageAccountsConnected;
        delete document.body.dataset.pageVault;
        delete document.body.dataset.pageCommentsReply;
        if (doc.body?.dataset?.pageAccountsConnected) {
          document.body.dataset.pageAccountsConnected = doc.body.dataset.pageAccountsConnected;
        }
        // Scripts do bloco {% block scripts %} não vêm no #app-content — procura marcadores no HTML.
        if (html.includes('data-page-accounts-connected="1"') || html.includes("pageAccountsConnected")) {
          document.body.dataset.pageAccountsConnected = "1";
        }
        if (html.includes('data-page-vault="1"') || html.includes('data-page-vault')) {
          document.body.dataset.pageVault = "1";
        }
        if (html.includes('data-page-notes="1"')) {
          document.body.dataset.pageNotes = "1";
        }
        if (html.includes('data-page-comments-reply="1"') || html.includes("pageCommentsReply")) {
          document.body.dataset.pageCommentsReply = "1";
        }
        if (push) history.pushState({ url }, "", url);
        setActiveNav(new URL(url, window.location.origin).pathname);
        initPage(appContent);
        document.dispatchEvent(new CustomEvent("ib:page"));
        closeDrawer();
        sidebar?.classList.remove("mobile-open");
      } catch (err) {
        if (abort && err && err.name === "AbortError" && navAbort !== abort) {
          return; // abortada por navegação mais nova
        }
        window.location.href = url;
      } finally {
        window.clearTimeout(timeoutId);
        if (!abort || navAbort === abort) {
          appContent.classList.remove("content-loading");
        }
      }
    })();
    navInFlight = run;
    await run;
  }

  document.addEventListener("click", (e) => {
    const link = e.target.closest("[data-nav]");
    if (!link || link.tagName === "BUTTON") return;
    const href = link.getAttribute("data-nav") || link.getAttribute("href");
    if (!href || href.startsWith("http") || link.target === "_blank") return;
    e.preventDefault();
    link.closest(".sidebar-manage")?.removeAttribute("open");
    rememberDashboardDays(href);
    navigateTo(href);
  }, true);

  let sidebarPrefetchTimer = 0;
  document.addEventListener("pointerenter", (e) => {
    const link = e.target.closest && e.target.closest("[data-nav]");
    if (!link || e.target !== link || link.tagName === "BUTTON") return;
    const href = link.getAttribute("data-nav") || link.getAttribute("href");
    if (!href || href.startsWith("http") || link.target === "_blank") return;
    if (sidebar?.contains(link)) {
      window.clearTimeout(sidebarPrefetchTimer);
      sidebarPrefetchTimer = window.setTimeout(() => {
        if (link.matches(":hover") && href !== location.pathname + location.search) {
          prefetchNav(href);
        }
      }, 180);
      return;
    }
    prefetchNav(href);
  }, true);

  function rememberDashboardDays(href) {
    try {
      const url = new URL(href, window.location.origin);
      if (url.pathname !== "/dashboard") return;
      const days = url.searchParams.get("days");
      if (days !== "0" && days !== "1" && days !== "7" && days !== "30") return;
      document.cookie = "zf_dash_days=" + days + ";path=/;max-age=31536000;samesite=lax" + (window.location.protocol === "https:" ? ";secure" : "");
    } catch (_) {}
  }

  async function copyToClipboard(text) {
    const value = String(text || "");
    if (!value) return false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(value);
        return true;
      }
    } catch (_) {
      // Fallback abaixo
    }

    try {
      const ta = document.createElement("textarea");
      ta.value = value;
      ta.style.position = "fixed";
      ta.style.left = "-9999px";
      ta.style.top = "-9999px";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      return Boolean(ok);
    } catch (_) {}
    return false;
  }

  async function loadMetaAccountToken(accountId) {
    const res = await fetch("/accounts/" + encodeURIComponent(accountId) + "/meta-token", {
      credentials: "same-origin",
      headers: { "X-Requested-With": "fetch", Accept: "application/json" },
    });
    if (!res.ok) throw new Error("token");
    const data = await res.json();
    return String(data.token || "");
  }

  document.addEventListener("click", async (e) => {
    const tokenToggle = e.target.closest(".meta-token-toggle");
    if (tokenToggle) {
      e.preventDefault();
      e.stopPropagation();
      const wrap = tokenToggle.closest(".meta-token-reveal");
      if (!wrap) return;
      const revealed = wrap.getAttribute("data-revealed") === "1";
      const value = wrap.querySelector(".meta-token-value");
      if (!revealed) {
        try {
          const token = wrap.dataset.token || await loadMetaAccountToken(wrap.getAttribute("data-account-id"));
          if (!token) throw new Error("token");
          wrap.dataset.token = token;
          if (value) value.textContent = token;
        } catch (_) {
          if (value) value.textContent = "Não foi possível abrir o token.";
          return;
        }
      } else if (value) {
        value.textContent = "••••••••••••";
      }
      wrap.setAttribute("data-revealed", revealed ? "0" : "1");
      const icon = tokenToggle.querySelector("[data-lucide]");
      if (icon) {
        icon.setAttribute("data-lucide", revealed ? "eye" : "eye-off");
        if (window.lucide?.createIcons) window.lucide.createIcons({ nodes: [tokenToggle] });
      }
      tokenToggle.setAttribute(
        "aria-label",
        revealed ? "Mostrar token" : "Ocultar token"
      );
      return;
    }

    const copyBtn = e.target.closest(".copy-url-btn");
    if (copyBtn) {
      e.preventDefault();
      e.stopPropagation();
      const t = copyBtn.getAttribute("data-copy") || copyBtn.dataset?.copy || "";
      let text = t;
      if (!text && copyBtn.classList.contains("meta-token-copy")) {
        const wrap = copyBtn.closest(".meta-token-reveal");
        try {
          text = (wrap && wrap.dataset.token) || await loadMetaAccountToken(copyBtn.getAttribute("data-account-id"));
          if (wrap && text) wrap.dataset.token = text;
        } catch (_) {
          text = "";
        }
      }
      if (!text) {
        const input =
          copyBtn.parentElement?.querySelector("input[readonly], textarea[readonly]") || null;
        if (input && input.value) text = input.value;
      }
      const ok = await copyToClipboard(text);
      if (copyBtn.hasAttribute("data-meta-copy")) {
        const icon = copyBtn.querySelector("[data-copy-icon]");
        const check = copyBtn.querySelector("[data-check-icon]");
        const feedback = copyBtn.closest("#meta-apps-root")?.querySelector("[data-meta-copy-feedback]");
        clearTimeout(copyBtn.metaCopyTimer);
        copyBtn.dataset.copyState = ok ? "ok" : "error";
        icon.hidden = ok;
        check.hidden = !ok;
        if (feedback) feedback.textContent = ok ? "Copiado." : "Não foi possível copiar.";
        copyBtn.metaCopyTimer = setTimeout(() => {
          delete copyBtn.dataset.copyState;
          icon.hidden = false;
          check.hidden = true;
          if (feedback) feedback.textContent = "";
        }, 2000);
        return;
      }
      const prevHtml = copyBtn.innerHTML;
      const okLabel = copyBtn.dataset?.copyOkLabel || "OK";
      const failLabel = copyBtn.dataset?.copyFailLabel || "Falha";
      copyBtn.innerHTML = ok ? okLabel : failLabel;
      window.setTimeout(() => {
        copyBtn.innerHTML = prevHtml;
      }, 1200);
      return;
    }

    const newBtn = e.target.closest("#meta-app-new-btn");
    if (newBtn) {
      e.preventDefault();
      e.stopPropagation();
      initMetaAppsPage();
      const dlg = document.getElementById("meta-app-dialog");
      if (dlg && typeof dlg.showModal === "function") {
        if (!dlg.open) dlg.showModal();
      }
      else if (dlg) dlg.setAttribute("open", "open");
      return;
    }

    const closeBtn = e.target.closest("#meta-app-dialog-close");
    if (closeBtn) {
      e.preventDefault();
      e.stopPropagation();
      const dlg = document.getElementById("meta-app-dialog");
      if (dlg && typeof dlg.close === "function") dlg.close();
      else if (dlg) dlg.removeAttribute("open");
      return;
    }
  }, true);

  function currentSpaUrl() {
    return window.location.pathname + window.location.search + window.location.hash;
  }

  try {
    if (!history.state || !history.state.url) {
      history.replaceState({ url: currentSpaUrl() }, "", window.location.href);
    }
  } catch (_) {}

  window.addEventListener("popstate", (e) => {
    // A primeira entrada do documento nasce com state null. O Voltar do navegador
    // troca a URL, e sem este fallback a dashboard não é remontada.
    const url = (e.state && e.state.url) || currentSpaUrl();
    if (!url) return;
    navigateTo(url, false);
  });

  function initMetaAppsPage() {
    const dialog = document.querySelector("#meta-app-dialog[data-auto-open]");
    if (dialog && typeof dialog.showModal === "function") {
      if (!dialog.open) dialog.showModal();
    } else if (dialog) {
      dialog.setAttribute("open", "open");
    }
  }

  document.addEventListener("submit", (event) => {
    const form = event.target.closest("#meta-apps-root form[data-meta-submit]");
    if (!form || event.defaultPrevented) return;
    if (form.dataset.submitting === "1") {
      event.preventDefault();
      return;
    }
    form.dataset.submitting = "1";
    const button = form.querySelector('button[type="submit"]');
    button.dataset.originalLabel = button.textContent;
    button.disabled = true;
    button.textContent = form.hasAttribute("data-meta-delete") ? "Excluindo…" : "Salvando…";
  });

  window.addEventListener("pageshow", () => {
    document.querySelectorAll('#meta-apps-root form[data-submitting="1"]').forEach((form) => {
      delete form.dataset.submitting;
      const button = form.querySelector('button[type="submit"]');
      button.textContent = button.dataset.originalLabel;
      button.disabled = false;
    });
  });

  function initCharts() {
    const tooltip = document.getElementById("chart-tooltip");
    document.querySelectorAll(".chart-bar").forEach((bar) => {
      bar.addEventListener("mouseenter", (e) => {
        if (!tooltip) return;
        tooltip.textContent = bar.dataset.tip || "";
        tooltip.style.opacity = "1";
        const rect = bar.getBoundingClientRect();
        const wrap = document.getElementById("chart-wrap");
        if (wrap) {
          const wr = wrap.getBoundingClientRect();
          tooltip.style.left = (rect.left - wr.left + rect.width / 2) + "px";
          tooltip.style.top = (rect.top - wr.top - 28) + "px";
        }
      });
      bar.addEventListener("mouseleave", () => { if (tooltip) tooltip.style.opacity = "0"; });
    });

    document.querySelectorAll(".gauge-fill").forEach((gf) => {
      const target = parseFloat(gf.dataset.target || "0");
      const circumference = 126;
      requestAnimationFrame(() => {
        gf.style.strokeDashoffset = String(circumference - (circumference * target / 100));
      });
    });
  }

  function initPeriodPills() {
    /* pills são links reais (?days=) — só reforça estado visual */
    document.querySelectorAll(".period-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        document.querySelectorAll(".period-pill").forEach((p) => p.classList.remove("active"));
        pill.classList.add("active");
      });
    });
  }

  function urlBase64ToUint8Array(base64String) {
    const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
    const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
    const raw = atob(base64);
    const out = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  let deferredPwaPrompt = null;
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPwaPrompt = e;
    document.querySelectorAll("#btn-pwa-install-profile").forEach((btn) => {
      btn.textContent = "Instalar app agora";
    });
  });

  async function ensurePushSubscription() {
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
      throw new Error("unsupported");
    }
    const keyRes = await fetch("/api/vapid-public-key");
    const keyData = await keyRes.json();
    if (!keyData.configured || !keyData.publicKey) {
      throw new Error("vapid_not_configured");
    }
    const perm = await Notification.requestPermission();
    if (perm !== "granted") {
      throw new Error("permission_denied");
    }
    const reg = await navigator.serviceWorker.register("/sw.js?v=3", { scope: "/" });
    await navigator.serviceWorker.ready;
    let sub = await reg.pushManager.getSubscription();
    if (!sub) {
      sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(keyData.publicKey),
      });
    }
    const res = await fetch("/api/push/subscribe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(sub.toJSON()),
    });
    if (!res.ok) throw new Error("subscribe_failed");
    return sub;
  }

  async function showLocalNotification(title, body, url) {
    try {
      const reg = await navigator.serviceWorker.ready;
      if (reg && "showNotification" in reg) {
        await reg.showNotification(title, {
          body,
          icon: "/static/pwa-icon-192.png?v=17",
          badge: "/static/zf-tab.png?v=17",
          tag: "viralyze-local",
          data: { url: url || "/perfil" },
        });
        return;
      }
    } catch (_) {}
    if ("Notification" in window && Notification.permission === "granted") {
      new Notification(title, { body, icon: "/static/pwa-icon-192.png?v=17" });
    }
  }

  function updatePushStatusProfile(text, on) {
    const status = document.getElementById("push-status-profile");
    if (!status) return;
    if (text) status.textContent = text;
    status.classList.toggle("push-status--on", !!on);
  }

  function markPushButtonsEnabled() {
    document.querySelectorAll("[data-push-btn]").forEach((b) => {
      b.textContent = "Notificações ativadas ✓";
      b.disabled = true;
    });
    updatePushStatusProfile("Dispositivo registrado — alertas ativos neste navegador.", true);
  }

  async function activateWebPush(triggerBtn) {
    if (triggerBtn) triggerBtn.disabled = true;
    try {
      await ensurePushSubscription();
      markPushButtonsEnabled();
      alert("Notificações no celular ativadas!");
    } catch (err) {
      console.error(err);
      if (err.message === "unsupported") {
        alert("Seu navegador não suporta push. Use Chrome no Android ou Safari no iOS.");
      } else if (err.message === "permission_denied") {
        alert("Permissão negada. Ative nas configurações do navegador.");
      } else if (err.message === "vapid_not_configured") {
        alert("Web Push não configurado no servidor (VAPID).");
      } else {
        alert("Não foi possível ativar. Use HTTPS e tente de novo.");
      }
    } finally {
      if (triggerBtn && triggerBtn.textContent !== "Notificações ativadas ✓") {
        triggerBtn.disabled = false;
      }
    }
  }

  function dismissPushModal(remember) {
    const modal = document.getElementById("zf-push-modal");
    if (modal) modal.hidden = true;
    if (remember) {
      try { localStorage.setItem("zf_push_prompt_dismissed", String(Date.now())); } catch (_) {}
    }
  }

  function maybeShowPushModal() {
    const modal = document.getElementById("zf-push-modal");
    if (!modal) return;
    const isMobile = window.matchMedia("(max-width: 860px)").matches
      || /Android|iPhone|iPad|iPod/i.test(navigator.userAgent || "");
    if (!isMobile) return;
    const standalone = window.matchMedia("(display-mode: standalone)").matches
      || window.navigator.standalone === true;
    try {
      const raw = localStorage.getItem("zf_push_prompt_dismissed");
      if (raw && Date.now() - Number(raw) < 1000 * 60 * 60 * 24 * 5) return;
    } catch (_) {}
    const isIos = /iphone|ipad|ipod/i.test(navigator.userAgent || "");
    const lead = document.getElementById("zf-install-lead");
    const iosSteps = document.getElementById("zf-install-ios");
    const hint = document.getElementById("zf-install-hint");
    const go = document.getElementById("zf-push-go");
    if (isIos && !standalone) {
      if (lead) lead.textContent = "No iPhone ou iPad, as notificações funcionam depois que a ZayonFlow é adicionada à Tela de Início.";
      if (iosSteps) iosSteps.hidden = false;
      if (hint) hint.hidden = false;
      if (go) go.hidden = true;
    } else {
      if (Notification.permission === "granted") return;
      if (lead) lead.textContent = "Adicione a ZayonFlow à tela inicial e ative os alertas para saber quando um post sai, falha ou uma conta cai.";
      if (iosSteps) iosSteps.hidden = true;
      if (hint) hint.textContent = "No Android, use o menu do navegador → Instalar app / Adicionar à tela inicial.";
      if (go) go.hidden = false;
    }
    if (standalone && Notification.permission === "granted") return;
    setTimeout(() => {
      modal.hidden = false;
      try { if (window.lucide) lucide.createIcons({ nodes: [modal] }); } catch (_) {}
    }, 1200);
  }

  function initWebPush() {
    const buttons = document.querySelectorAll("[data-push-btn]");
    buttons.forEach((btn) => {
      if (btn.dataset.pushBound === "1") return;
      btn.dataset.pushBound = "1";
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await activateWebPush(btn);
        dismissPushModal(true);
      });
    });

    const later = document.getElementById("zf-push-later");
    const laterBtn = document.getElementById("zf-install-later");
    const close = document.getElementById("zf-push-close");
    if (later && later.dataset.pushBound !== "1") {
      later.dataset.pushBound = "1";
      later.addEventListener("click", () => dismissPushModal(true));
    }
    if (laterBtn && laterBtn.dataset.pushBound !== "1") {
      laterBtn.dataset.pushBound = "1";
      laterBtn.addEventListener("click", () => dismissPushModal(true));
    }
    if (close && close.dataset.pushBound !== "1") {
      close.dataset.pushBound = "1";
      close.addEventListener("click", () => dismissPushModal(true));
    }

    if ("Notification" in window && Notification.permission === "granted") {
      navigator.serviceWorker.register("/sw.js?v=3", { scope: "/" }).then(() => {
        markPushButtonsEnabled();
      }).catch(() => {});
      const standalone = window.matchMedia("(display-mode: standalone)").matches
        || window.navigator.standalone === true;
      if (!standalone) maybeShowPushModal();
    } else {
      maybeShowPushModal();
    }
  }

  function initProfileNotifications() {
    const testBtn = document.getElementById("btn-test-notify");
    const installBtn = document.getElementById("btn-pwa-install-profile");
    const prefsForm = document.getElementById("notify-prefs-form");
    if (!testBtn && !installBtn && !prefsForm) return;

    const isIos = /iphone|ipad|ipod/i.test(navigator.userAgent);
    if (installBtn && isIos) {
      installBtn.hidden = false;
      installBtn.textContent = "Instalar app na tela do celular";
      installBtn.addEventListener("click", () => {
        alert("No iPhone: toque em Compartilhar → Adicionar à Tela de Início, depois abra o app e teste as notificações.");
      });
    } else if (installBtn) {
      installBtn.addEventListener("click", async () => {
        if (!deferredPwaPrompt) {
          alert("Use o menu do navegador → Instalar app / Adicionar à tela inicial.");
          return;
        }
        deferredPwaPrompt.prompt();
        await deferredPwaPrompt.userChoice;
        deferredPwaPrompt = null;
        installBtn.textContent = "App instalado ✓";
      });
    }

    testBtn?.addEventListener("click", async () => {
      testBtn.disabled = true;
      try {
        const desktopOn = prefsForm?.querySelector('input[name="desktop"]')?.checked;
        if (!desktopOn) {
          alert("Marque \"Notificações do navegador\" e salve antes de testar.");
          return;
        }
        await ensurePushSubscription();
        markPushButtonsEnabled();
        const res = await fetch("/api/push/test", { method: "POST" });
        const data = await res.json();
        if (!res.ok) {
          throw new Error(data.message || data.error || "Falha no teste");
        }
        await showLocalNotification(
          "zayonflow — teste OK",
          "Notificações no celular funcionando!",
          "/perfil"
        );
        alert(`Teste enviado! ${data.sent || 0} dispositivo(s) notificado(s).`);
      } catch (err) {
        console.error(err);
        alert(err.message || "Não foi possível testar. Aceite a permissão e tente de novo.");
      } finally {
        testBtn.disabled = false;
      }
    });

    prefsForm?.addEventListener("submit", async () => {
      const desktopOn = prefsForm.querySelector('input[name="desktop"]')?.checked;
      if (desktopOn && "Notification" in window && Notification.permission === "default") {
        try {
          await ensurePushSubscription();
          markPushButtonsEnabled();
        } catch (_) {}
      }
    });
  }

  function formatNotifTime(iso) {
    if (!iso) return "";
    try {
      const d = new Date(iso);
      return d.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    } catch { return ""; }
  }

  async function loadNotifications() {
    const list = document.getElementById("notif-list");
    const dot = document.getElementById("notif-dot");
    if (!list) return;
    try {
      const res = await fetch("/api/notifications");
      if (!res.ok) throw new Error("fail");
      const data = await res.json();
      if (dot) {
        if (data.unread > 0) { dot.hidden = false; } else { dot.hidden = true; }
        const hasOffline = (data.items || []).some(
          (n) => !n.is_read && n.kind === "offline"
        );
        dot.classList.toggle("notif-dot--alert", Boolean(hasOffline));
      }
      // Remove popup flutuante antigo se ainda existir no DOM
      document.getElementById("og-offline-toast-float")?.remove();
      if (!data.items || !data.items.length) {
        list.innerHTML = '<li class="notif-empty">Nenhuma notificação ainda.</li>';
        return;
      }
      list.innerHTML = data.items.map((n) => {
        const cls = `notif-kind-${n.kind || "info"}${n.is_read ? "" : " unread"}`;
        const body = n.body ? `<span>${escapeHtml(n.body)}</span>` : "";
        const link = n.link ? ` data-href="${escapeHtml(n.link)}"` : "";
        return `<li class="${cls}"${link}><strong>${escapeHtml(n.title)}</strong>${body}<time>${formatNotifTime(n.created_at)}</time></li>`;
      }).join("");
      list.querySelectorAll("li[data-href]").forEach((li) => {
        li.style.cursor = "pointer";
        li.addEventListener("click", () => { window.location.href = li.dataset.href; });
      });
    } catch {
      list.innerHTML = '<li class="notif-empty">Não foi possível carregar.</li>';
    }
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function initLogsClearForm() {
    const form = document.getElementById("logs-clear-form");
    if (!form || form.dataset.bound === "1") return;
    form.dataset.bound = "1";
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!confirm("Limpar a aba de logs? O ranking e as visualizações NÃO serão apagados.")) {
        return;
      }
      const btn = document.getElementById("logs-clear-btn");
      if (btn) {
        btn.disabled = true;
        btn.textContent = "Limpando…";
      }
      try {
        const res = await fetch("/logs/clear", {
          method: "POST",
          headers: { Accept: "application/json", "X-Requested-With": "XMLHttpRequest" },
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(data.detail || "Falha ao limpar logs");
        }
        window.location.href = data.redirect || "/logs?ok=cleared";
      } catch (_) {
        form.submit();
      }
    });
  }

  function initPublicationLogs() {
    const panel = document.querySelector(".publication-logs .pl-panel");
    if (!panel || panel.dataset.bound === "1") return;
    panel.dataset.bound = "1";

    panel.addEventListener("click", async (event) => {
      const button = event.target.closest("[data-copy-trace]");
      if (!button || button.hasAttribute("data-copied")) return;
      const trace = button.closest("tr").querySelector("[data-log-trace]");
      const feedback = panel.querySelector("[data-copy-feedback]");
      try {
        await navigator.clipboard.writeText(trace.textContent);
        feedback.textContent = "Detalhes copiados.";
        button.textContent = "Copiado!";
        button.setAttribute("data-copied", "");
        setTimeout(() => {
          button.textContent = "Copiar detalhes";
          button.removeAttribute("data-copied");
          feedback.textContent = "";
        }, 1800);
      } catch (_) {
        trace.closest("details").open = true;
        const range = document.createRange();
        range.selectNodeContents(trace);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        feedback.textContent = "Detalhes selecionados. Use Ctrl+C ou Cmd+C para copiar.";
        button.textContent = "Copie a seleção";
      }
    });

    if (!panel.hasAttribute("data-watch-after")) return;
    let attempts = 0;
    async function poll() {
      if (!panel.isConnected) return;
      attempts += 1;
      try {
        const response = await fetch("/api/logs/latest?since_id=" + panel.dataset.watchAfter);
        if (response.ok && (await response.json()).items?.length && panel.isConnected) {
          window.location.reload();
          return;
        }
      } catch (_) {}
      if (attempts < 60 && panel.isConnected) setTimeout(poll, 2000);
    }
    setTimeout(poll, 1500);
  }

  function initNotifCard() {
    const wrap = document.getElementById("notif-wrap");
    const btn = document.getElementById("notif-bell-btn");
    const card = document.getElementById("notif-card");
    const markBtn = document.getElementById("notif-mark-read");
    const clearBtn = document.getElementById("notif-clear-all");
    if (!btn || !card) return;
    if (btn.dataset.bound === "1") return;
    btn.dataset.bound = "1";

    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const open = card.hasAttribute("hidden");
      if (open) {
        card.removeAttribute("hidden");
        btn.setAttribute("aria-expanded", "true");
        loadNotifications();
      } else {
        card.setAttribute("hidden", "");
        btn.setAttribute("aria-expanded", "false");
      }
    });

    document.addEventListener("click", (e) => {
      if (wrap && !wrap.contains(e.target) && !card.hasAttribute("hidden")) {
        card.setAttribute("hidden", "");
        btn.setAttribute("aria-expanded", "false");
      }
    });

    markBtn?.addEventListener("click", async (e) => {
      e.stopPropagation();
      await fetch("/api/notifications/read", { method: "POST" });
      loadNotifications();
    });

    clearBtn?.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!confirm("Limpar todas as notificações do sino?")) return;
      const list = document.getElementById("notif-list");
      const dot = document.getElementById("notif-dot");
      try {
        const res = await fetch("/api/notifications/clear", { method: "POST" });
        if (!res.ok) throw new Error("fail");
        if (list) list.innerHTML = '<li class="notif-empty">Nenhuma notificação ainda.</li>';
        if (dot) dot.hidden = true;
      } catch {
        if (list) list.innerHTML = '<li class="notif-empty">Não foi possível limpar.</li>';
      }
    });

    // Notificações só quando abrir o sino — evita saturar o worker web no load.
  }

  function initContentTypeForm() {
    const sel = document.getElementById("content-type");
    const mediaLabel = document.getElementById("media-label");
    const captionWrap = document.getElementById("caption-wrap");
    const thumbWrap = document.getElementById("thumb-wrap");
    const camouflageWrap = document.getElementById("camouflage-wrap");
    const storyLinkWrap = document.getElementById("story-link-wrap");
    const commentAutoReplyWrap = document.getElementById("comment-auto-reply-wrap");
    const videoInput = document.getElementById("video-input");
    const videoList = document.getElementById("video-file-list");
    const reelUploadHelp = document.getElementById("reel-upload-help");
    const photoUploadHelp = document.getElementById("photo-upload-help");
    const carouselUploadHelp = document.getElementById("carousel-upload-help");
    if (!sel) return;

    const params = new URLSearchParams(window.location.search);
    const pathType = window.location.pathname.endsWith("/story") ? "story" : null;
    if (params.get("type") === "story" || pathType === "story") sel.value = "story";

    function update() {
      const t = sel.value;
      if (t === "story") {
        if (mediaLabel) mediaLabel.firstChild.textContent = "Mídias dos Stories (fotos ou vídeos) ";
        if (videoInput) {
          videoInput.name = "video";
          videoInput.setAttribute("multiple", "multiple");
          videoInput.accept = "image/jpeg,image/png,image/webp,video/mp4,video/quicktime";
        }
        if (captionWrap) captionWrap.style.display = "none";
        const capField = document.getElementById("caption-field");
        if (capField) capField.removeAttribute("required");
        if (thumbWrap) thumbWrap.style.display = "none";
        if (camouflageWrap) camouflageWrap.style.display = "none";
        if (storyLinkWrap) storyLinkWrap.style.display = "";
        if (commentAutoReplyWrap) commentAutoReplyWrap.style.display = "none";
        if (reelUploadHelp) reelUploadHelp.style.display = "none";
        if (photoUploadHelp) photoUploadHelp.style.display = "none";
        if (carouselUploadHelp) carouselUploadHelp.style.display = "none";
      } else if (t === "carousel") {
        if (mediaLabel) mediaLabel.firstChild.textContent = "Fotos ou vídeos do carrossel ";
        if (videoInput) {
          videoInput.name = "videos";
          videoInput.setAttribute("multiple", "multiple");
          videoInput.accept = "image/jpeg,image/png,image/webp,video/mp4,video/quicktime";
        }
        if (captionWrap) captionWrap.style.display = "";
        const capFieldCarousel = document.getElementById("caption-field");
        if (capFieldCarousel) capFieldCarousel.removeAttribute("required");
        if (thumbWrap) thumbWrap.style.display = "none";
        if (camouflageWrap) camouflageWrap.style.display = "none";
        if (storyLinkWrap) storyLinkWrap.style.display = "none";
        if (commentAutoReplyWrap) commentAutoReplyWrap.style.display = "none";
        if (reelUploadHelp) reelUploadHelp.style.display = "none";
        if (photoUploadHelp) photoUploadHelp.style.display = "none";
        if (carouselUploadHelp) carouselUploadHelp.style.display = "block";
      } else if (t === "photo") {
        if (mediaLabel) mediaLabel.firstChild.textContent = "Fotos para o feed (.jpg/.png) ";
        if (videoInput) {
          videoInput.name = "videos";
          videoInput.setAttribute("multiple", "multiple");
          videoInput.accept = "image/jpeg,image/png,image/webp";
        }
        if (videoList) videoList.style.display = "none";
        if (captionWrap) captionWrap.style.display = "";
        const capFieldPhoto = document.getElementById("caption-field");
        if (capFieldPhoto) capFieldPhoto.removeAttribute("required");
        if (thumbWrap) thumbWrap.style.display = "none";
        if (camouflageWrap) camouflageWrap.style.display = "none";
        if (storyLinkWrap) storyLinkWrap.style.display = "none";
        if (commentAutoReplyWrap) commentAutoReplyWrap.style.display = "";
        if (reelUploadHelp) reelUploadHelp.style.display = "none";
        if (photoUploadHelp) photoUploadHelp.style.display = "block";
        if (carouselUploadHelp) carouselUploadHelp.style.display = "none";
      } else {
        if (mediaLabel) mediaLabel.firstChild.textContent = "Vídeos Reels (.mp4) ";
        if (videoInput) {
          videoInput.name = "videos";
          videoInput.setAttribute("multiple", "multiple");
          videoInput.accept = "video/mp4,video/quicktime,video/webm";
        }
        if (captionWrap) captionWrap.style.display = "";
        const capFieldReel = document.getElementById("caption-field");
        if (capFieldReel) capFieldReel.removeAttribute("required");
        if (thumbWrap) thumbWrap.style.display = "";
        if (camouflageWrap) camouflageWrap.style.display = "";
        if (storyLinkWrap) storyLinkWrap.style.display = "none";
        if (commentAutoReplyWrap) commentAutoReplyWrap.style.display = "";
        if (reelUploadHelp) reelUploadHelp.style.display = "block";
        if (photoUploadHelp) photoUploadHelp.style.display = "none";
        if (carouselUploadHelp) carouselUploadHelp.style.display = "none";
      }
      document.dispatchEvent(new CustomEvent("automation-media-changed"));
    }
    sel.addEventListener("change", () => {
      if (sel.value === "story" && !window.location.pathname.endsWith("/story")) {
        window.location.href = "/automations/new/story";
        return;
      }
      // Na página de Story, trocar para Reels/Foto vai para o formulário certo
      // (evita postar Story em /new e “voltar” pra tela de Reels no erro).
      if (
        window.location.pathname.endsWith("/story") &&
        sel.value !== "story"
      ) {
        window.location.href =
          sel.value === "photo"
            ? "/automations/new?type=photo"
            : "/automations/new";
        return;
      }
      update();
    });
    update();
  }

  /** Editar automação na lista: Story não pede legenda. */
  function initEditAutomationCaption() {
    document.querySelectorAll("select.edit-content-type").forEach((sel) => {
      const form = sel.closest("form");
      if (!form) return;
      const wrap = form.querySelector(".edit-caption-wrap");
      const field = form.querySelector(".edit-caption-field");
      if (!wrap || !field) return;

      function sync() {
        if (sel.value === "story") {
          wrap.style.display = "none";
        } else {
          wrap.style.display = "";
        }
        field.removeAttribute("required");
      }
      sel.addEventListener("change", sync);
      sync();
    });
  }

  function initThumbPreview() {
    const input = document.getElementById("thumb-input");
    const preview = document.getElementById("thumb-preview");
    if (!input || !preview) return;
    input.addEventListener("change", () => {
      const f = input.files[0];
      if (f) { preview.src = URL.createObjectURL(f); preview.style.display = "block"; }
    });
  }

  function initScheduleMode() {
    const modeNow = document.getElementById("mode-now");
    const modeRecurring = document.getElementById("mode-recurring");
    const modeCalendar = document.getElementById("mode-calendar");
    const intervalWrap = document.getElementById("interval-wrap");
    const calendarWrap = document.getElementById("calendar-wrap");
    const submitBtn = document.getElementById("submit-btn");
    const contentType = document.getElementById("content-type");
    if (!modeNow && !modeCalendar) return;

    function update() {
      const isNow = modeNow?.checked;
      const isCalendar = modeCalendar?.checked;
      const isStory = contentType?.value === "story";
      const pathStory = window.location.pathname.endsWith("/story");
      const storyMode = isStory || pathStory;
      const showInterval = Boolean(modeRecurring?.checked) || (!storyMode && !isNow && !isCalendar);
      if (intervalWrap) intervalWrap.style.display = showInterval ? "" : "none";
      if (calendarWrap) calendarWrap.style.display = isCalendar ? "" : "none";
      if (submitBtn) {
        if (isNow) {
          submitBtn.textContent = isStory ? "Postar Story agora" : "Publicar agora";
        } else if (isCalendar) {
          submitBtn.textContent = isStory ? "Agendar Story" : "Criar agendamento";
        } else {
          submitBtn.textContent = isStory ? "Agendar Story" : "Criar automação";
        }
      }
    }
    modeNow?.addEventListener("change", update);
    modeRecurring?.addEventListener("change", update);
    modeCalendar?.addEventListener("change", update);
    contentType?.addEventListener("change", update);
    update();
  }

  function initMetaIntervalFilter() {
    function applyFilter(root) {
      const scope = root || document;
      const selects = scope.querySelectorAll("#interval-minutes-select, .interval-minutes-select");
      selects.forEach((select) => {
        const form = select.closest("form") || document;
        const metaMin = parseInt(select.dataset.metaMin || "60", 10) || 60;
        const warmupDays = parseInt(select.dataset.metaWarmupDays || "7", 10) || 7;
        const warmupMin = parseInt(select.dataset.metaWarmupMin || "180", 10) || 180;
        const warmupEnabled = (select.dataset.metaWarmupEnabled || "1") !== "0";
        const checked = form.querySelectorAll('input[name="account_ids"]:checked');
        let hasMeta = false;
        let hasWarmup = false;
        let effectiveMin = metaMin;
        checked.forEach((cb) => {
          if ((cb.dataset.provider || "") !== "meta") return;
          hasMeta = true;
          if (!warmupEnabled) return;
          if ((cb.dataset.warmupActive || "0") === "1") {
            hasWarmup = true;
            effectiveMin = Math.max(effectiveMin, warmupMin);
          }
        });
        const current = parseInt(select.value, 10);
        let firstVisible = null;
        Array.from(select.options).forEach((opt) => {
          const minutes = parseInt(opt.dataset.minutes || opt.value, 10);
          const hide = hasMeta && minutes < effectiveMin;
          opt.hidden = hide;
          opt.disabled = hide;
          if (!hide && firstVisible === null) firstVisible = minutes;
        });
        if (hasMeta && current < effectiveMin && firstVisible !== null) {
          select.value = String(firstVisible);
        }
        const hint = form.querySelector("#meta-interval-hint, .meta-interval-hint");
        if (hint) hint.style.display = hasMeta && !hasWarmup ? "block" : "none";
        const warmHint = form.querySelector("#meta-warmup-hint, .meta-warmup-hint");
        if (warmHint) warmHint.style.display = hasWarmup ? "block" : "none";
      });
    }

    document.querySelectorAll('input[name="account_ids"]').forEach((cb) => {
      cb.addEventListener("change", () => applyFilter(cb.closest("form") || document));
    });
    applyFilter(document);
  }

  function normalizeProxyValue(raw) {
    const value = raw.trim();
    if (!value || value.includes("://")) return value;
    const parts = value.split(":");
    if (parts.length === 4) {
      const [host, port, user, pass] = parts;
      return `http://${user}:${pass}@${host}:${port}`;
    }
    if (parts.length === 2) return `http://${parts[0]}:${parts[1]}`;
    return value;
  }

  function initProxyInput() {
    document.querySelectorAll(".proxy-update-input, #account-proxy-input").forEach((input) => {
      input.addEventListener("blur", () => {
        input.value = normalizeProxyValue(input.value);
      });
    });
  }

  function bindProxyTestControls(input, testBtn, result, { testLabel = "Testar", testingLabel = "Testando…" } = {}) {
    if (!input || !testBtn || testBtn.dataset.bound === "1") return;
    testBtn.dataset.bound = "1";

    async function runTest() {
      if (!input.value.trim()) {
        if (result) {
          result.textContent = "Informe o proxy antes de testar.";
          result.className = "proxy-test-result fail";
        }
        return;
      }
      testBtn.disabled = true;
      testBtn.textContent = testingLabel;
      if (result) {
        result.textContent = "Testando proxy…";
        result.className = "proxy-test-result muted";
        result.hidden = false;
        result.style.display = "block";
        result.style.minHeight = "1.2em";
      }
      const fd = new FormData();
      fd.set("proxy", normalizeProxyValue(input.value.trim()));
      try {
        const resp = await fetch("/accounts/test-proxy", { method: "POST", body: fd });
        const data = await resp.json().catch(() => ({}));
        if (result) {
          if (data.ok) {
            const geo = data.geo ? " · " + data.geo : "";
            result.textContent = "OK — IP: " + data.ip + geo + " (só rede; login Instagram é outro passo)";
            result.className = "proxy-test-result ok";
          } else {
            result.textContent = data.error || data.detail || ("Proxy inválido (HTTP " + resp.status + ")");
            result.className = "proxy-test-result fail";
          }
        }
      } catch (err) {
        if (result) {
          result.textContent = "Falha ao testar proxy: " + (err?.message || err);
          result.className = "proxy-test-result fail";
        }
      } finally {
        testBtn.disabled = false;
        testBtn.textContent = testLabel;
      }
    }

    testBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      runTest();
    });
  }

  // Delegação: funciona após navegação SPA mesmo se initPage atrasar
  if (!window.__ibProxyTestDelegated) {
    window.__ibProxyTestDelegated = true;
    document.addEventListener("click", (e) => {
      const btn = e.target.closest(".proxy-test-btn, #account-proxy-test-btn");
      if (!btn) return;
      if (btn.dataset.bound === "1") return; // já tem listener próprio
      const wrap = btn.closest(".proxy-update-form, #account-proxy-test-wrap, #account-add-form, form");
      const input =
        wrap?.querySelector(".proxy-update-input, #account-proxy-input, input[name='proxy']") ||
        document.getElementById("account-proxy-input");
      const result =
        wrap?.querySelector(".proxy-test-result, #account-proxy-test-result") ||
        document.getElementById("account-proxy-test-result");
      if (!input) return;
      e.preventDefault();
      e.stopPropagation();
      bindProxyTestControls(input, btn, result, {
        testLabel: btn.id === "account-proxy-test-btn" ? "Testar proxy" : "Testar",
        testingLabel: "Testando…",
      });
      btn.click();
    });
  }

  function initAccountProxyUpdate() {
    document.querySelectorAll(".proxy-update-form").forEach((form) => {
      const input = form.querySelector(".proxy-update-input");
      const testBtn = form.querySelector(".proxy-test-btn");
      const result = form.querySelector(".proxy-test-result");
      bindProxyTestControls(input, testBtn, result);
      form.addEventListener("submit", () => {
        if (input) input.value = normalizeProxyValue(input.value.trim());
      });
    });

    // Tela Adicionar conta — mesmo testador das contas conectadas
    bindProxyTestControls(
      document.getElementById("account-proxy-input"),
      document.getElementById("account-proxy-test-btn"),
      document.getElementById("account-proxy-test-result"),
      { testLabel: "Testar proxy", testingLabel: "Testando…" }
    );
    document.getElementById("account-add-form")?.addEventListener("submit", () => {
      const input = document.getElementById("account-proxy-input");
      if (input) input.value = normalizeProxyValue(input.value.trim());
    });
  }

  function initProfileEditForm() {
    const form = document.getElementById("profile-edit-form");
    if (!form || form.dataset.bound === "1") return;
    form.dataset.bound = "1";

    const all = document.getElementById("profile-edit-select-all");
    if (all) {
      all.addEventListener("change", () => {
        document.querySelectorAll(".profile-edit-acc-cb").forEach((cb) => {
          cb.checked = all.checked;
        });
      });
    }

    const busy = document.getElementById("profile-edit-busy");
    const busyStatus = document.getElementById("profile-edit-busy-status");
    const btn = document.getElementById("profile-edit-submit");
    const hint = document.getElementById("profile-edit-hint");
    const liveBox = document.getElementById("profile-edit-live");
    const liveList = document.getElementById("profile-edit-live-list");
    const liveTitle = document.getElementById("profile-edit-live-title");

    function addResult(username, ok, detail) {
      if (!liveList) return;
      const li = document.createElement("li");
      li.className = ok ? "ok" : "fail";
      li.textContent = `@${username} — ${ok ? `OK (${detail})` : detail}`;
      liveList.appendChild(li);
      if (liveBox) liveBox.hidden = false;
    }

    // Uma requisição por conta: cada chamada ao Instagram é lenta, e um POST
    // único com muitas contas estoura o timeout do servidor.
    async function applyToAccount(accountId, username) {
      const data = new FormData();
      data.append("account_id", accountId);
      data.append("biography", form.querySelector('textarea[name="biography"]')?.value || "");
      const fileInput = form.querySelector("#profile-pic-input");
      if (fileInput && fileInput.files && fileInput.files[0]) {
        data.append("profile_pic", fileInput.files[0]);
      }

      try {
        const res = await fetch("/accounts/profile-edit/one", {
          method: "POST",
          body: data,
          credentials: "same-origin",
          headers: { "X-Requested-With": "fetch" },
        });
        let payload = null;
        try {
          payload = await res.json();
        } catch (_) {
          payload = null;
        }
        if (!payload) {
          return { ok: false, detail: `Servidor respondeu ${res.status}.` };
        }
        return { ok: !!payload.ok, detail: payload.detail || String(res.status) };
      } catch (err) {
        return { ok: false, detail: "Conexão interrompida (tente de novo)." };
      }
    }

    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();

      const checked = Array.from(form.querySelectorAll(".profile-edit-acc-cb:checked"));
      if (!checked.length) {
        alert("Selecione ao menos uma conta.");
        return;
      }
      const bio = (form.querySelector('textarea[name="biography"]')?.value || "").trim();
      const fileInput = form.querySelector("#profile-pic-input");
      const hasFile = !!(fileInput && fileInput.files && fileInput.files.length > 0);
      if (!bio && !hasFile) {
        alert("Informe a bio e/ou escolha uma foto de perfil.");
        return;
      }

      if (liveList) liveList.innerHTML = "";
      if (liveBox) liveBox.hidden = true;
      if (busy) busy.hidden = false;
      if (btn) {
        btn.disabled = true;
        btn.textContent = "Enviando…";
      }

      const total = checked.length;
      let done = 0;
      let okCount = 0;
      for (const cb of checked) {
        const username =
          cb.closest(".profile-edit-account")?.querySelector(".ig-handle")?.textContent?.replace("@", "") ||
          cb.value;
        if (busyStatus) {
          busyStatus.textContent = `Conta ${done + 1} de ${total} · @${username}`;
        }
        // eslint-disable-next-line no-await-in-loop
        const result = await applyToAccount(cb.value, username);
        done += 1;
        if (result.ok) okCount += 1;
        addResult(username, result.ok, result.detail);
        if (liveTitle) liveTitle.textContent = `Resultado (${okCount}/${done})`;
      }

      if (busy) busy.hidden = true;
      if (btn) {
        btn.disabled = false;
        btn.textContent = "Aplicar nas selecionadas";
      }
      if (hint) {
        hint.textContent = `${okCount}/${total} conta(s) atualizada(s).`;
      }
    });
  }

  function initAuthMethodForm() {
    const form = document.getElementById("account-add-form");
    if (!form) return;
    const passwordInput = document.getElementById("account-password-input");
    const proxyInput = document.getElementById("account-proxy-input");
    const connectBtn = document.getElementById("account-connect-btn");
    const radios = form.querySelectorAll('input[name="auth_method"]');

    function update() {
      const method = form.querySelector('input[name="auth_method"]:checked')?.value || "meta";
      const isMeta = method === "meta";
      if (passwordInput) {
        passwordInput.required = method === "password" || method === "aiograpi";
      }
      if (proxyInput) {
        proxyInput.required = !isMeta;
        if (isMeta) proxyInput.removeAttribute("required");
      }
      if (connectBtn) {
        connectBtn.hidden = isMeta;
      }
    }
    radios.forEach((r) => {
      r.addEventListener("change", update);
      r.addEventListener("click", update);
    });
    update();
  }

  let twofaHasTotp = false;
  let twofaAccountId = null;

  function ensureTwofaModalUi() {
    const modal = document.getElementById("twofa-modal");
    if (!modal) return;
    const card = modal.querySelector(".modal-card");
    if (!card) return;

    if (!document.getElementById("twofa-connecting")) {
      const connecting = document.createElement("div");
      connecting.id = "twofa-connecting";
      connecting.className = "twofa-connecting";
      connecting.hidden = true;
      connecting.innerHTML =
        '<div class="twofa-connecting-spinner" aria-hidden="true"></div>' +
        '<p class="twofa-connecting-title">Sua conta está sendo conectada…</p>' +
        '<p class="muted twofa-connecting-hint">Aguarde um momento.</p>';
      const title = card.querySelector("#twofa-title");
      if (title) title.insertAdjacentElement("afterend", connecting);
      else card.prepend(connecting);
    }

    if (!document.getElementById("twofa-form-body")) {
      const formBody = document.createElement("div");
      formBody.id = "twofa-form-body";
      ["#twofa-message", "label", "#twofa-use-saved", ".modal-actions"].forEach((sel) => {
        card.querySelectorAll(sel).forEach((el) => {
          if (el.closest("#twofa-form-body")) return;
          formBody.appendChild(el);
        });
      });
      if (formBody.childNodes.length) card.appendChild(formBody);
    }
  }

  function submitTwofaCode() {
    if (pendingReconnect) {
      submitReconnect2fa();
      return;
    }
    let form = document.getElementById("account-add-form");
    if (!form || typeof form._submitWith2fa !== "function") {
      initAccountsConnect();
      form = document.getElementById("account-add-form");
    }
    if (form && typeof form._submitWith2fa === "function") {
      form._submitWith2fa(true);
      return;
    }
    const codeInput = document.getElementById("twofa-code-input");
    const hiddenCode = document.getElementById("verification-code-hidden");
    const code = (codeInput?.value || "").trim();
    if (form && hiddenCode && code) {
      hiddenCode.value = code;
      setTwofaConnecting(true);
      form.submit();
    }
  }

  function setTwofaConnecting(active) {
    ensureTwofaModalUi();
    const modal = document.getElementById("twofa-modal");
    const card = modal?.querySelector(".modal-card");
    const formBody = document.getElementById("twofa-form-body");
    const connecting = document.getElementById("twofa-connecting");
    const submitBtn = document.getElementById("twofa-submit");
    const cancelBtn = document.getElementById("twofa-cancel");
    const codeInput = document.getElementById("twofa-code-input");
    const useSaved = document.getElementById("twofa-use-saved");
    if (card) card.classList.toggle("twofa-modal--connecting", active);
    if (connecting) connecting.hidden = !active;
    if (formBody) formBody.hidden = active;
    if (submitBtn) {
      submitBtn.disabled = active;
      submitBtn.textContent = active ? "Conectando…" : "Confirmar";
    }
    if (cancelBtn) cancelBtn.disabled = active;
    if (codeInput) codeInput.disabled = active;
    if (useSaved) useSaved.disabled = active;
  }

  function openTwofaModal(message, opts) {
    const modal = document.getElementById("twofa-modal");
    const codeInput = document.getElementById("twofa-code-input");
    const msgEl = document.getElementById("twofa-message");
    const useSaved = document.getElementById("twofa-use-saved");
    if (!modal) return;
    setTwofaConnecting(false);
    twofaHasTotp = !!(opts && opts.hasTotp);
    twofaAccountId = opts && opts.accountId ? opts.accountId : null;
    if (msgEl && message) msgEl.textContent = message;
    if (useSaved) {
      useSaved.hidden = !twofaHasTotp;
    }
    modal.classList.add("modal-overlay--open");
    modal.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
    if (codeInput) {
      codeInput.value = "";
      setTimeout(() => codeInput.focus(), 50);
    }
  }

  function closeTwofaModal() {
    const modal = document.getElementById("twofa-modal");
    const hiddenCode = document.getElementById("verification-code-hidden");
    const useSaved = document.getElementById("twofa-use-saved");
    if (!modal) return;
    setTwofaConnecting(false);
    modal.classList.remove("modal-overlay--open");
    modal.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
    if (hiddenCode) hiddenCode.value = "";
    if (useSaved) useSaved.hidden = true;
    twofaHasTotp = false;
    twofaAccountId = null;
  }

  async function fillTwofaFromVault() {
    const accountId =
      twofaAccountId ||
      pendingReconnect?.accountId ||
      null;
    const codeInput = document.getElementById("twofa-code-input");
    if (!accountId || !codeInput) {
      alert("Salve a chave TOTP em Credenciais / 2FA nesta conta.");
      return;
    }
    try {
      const res = await fetch(`/accounts/${accountId}/totp-code`, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.code) {
        alert(data.error || "Não foi possível gerar o código TOTP.");
        return;
      }
      codeInput.value = data.code;
      codeInput.focus();
    } catch (err) {
      alert(err.message || "Erro ao buscar código TOTP");
    }
  }

  function initTwofaModal() {
    const modal = document.getElementById("twofa-modal");
    if (!modal || modal.dataset.bound === "1") return;
    modal.dataset.bound = "1";
    const cancelBtn = document.getElementById("twofa-cancel");
    const submitBtn = document.getElementById("twofa-submit");
    const codeInput = document.getElementById("twofa-code-input");
    const useSaved = document.getElementById("twofa-use-saved");

    cancelBtn?.addEventListener("click", closeTwofaModal);
    useSaved?.addEventListener("click", fillTwofaFromVault);
    modal.addEventListener("click", (e) => {
      if (e.target === modal) closeTwofaModal();
    });
    submitBtn?.addEventListener("click", submitTwofaCode);
    codeInput?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        submitTwofaCode();
      }
    });
  }

  async function submitReconnect2fa() {
    if (!pendingReconnect) return;
    const codeInput = document.getElementById("twofa-code-input");
    const code = (codeInput?.value || "").trim();
    if (!code) {
      alert("Digite o código 2FA.");
      return;
    }
    const { accountId, payload } = pendingReconnect;
    setTwofaConnecting(true);
    try {
      const data = await reconnectAccountApi(accountId, {
        ...payload,
        verification_code: code,
      });
      if (data.status === "connected") {
        pendingReconnect = null;
        window.location.href = "/accounts/connected?ok=session_reconnected";
        return;
      }
      setTwofaConnecting(false);
      if (data.status === "needs_2fa") {
        alert("Código incorreto. Tente novamente.");
      } else {
        pendingReconnect = null;
        closeTwofaModal();
        alert(data.message || "Falha ao reconectar");
      }
    } catch (err) {
      setTwofaConnecting(false);
      alert(err.message || "Erro ao reconectar");
    }
  }

  function initAccountsConnect() {
    const form = document.getElementById("account-add-form");
    const codeInput = document.getElementById("twofa-code-input");
    const connectBtn = document.getElementById("account-connect-btn");
    if (!form || form.dataset.connectInit === "1") return;
    form.dataset.connectInit = "1";

    initTwofaModal();

    if (document.getElementById("needs-2fa-flag")) {
      openTwofaModal();
    }

    async function submitForm(with2fa) {
      ensureCsrfOnForm(form);
      const fd = new FormData(form);
      const proxyInput = form.querySelector('[name="proxy"]');
      if (proxyInput) fd.set("proxy", normalizeProxyValue(proxyInput.value));
      const token = csrfToken();
      if (token) fd.set("csrf_token", token);
      if (with2fa) {
        const code = codeInput?.value.trim() || "";
        if (!code) {
          alert("Digite o código 2FA do autenticador.");
          codeInput?.focus();
          return;
        }
        fd.set("verification_code", code);
      }
      if (with2fa) {
        setTwofaConnecting(true);
      } else if (connectBtn) {
        connectBtn.disabled = true;
        connectBtn.textContent = "Conectando…";
      }
      const abort =
        typeof AbortController !== "undefined" ? new AbortController() : null;
      const hardTimeoutMs = with2fa ? 95000 : 95000;
      const hardTimer = window.setTimeout(() => {
        try {
          abort?.abort();
        } catch (_) {
          /* ignore */
        }
      }, hardTimeoutMs);
      try {
        const headers = {
          "X-Requested-With": "fetch",
          Accept: "application/json, text/html",
        };
        if (token) headers["X-CSRF-Token"] = token;
        const resp = await fetch(form.action, {
          method: "POST",
          body: fd,
          headers,
          credentials: "same-origin",
          redirect: "manual",
          signal: abort?.signal,
        });
        if (resp.status === 303 || resp.status === 302) {
          closeTwofaModal();
          try {
            sessionStorage.setItem("ib_flash_ok", "Conta conectada com sucesso!");
          } catch (_) {
            /* ignore */
          }
          window.location.href = resp.headers.get("Location") || "/accounts/connected?ok=account_added";
          return;
        }
        const ct = resp.headers.get("content-type") || "";
        if (ct.includes("application/json")) {
          const data = await resp.json();
          if (data.ok && data.redirect) {
            closeTwofaModal();
            try {
              sessionStorage.setItem("ib_flash_ok", data.message || "Conta conectada com sucesso!");
            } catch (_) {
              /* ignore */
            }
            window.location.href = data.redirect;
            return;
          }
          if (resp.status === 403 && (data.error === "csrf_invalid" || data.detail)) {
            setTwofaConnecting(false);
            alert(data.detail || "CSRF inválido. Recarregue a página (F5) e tente de novo.");
            window.location.reload();
            return;
          }
          if (resp.status === 403 && data.needs_2fa) {
            setTwofaConnecting(false);
            const formTotp = !!(form.querySelector('[name="totp_secret"]')?.value || "").trim();
            openTwofaModal(data.message, {
              hasTotp: !!(data.has_totp || formTotp),
            });
            return;
          }
          if (data.message || data.error) {
            setTwofaConnecting(false);
            alert(data.message || data.detail || "Falha ao conectar a conta.");
            return;
          }
        }
        if (resp.status === 403) {
          setTwofaConnecting(false);
          alert("Sessão/CSRF expirado. Recarregue a página (F5) e tente de novo.");
          window.location.reload();
          return;
        }
        if (resp.ok || resp.status === 400) {
          const html = await resp.text();
          const doc = new DOMParser().parseFromString(html, "text/html");
          const newContent = doc.getElementById("app-content");
          if (newContent && appContent) {
            setTwofaConnecting(false);
            appContent.innerHTML = newContent.innerHTML;
            history.pushState({ url: "/accounts" }, "", "/accounts");
            initPage();
            if (doc.getElementById("needs-2fa-flag")) {
              openTwofaModal();
            }
            return;
          }
        }
        setTwofaConnecting(false);
        window.location.href = "/accounts";
      } catch (err) {
        setTwofaConnecting(false);
        const raw = String((err && err.message) || "");
        const name = String((err && err.name) || "");
        if (name === "AbortError" || /aborted/i.test(raw)) {
          alert(
            "O login demorou demais e foi cancelado. " +
              "Se você só aprovou no celular, ainda precisa do código do autenticador (TOTP), " +
              "ou conecte com cookies/sessionid. Espere 1–2 min antes de tentar de novo."
          );
        } else if (/failed to fetch|networkerror|load failed|network request failed/i.test(raw)) {
          alert(
            "A conexão caiu antes da resposta (timeout). " +
              "Proxy lenta ou Instagram demorou demais — o servidor não chegou a devolver o erro. " +
              "Teste a proxy, espere 1–2 min e tente de novo (não force várias vezes)."
          );
        } else {
          alert(
            raw ||
              "Falha de rede ao conectar. Recarregue a página (F5) e tente de novo."
          );
        }
      } finally {
        window.clearTimeout(hardTimer);
        if (!with2fa && connectBtn) {
          connectBtn.disabled = false;
          connectBtn.textContent = "Conectar conta";
        }
      }
    }

    form._submitWith2fa = submitForm;

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      submitForm(false);
    });
  }

  let pendingReconnect = null;

  async function reconnectAccountApi(accountId, payload) {
    const res = await fetch(`/accounts/${accountId}/reconnect/api`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload || { mode: "auto" }),
      credentials: "same-origin",
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok && !data.status) {
      throw new Error(data.detail || data.message || "Falha ao reconectar");
    }
    return data;
  }

  function handleReconnectResult(data, accountId, username) {
    if (data.status === "connected") {
      window.location.href = "/accounts/connected?ok=session_reconnected";
      return;
    }
    if (data.status === "needs_2fa") {
      pendingReconnect = {
        accountId,
        payload: {
          ...(pendingReconnect?.payload || { mode: "password" }),
          mode: pendingReconnect?.payload?.mode || "password",
        },
      };
      openTwofaModal(`Digite o código 2FA da conta @${username || data.username || ""}.`, {
        hasTotp: !!data.has_totp,
        accountId,
      });
      return;
    }
    alert(data.message || "Não foi possível reconectar a sessão.");
  }

  async function runReconnect(accountId, username, payload, btn) {
    if (btn) {
      btn.disabled = true;
      btn.dataset.origLabel = btn.textContent;
      btn.textContent = "Conectando…";
    }
    pendingReconnect = { accountId, payload, username };
    try {
      const data = await reconnectAccountApi(accountId, payload);
      handleReconnectResult(data, accountId, username);
    } catch (err) {
      alert(err.message || "Erro ao reconectar");
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = btn.dataset.origLabel || "Reconectar";
      }
    }
  }

  function initAccountsReconnect() {
    const marker =
      document.body.dataset.pageAccountsConnected ||
      document.querySelector("[data-page-accounts-connected]");
    if (!marker) return;
    document.body.dataset.pageAccountsConnected = "1";
    initTwofaModal();
    // Cofre virou página /accounts/vault (initVaultPage)

    const modal = document.getElementById("reconnect-session-modal");
    let reconnectTarget = null;

    function closeReconnectModal() {
      if (!modal) return;
      modal.classList.remove("modal-overlay--open");
      modal.setAttribute("aria-hidden", "true");
      document.body.style.overflow = "";
      reconnectTarget = null;
      const sid = document.getElementById("reconnect-modal-sessionid");
      const cookies = document.getElementById("reconnect-modal-cookies");
      if (sid) sid.value = "";
      if (cookies) cookies.value = "";
    }

    function openReconnectModal(accountId, username, hasCookies, hasPassword, opts) {
      opts = opts || {};
      if (!modal) {
        // Fallback: modal sumiu (SPA antiga) — tenta senha do cofre direto.
        if (hasPassword && !opts.nativeChallenge) {
          runReconnect(accountId, username, { mode: "password" }, null);
          return;
        }
        alert(
          opts.nativeChallenge
            ? "Esta conta pediu verificação manual no Instagram (challenge). Abra o app/site do Instagram, resolva o checkpoint, depois cole um sessionid/cookies novos aqui. Se o modal não abrir, recarregue com F5."
            : "Não foi possível abrir o modal de reconectar. Recarregue a página (F5) e tente de novo, ou cole sessionid/cookies."
        );
        return;
      }
      // Evita clip do overflow do #app-content (position:fixed dentro de scroll).
      if (modal.parentElement !== document.body) {
        document.body.appendChild(modal);
      }
      reconnectTarget = {
        accountId,
        username: username || "",
        hasPassword: !!hasPassword,
        nativeChallenge: !!opts.nativeChallenge,
      };
      const title = document.getElementById("reconnect-session-title");
      const msg = document.getElementById("reconnect-session-message");
      const hint = document.getElementById("reconnect-cookies-hint");
      const pwBtn = document.getElementById("reconnect-modal-password-btn");
      const pwDiv = document.getElementById("reconnect-password-divider");
      if (title) {
        title.textContent = username
          ? `Reconectar @${username}`
          : "Reconectar sessão";
      }
      if (msg) {
        msg.textContent = opts.nativeChallenge
          ? "O Instagram pediu verificação manual (challenge/checkpoint). Senha automática costuma falhar. Abra o app/site do Instagram nessa conta, complete a verificação, depois cole sessionid ou cookies novos abaixo."
          : "Cole o sessionid do navegador ou o JSON do Cookie-Editor. Ou use senha+TOTP salvos no cofre.";
      }
      if (hint) {
        if (opts.nativeChallenge) {
          hint.hidden = false;
          hint.textContent =
            "Dica: após liberar no Instagram, exporte cookies com Cookie-Editor (ou cole só o sessionid) e reconecte aqui.";
        } else if (hasCookies) {
          hint.hidden = false;
          hint.textContent =
            "Esta conta já tem cookies web salvos. Se o sessionid antigo ainda valer, o health check tenta reaproveitar sozinho — se falhou, cole um sessionid/cookies novos.";
        } else {
          hint.hidden = false;
          hint.textContent =
            "Preferível colar o JSON completo do Cookie-Editor (sessionid + csrftoken) para Stories com link.";
        }
      }
      if (pwBtn) pwBtn.hidden = !hasPassword;
      if (pwDiv) pwDiv.hidden = !hasPassword;
      modal.classList.add("modal-overlay--open");
      modal.setAttribute("aria-hidden", "false");
      document.body.style.overflow = "hidden";
      setTimeout(() => document.getElementById("reconnect-modal-sessionid")?.focus(), 40);
    }

    document.querySelectorAll(".account-reconnect-open-btn").forEach((btn) => {
      if (btn.dataset.reconnectBound === "1") return;
      btn.dataset.reconnectBound = "1";
      btn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const id = parseInt(btn.dataset.accountId, 10);
        if (!id) return;
        const err = (btn.dataset.lastError || "").toLowerCase();
        const nativeChallenge = [
          "challenge",
          "checkpoint",
          "manual verification",
          "challenge_code_handler",
        ].some((x) => err.includes(x));
        openReconnectModal(
          id,
          btn.dataset.username || "",
          btn.dataset.hasCookies === "1",
          btn.dataset.hasPassword === "1",
          { nativeChallenge }
        );
      });
    });

    document.getElementById("reconnect-modal-cancel")?.addEventListener("click", closeReconnectModal);
    modal?.addEventListener("click", (e) => {
      if (e.target === modal) closeReconnectModal();
    });

    document.getElementById("reconnect-modal-password-btn")?.addEventListener("click", () => {
      if (!reconnectTarget) return;
      const btn = document.getElementById("reconnect-modal-password-btn");
      runReconnect(
        reconnectTarget.accountId,
        reconnectTarget.username,
        { mode: "password" },
        btn
      );
    });

    document.getElementById("reconnect-modal-sessionid-btn")?.addEventListener("click", () => {
      if (!reconnectTarget) return;
      const sid = (document.getElementById("reconnect-modal-sessionid")?.value || "").trim();
      if (!sid) {
        alert("Cole o sessionid do navegador.");
        return;
      }
      const btn = document.getElementById("reconnect-modal-sessionid-btn");
      runReconnect(
        reconnectTarget.accountId,
        reconnectTarget.username,
        { mode: "sessionid", sessionid: sid },
        btn
      );
    });

    document.getElementById("reconnect-modal-cookies-btn")?.addEventListener("click", () => {
      if (!reconnectTarget) return;
      const cookies = (document.getElementById("reconnect-modal-cookies")?.value || "").trim();
      if (!cookies) {
        alert("Cole o JSON do Cookie-Editor.");
        return;
      }
      const btn = document.getElementById("reconnect-modal-cookies-btn");
      runReconnect(
        reconnectTarget.accountId,
        reconnectTarget.username,
        { mode: "cookies", web_cookies: cookies },
        btn
      );
    });

    // Um dropdown de proxy aberto por vez (evita empilhar absolute).
    document.querySelectorAll(".account-actions .proxy-update-panel").forEach((panel) => {
      panel.addEventListener("toggle", () => {
        if (!panel.open) return;
        document.querySelectorAll(".account-actions .proxy-update-panel").forEach((other) => {
          if (other !== panel) other.open = false;
        });
      });
    });
  }

  function initVaultPage() {
    const onVault =
      document.querySelector("[data-page-vault]") ||
      document.querySelector(".vault-card") ||
      document.querySelector(".auth-panel");
    if (!onVault) {
      if (window.__vaultPoll) {
        clearInterval(window.__vaultPoll);
        window.__vaultPoll = null;
      }
      if (window.__vaultTick) {
        clearInterval(window.__vaultTick);
        window.__vaultTick = null;
      }
      return;
    }
    document.body.dataset.pageVault = "1";

    const RING = 2 * Math.PI * 15.5; // ~97.39
    const PERIOD = 30;

    function setMsg(card, text, kind) {
      const msg = card.querySelector(".vault-msg");
      if (!msg) return;
      msg.textContent = text || "";
      msg.classList.toggle("is-error", kind === "error");
      msg.classList.toggle("is-ok", kind === "ok");
    }

    function formatCode(code) {
      const c = String(code || "").replace(/\s/g, "");
      if (c.length === 6) return c.slice(0, 3) + " " + c.slice(3);
      return c || "------";
    }

    function ensureAuthEntry(accountId, username, email) {
      const list = document.getElementById("vault-auth-list");
      if (!list) return null;
      let item = list.querySelector(`.vault-auth-item[data-account-id="${accountId}"]`);
      if (item) return item;
      const empty = document.getElementById("vault-auth-empty");
      if (empty) empty.remove();
      item = document.createElement("button");
      item.type = "button";
      item.className = "auth-entry vault-auth-item";
      item.dataset.accountId = String(accountId);
      item.dataset.hasTotp = "1";
      item.title = "Clique para copiar";
      item.innerHTML =
        '<div class="auth-entry-main">' +
        `<div class="auth-entry-label">@${username || ""}</div>` +
        (email ? `<div class="auth-entry-sub">${email}</div>` : "") +
        '<div class="auth-entry-code vault-code">------</div>' +
        "</div>" +
        '<div class="auth-timer" aria-hidden="true">' +
        '<svg class="auth-ring" viewBox="0 0 36 36">' +
        '<circle class="auth-ring-bg" cx="18" cy="18" r="15.5" />' +
        `<circle class="auth-ring-fg vault-ring" cx="18" cy="18" r="15.5" stroke-dasharray="${RING}" stroke-dashoffset="0" />` +
        "</svg></div>";
      item.addEventListener("click", () => copyAuthCode(item));
      list.appendChild(item);
      return item;
    }

    function removeAuthEntry(accountId) {
      const list = document.getElementById("vault-auth-list");
      const item = list?.querySelector(`.vault-auth-item[data-account-id="${accountId}"]`);
      item?.remove();
      if (list && !list.querySelector(".vault-auth-item") && !document.getElementById("vault-auth-empty")) {
        const p = document.createElement("p");
        p.className = "auth-empty muted";
        p.id = "vault-auth-empty";
        p.innerHTML =
          'Nenhum Authenticator salvo ainda. Embaixo, cole a <strong>chave secreta</strong> ' +
          "(não o código de 6 dígitos) e clique em Salvar.";
        list.appendChild(p);
      }
    }

    function applyCodeToItem(item, code, secondsRemaining) {
      if (!item) return;
      const codeEl = item.querySelector(".vault-code");
      if (codeEl) codeEl.textContent = formatCode(code);
      item.dataset.code = String(code || "").replace(/\s/g, "");
      item.dataset.remaining = String(secondsRemaining ?? PERIOD);
      item.dataset.syncedAt = String(Date.now());
      updateRing(item);
    }

    function updateRing(item) {
      const ring = item.querySelector(".vault-ring");
      if (!ring) return;
      const syncedAt = Number(item.dataset.syncedAt || Date.now());
      const remAtSync = Number(item.dataset.remaining || PERIOD);
      const elapsed = (Date.now() - syncedAt) / 1000;
      let rem = Math.max(0, remAtSync - elapsed);
      const ratio = rem / PERIOD;
      ring.setAttribute("stroke-dasharray", String(RING));
      ring.setAttribute("stroke-dashoffset", String(RING * (1 - ratio)));
      ring.classList.toggle("is-urgent", rem <= 5);
    }

    async function copyAuthCode(item) {
      const code = (item.dataset.code || item.querySelector(".vault-code")?.textContent || "")
        .replace(/\s/g, "");
      if (!code || code === "------") return;
      try {
        await navigator.clipboard.writeText(code);
        const label = item.querySelector(".auth-entry-label");
        const prev = label?.textContent;
        if (label) {
          label.textContent = "Copiado!";
          setTimeout(() => {
            if (label && prev) label.textContent = prev;
          }, 900);
        }
      } catch {
        alert("Não foi possível copiar.");
      }
    }

    async function refreshAllCodes() {
      const items = document.querySelectorAll(".vault-auth-item[data-has-totp='1']");
      if (!items.length) return;
      try {
        const res = await fetch("/accounts/vault/codes", {
          credentials: "same-origin",
          headers: { Accept: "application/json" },
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.ok) return;
        const byId = new Map((data.codes || []).map((c) => [String(c.account_id), c]));
        items.forEach((item) => {
          const row = byId.get(String(item.dataset.accountId));
          if (!row) return;
          applyCodeToItem(item, row.code, row.seconds_remaining);
        });
      } catch {
        /* silencioso — tenta de novo no próximo tick */
      }
    }

    async function saveCard(card, payload) {
      const id = card.dataset.accountId;
      if (!id) return;
      setMsg(card, "Salvando…", null);
      try {
        const res = await fetch(`/accounts/${id}/credentials`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          credentials: "same-origin",
          body: JSON.stringify(payload),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.ok) {
          setMsg(card, data.error || `Falha ao salvar (${res.status}).`, "error");
          return;
        }
        card.dataset.hasTotp = data.has_totp ? "1" : "0";
        const emailInput = card.querySelector(".vault-email");
        const pw = card.querySelector(".vault-password");
        const totp = card.querySelector(".vault-totp");
        if (emailInput) emailInput.value = data.login_email || "";
        if (pw) pw.value = "";
        if (totp) totp.value = "";
        const badge = card.querySelector(".vault-badge");
        if (badge) {
          badge.textContent = data.has_totp ? "Authenticator" : "Sem 2FA";
          badge.classList.toggle("badge-green", !!data.has_totp);
        }
        if (data.has_totp) {
          ensureAuthEntry(id, card.dataset.username || data.username, data.login_email);
          setMsg(card, "Salvo. Código ao vivo no Autenticador acima.", "ok");
          await refreshAllCodes();
        } else {
          removeAuthEntry(id);
          setMsg(card, "Salvo.", "ok");
        }
      } catch (err) {
        setMsg(card, err.message || "Erro ao salvar.", "error");
      }
    }

    document.querySelectorAll(".vault-card").forEach((card) => {
      if (card.dataset.vaultReady === "1") return;
      card.dataset.vaultReady = "1";

      card.querySelector(".vault-save")?.addEventListener("click", () => {
        const login_email = (card.querySelector(".vault-email")?.value || "").trim();
        const password = (card.querySelector(".vault-password")?.value || "").trim();
        const totp_secret = (card.querySelector(".vault-totp")?.value || "").trim();
        if (!password && !totp_secret && login_email === (card.querySelector(".vault-email")?.defaultValue || login_email)) {
          // still allow email-only save
        }
        if (totp_secret && /^\d{6}$/.test(totp_secret.replace(/\s/g, ""))) {
          setMsg(
            card,
            "Cole a chave secreta do Authenticator, não o código de 6 dígitos.",
            "error"
          );
          return;
        }
        const payload = { login_email };
        if (password) payload.password = password;
        if (totp_secret) payload.totp_secret = totp_secret;
        if (!password && !totp_secret && !login_email && card.dataset.hasTotp !== "1") {
          setMsg(card, "Preencha email, senha ou a chave do Authenticator.", "error");
          return;
        }
        saveCard(card, payload);
      });

      card.querySelector(".vault-clear-totp")?.addEventListener("click", () => {
        if (!confirm("Remover Authenticator desta conta?")) return;
        saveCard(card, { clear_totp: true });
      });

      card.querySelector(".vault-clear-password")?.addEventListener("click", () => {
        if (!confirm("Remover senha salva desta conta?")) return;
        saveCard(card, { clear_password: true });
      });
    });

    document.querySelectorAll(".vault-auth-item").forEach((item) => {
      if (item.dataset.copyBound === "1") return;
      item.dataset.copyBound = "1";
      item.addEventListener("click", () => copyAuthCode(item));
    });

    // Poll de códigos (batch) — sem recarregar a página
    if (window.__vaultPoll) clearInterval(window.__vaultPoll);
    refreshAllCodes();
    window.__vaultPoll = setInterval(refreshAllCodes, 1000);

    // Anima o anel entre os fetches
    if (window.__vaultTick) clearInterval(window.__vaultTick);
    window.__vaultTick = setInterval(() => {
      document.querySelectorAll(".vault-auth-item").forEach(updateRing);
    }, 200);
  }

  function initCredsVault() {
    // legado — página dedicada /accounts/vault
  }

  function initIntervalStartCalendar() {
    const grid = document.getElementById("interval-start-grid");
    const dateInput = document.getElementById("interval-start-date");
    const label = document.getElementById("interval-start-label");
    if (!grid || !dateInput) return;

    const months = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"];
    const now = new Date();
    let year = now.getFullYear();
    let month = now.getMonth();
    let selected = dateInput.value || "";

    function isoDay(y, m, d) {
      return y + "-" + String(m + 1).padStart(2, "0") + "-" + String(d).padStart(2, "0");
    }

    function render() {
      grid.innerHTML = "";
      if (label) label.textContent = months[month] + " " + year;
      const firstDow = new Date(year, month, 1).getDay();
      const daysInMonth = new Date(year, month + 1, 0).getDate();
      const todayIso = isoDay(now.getFullYear(), now.getMonth(), now.getDate());
      for (let i = 0; i < firstDow; i++) {
        const empty = document.createElement("div");
        empty.className = "cal-day cal-day--empty";
        grid.appendChild(empty);
      }
      for (let d = 1; d <= daysInMonth; d++) {
        const iso = isoDay(year, month, d);
        const cell = document.createElement("button");
        cell.type = "button";
        cell.className = "cal-day" + (iso === todayIso ? " cal-day--today" : "") + (iso === selected ? " cal-day--selected" : "");
        cell.textContent = String(d);
        cell.addEventListener("click", () => {
          selected = selected === iso ? "" : iso;
          dateInput.value = selected;
          render();
        });
        grid.appendChild(cell);
      }
    }

    document.getElementById("interval-start-prev")?.addEventListener("click", () => {
      month -= 1;
      if (month < 0) { month = 11; year -= 1; }
      render();
    });
    document.getElementById("interval-start-next")?.addEventListener("click", () => {
      month += 1;
      if (month > 11) { month = 0; year += 1; }
      render();
    });
    document.getElementById("interval-start-clear")?.addEventListener("click", () => {
      selected = "";
      dateInput.value = "";
      render();
    });
    render();
  }

  function initCalendarPicker() {
    const grid = document.getElementById("calendar-grid");
    const input = document.getElementById("calendar-days-input");
    const countEl = document.getElementById("cal-count");
    if (!grid || !input) return;

    const selected = new Set();
    const now = new Date();
    const year = now.getFullYear();
    const month = now.getMonth();
    const firstDow = new Date(year, month, 1).getDay();
    const daysInMonth = new Date(year, month + 1, 0).getDate();
    const today = now.getDate();

    function sync() {
      const arr = Array.from(selected).sort((a, b) => a - b);
      input.value = JSON.stringify(arr);
      if (countEl) countEl.textContent = arr.length + " dia(s) selecionado(s)";
    }

    function toggle(day) {
      if (selected.has(day)) selected.delete(day);
      else selected.add(day);
      sync();
      grid.querySelectorAll(".cal-day").forEach((el) => {
        const d = parseInt(el.dataset.day, 10);
        el.classList.toggle("cal-day--selected", selected.has(d));
      });
    }

    for (let i = 0; i < firstDow; i++) {
      const empty = document.createElement("div");
      empty.className = "cal-day cal-day--empty";
      grid.appendChild(empty);
    }
    for (let d = 1; d <= daysInMonth; d++) {
      const cell = document.createElement("button");
      cell.type = "button";
      cell.className = "cal-day" + (d === today ? " cal-day--today" : "");
      cell.dataset.day = String(d);
      cell.textContent = String(d);
      cell.addEventListener("click", () => toggle(d));
      grid.appendChild(cell);
    }

    document.getElementById("cal-select-all")?.addEventListener("click", () => {
      for (let d = 1; d <= daysInMonth; d++) selected.add(d);
      sync();
      grid.querySelectorAll(".cal-day:not(.cal-day--empty)").forEach((el) => {
        el.classList.add("cal-day--selected");
      });
    });
    document.getElementById("cal-clear")?.addEventListener("click", () => {
      selected.clear();
      sync();
      grid.querySelectorAll(".cal-day").forEach((el) => el.classList.remove("cal-day--selected"));
    });

    const sel = document.getElementById("content-type-cal");
    if (sel) {
      sel.remove();
    }
    const storyLinkWrap = document.getElementById("story-link-wrap-cal");
    if (storyLinkWrap) storyLinkWrap.remove();
  }

  function initCalendarTimes() {
    const list = document.getElementById("calendar-times-list");
    const addBtn = document.getElementById("cal-add-time");
    const contentType = document.getElementById("content-type");
    const videoInput = document.getElementById("video-input");
    const help = document.getElementById("calendar-times-help");
    const modeCalendar = document.getElementById("mode-calendar");
    if (!list || !addBtn) return;

    function styleRow(row) {
      row.style.display = "flex";
      row.style.gap = "8px";
      row.style.alignItems = "center";
      row.style.marginTop = "6px";
    }

    function isStory() {
      return contentType?.value === "story";
    }

    function syncRemoveButtons() {
      const rows = list.querySelectorAll(".calendar-time-row");
      rows.forEach((row) => {
        let btn = row.querySelector("[data-remove-time]");
        if (isStory()) {
          if (btn) btn.remove();
          return;
        }
        if (rows.length <= 1) {
          if (btn) btn.remove();
          return;
        }
        if (!btn) {
          btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn btn-sm";
          btn.dataset.removeTime = "1";
          btn.textContent = "Remover";
          btn.addEventListener("click", () => {
            row.remove();
            syncRemoveButtons();
          });
          row.appendChild(btn);
        }
      });
    }

    addBtn.addEventListener("click", () => {
      if (isStory()) return;
      const row = document.createElement("div");
      row.className = "calendar-time-row";
      styleRow(row);
      row.innerHTML = '<input type="time" name="calendar_times" value="14:00">';
      list.appendChild(row);
      syncRemoveButtons();
    });

    function syncStoryTimes() {
      if (!isStory()) {
        addBtn.hidden = false;
        if (help) help.textContent = "Vários horários no mesmo dia (ex.: 10:00, 15:00, 21:00).";
        list.querySelectorAll(".calendar-time-row").forEach(styleRow);
        syncRemoveButtons();
        return;
      }

      addBtn.hidden = true;
      const files = videoInput?.files ? Array.from(videoInput.files) : [];
      const previousTimes = Array.from(
        list.querySelectorAll('input[name="calendar_times"]')
      ).map((input) => input.value);
      list.innerHTML = "";

      if (!files.length) {
        const empty = document.createElement("p");
        empty.className = "muted";
        empty.style.margin = "6px 0 0";
        empty.textContent = "Selecione as mídias para definir um horário para cada Story.";
        list.appendChild(empty);
      } else {
        files.forEach((file, index) => {
          const row = document.createElement("div");
          row.className = "calendar-time-row calendar-time-row--story";
          styleRow(row);

          const media = document.createElement("span");
          media.className = "calendar-story-media";
          media.textContent = `Story ${index + 1}: ${file.name}`;

          const input = document.createElement("input");
          input.type = "time";
          input.name = "calendar_times";
          input.required = Boolean(modeCalendar?.checked);
          input.value = previousTimes[index] || (index === 0 ? "10:00" : "");

          row.append(media, input);
          list.appendChild(row);
        });
      }

      if (help) {
        help.textContent = files.length
          ? `${files.length} Story(s): horário diferente para cada uma · repete nos dias do mês selecionados.`
          : "Ex.: selecione o mês todo + Story 1 às 12:00 e Story 2 às 18:00.";
      }
    }

    videoInput?.addEventListener("change", syncStoryTimes);
    contentType?.addEventListener("change", syncStoryTimes);
    document.querySelectorAll('input[name="schedule_mode"]').forEach((radio) => {
      radio.addEventListener("change", () => {
        list.querySelectorAll('input[name="calendar_times"]').forEach((input) => {
          input.required = Boolean(isStory() && modeCalendar?.checked);
        });
      });
    });
    syncStoryTimes();
  }

  function initLucide(root) {
    if (typeof lucide === "undefined") return;
    const scope = root || document.getElementById("app-content") || document.body;
    const nodes = scope.querySelectorAll("[data-lucide]");
    if (!nodes.length) return;
    try {
      lucide.createIcons({ nodes });
    } catch (_) {
      lucide.createIcons();
    }
  }

  function formatCountShort(n) {
    const v = Number(n || 0);
    if (v >= 1000000) return (v / 1000000).toFixed(1).replace(/\.0$/, "") + "M";
    if (v >= 1000) return (v / 1000).toFixed(1).replace(/\.0$/, "") + "k";
    return String(v);
  }

  function rankRowClass(index) {
    if (index === 1) return " og-rank-row--gold";
    if (index === 2) return " og-rank-row--silver";
    if (index === 3) return " og-rank-row--bronze";
    return "";
  }

  function renderRankDisclosure(players) {
    return players.some((player) => player.is_demo)
      ? '<p class="muted">Inclui atividade de demonstração.</p>'
      : "";
  }

  function renderRankListHtml(players) {
    if (!players || !players.length) {
      return '<div class="og-rank-empty">Nenhum player no ranking ainda hoje.</div>';
    }
    let html = renderRankDisclosure(players) + '<ol class="og-rank-list og-rank-list--card">';
    players.forEach((item, i) => {
      const index = i + 1;
      const rankName = item.username ? ("@" + item.username) : (item.display_name || "?");
      const initial = (item.username || item.display_name || "?")[0].toUpperCase();
      const avatar = item.avatar_url
        ? `<img src="${escapeHtml(item.avatar_url)}" alt="" class="og-rank-avatar-img">`
        : escapeHtml(initial);
      const gold = index === 1 ? " og-rank-avatar--gold" : "";
      html +=
        `<li class="og-rank-row${rankRowClass(index)}">` +
        `<div class="og-rank-avatar${item.avatar_url ? " og-rank-avatar--photo" : ""}${gold}">${avatar}</div>` +
        `<div class="og-rank-info"><strong>${escapeHtml(rankName)} <span class="og-rank-badge">#${index}</span></strong>` +
        `<span class="og-rank-tier">${escapeHtml(item.tier || "")}</span></div>` +
        `<div class="og-rank-score-stack"><span class="og-rank-score-pill">${item.posts_today}</span></div>` +
        "</li>";
    });
    html += "</ol>";
    return html;
  }

  function renderRankModalHtml(players, myRank) {
    if (!players || !players.length) {
      return '<div class="og-rank-empty">Sem publicações hoje.</div>' + renderRankYouHtml(myRank);
    }
    const p1 = players[0];
    const p2 = players[1] || null;
    const p3 = players[2] || null;
    const slot = (player, pos, extra) => {
      if (!player && pos !== 1) {
        return `<div class="rank-podium-slot rank-podium-slot--${pos} is-empty"><div class="rank-podium-block"><span>${pos}</span></div></div>`;
      }
      const podiumName = player.username ? ("@" + player.username) : (player.display_name || "?");
      const av = player.avatar_url
        ? `<img src="${escapeHtml(player.avatar_url)}" alt="">`
        : escapeHtml((player.username || player.display_name || "?")[0].toUpperCase());
      const crown = pos === 1 ? '<span class="rank-podium-crown" aria-hidden="true"><i data-lucide="crown"></i></span>' : "";
      const gold = pos === 1 ? " rank-podium-avatar--gold" : "";
      return (
        `<div class="rank-podium-slot rank-podium-slot--${pos}${extra || ""}">` +
        crown +
        `<div class="rank-podium-avatar${gold}${player.avatar_url ? " has-photo" : ""}">${av}</div>` +
        `<strong>${escapeHtml(podiumName)}</strong>` +
        `<span class="rank-podium-tier">${escapeHtml(player.tier || "")}</span>` +
        `<span class="rank-podium-score">${player.posts_today} posts</span>` +
        `<div class="rank-podium-block"><span>${pos}</span></div></div>`
      );
    };
    let html = renderRankDisclosure(players) + '<div class="rank-podium">' + slot(p2, 2, "") + slot(p1, 1, "") + slot(p3, 3, "") + "</div>";
    if (players.length > 3) {
      html += '<ol class="rank-modal-list">';
      players.slice(3).forEach((item, i) => {
        const pos = i + 4;
        const rankName = item.username ? ("@" + item.username) : (item.display_name || "?");
        const initial = (item.username || item.display_name || "?")[0].toUpperCase();
        const av = item.avatar_url
          ? `<img src="${escapeHtml(item.avatar_url)}" alt="" class="og-rank-avatar-img">`
          : escapeHtml(initial);
        html +=
          "<li><span class=\"rank-modal-pos\">" + pos + "</span>" +
          `<div class="og-rank-avatar${item.avatar_url ? " og-rank-avatar--photo" : ""}">${av}</div>` +
          `<div class="og-rank-info"><strong>${escapeHtml(rankName)}</strong><span class="og-rank-tier">${escapeHtml(item.tier || "")}</span></div>` +
          `<div class="og-rank-score-stack"><span class="og-rank-score-pill">${item.posts_today}</span></div></li>`;
      });
      html += "</ol>";
    }
    html += renderRankYouHtml(myRank);
    return html;
  }

  function renderRankYouHtml(myRank) {
    let body = "<strong>Sem publicações hoje</strong>";
    if (myRank && myRank.rank) {
      body = `<strong>#${myRank.rank} · ${myRank.post_count} posts</strong>`;
    }
    return `<div class="rank-modal-you"><span>SUA POSIÇÃO HOJE</span>${body}</div>`;
  }

  async function loadDashboardRank() {
    const listMount = document.getElementById("rank-list-mount");
    const modalMount = document.getElementById("rank-modal-mount");
    if (!listMount) return;
    try {
      const res = await fetch("/api/dashboard/rank");
      if (!res.ok) throw new Error("fail");
      const data = await res.json();
      listMount.innerHTML = renderRankListHtml(data.top_players || []);
      if (modalMount) {
        modalMount.innerHTML = renderRankModalHtml(data.top_players || [], data.my_rank);
      }
      try { if (window.lucide) lucide.createIcons(); } catch (_) {}
    } catch (_) {
      listMount.innerHTML = '<div class="og-rank-empty">Ranking indisponível agora.</div>';
      if (modalMount) {
        modalMount.innerHTML = '<div class="og-rank-empty">Ranking indisponível agora.</div>';
      }
    }
  }

  let dashActivityCleanup = null;
  let dashPanelAbort = null;

  function stopPageRuntime() {
    if (dashPanelAbort) {
      try { dashPanelAbort.abort(); } catch (_) {}
      dashPanelAbort = null;
    }
    stopDashboardViewsRefresh();
    if (typeof dashActivityCleanup === "function") {
      try { dashActivityCleanup(); } catch (_) {}
      dashActivityCleanup = null;
    }
    if (window.__vaultPoll) {
      clearInterval(window.__vaultPoll);
      window.__vaultPoll = null;
    }
    if (window.__vaultTick) {
      clearInterval(window.__vaultTick);
      window.__vaultTick = null;
    }
    stopIb2CardBeams(document);
    if (window.__pageInitRaf) {
      cancelAnimationFrame(window.__pageInitRaf);
      window.__pageInitRaf = 0;
    }
  }

  let dashViewsRefreshTimer = 0;
  let dashViewsRefreshLeft = 0;
  let dashViewsRefreshArmed = false;

  function stopDashboardViewsRefresh() {
    dashViewsRefreshLeft = 0;
    dashViewsRefreshArmed = false;
    if (dashViewsRefreshTimer) {
      clearTimeout(dashViewsRefreshTimer);
      dashViewsRefreshTimer = 0;
    }
  }

  function refreshDashboardViewsIfPending(doc) {
    const pending = doc?.querySelector?.('[data-views-pending="1"]');
    if (!pending) {
      stopDashboardViewsRefresh();
      return;
    }
    if (!dashViewsRefreshArmed) {
      dashViewsRefreshArmed = true;
      dashViewsRefreshLeft = 4;
    }
    if (dashViewsRefreshLeft <= 0 || dashViewsRefreshTimer) return;
    dashViewsRefreshTimer = window.setTimeout(() => {
      dashViewsRefreshTimer = 0;
      dashViewsRefreshLeft -= 1;
      if (!document.querySelector(".ib2[data-dash-lazy]")) return;
      hydrateDashboardPanel();
    }, 3500);
  }

  async function hydrateDashboardPanel() {
    const root = document.querySelector(".ib2[data-dash-lazy='1']");
    if (!root) return;
    if (dashPanelAbort) {
      try { dashPanelAbort.abort(); } catch (_) {}
    }
    dashPanelAbort = typeof AbortController !== "undefined" ? new AbortController() : null;
    const days = root.getAttribute("data-chart-days") || "1";
    const mounts = {
      kpi: document.getElementById("dash-kpi-mount"),
      chart: document.getElementById("dash-chart-mount"),
      live: document.getElementById("dash-live-mount"),
      activity: document.getElementById("dash-activity-mount"),
      problems: document.getElementById("dash-problems-mount"),
      accounts: document.getElementById("dash-accounts-mount"),
      failures: document.getElementById("dash-failures-mount"),
    };
    try {
      let res = null;
      let lastErr = null;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        try {
          res = await fetch("/api/dashboard/panel?days=" + encodeURIComponent(days), {
            credentials: "same-origin",
            headers: { "X-Requested-With": "fetch" },
            signal: dashPanelAbort ? dashPanelAbort.signal : undefined,
          });
          if (res.ok) break;
          lastErr = new Error(String(res.status));
          if (res.status < 500 && res.status !== 429) throw lastErr;
        } catch (err) {
          if (err && err.name === "AbortError") throw err;
          lastErr = err;
        }
        if (attempt < 2) {
          await new Promise((resolve) => setTimeout(resolve, 400 * (attempt + 1)));
        }
      }
      if (!res || !res.ok) throw lastErr || new Error("panel");
      const html = await res.text();
      if (!document.body.contains(root)) return;
      const doc = new DOMParser().parseFromString(html, "text/html");
      Object.keys(mounts).forEach((key) => {
        const mount = mounts[key];
        const source = doc.querySelector('[data-dash-mount="' + key + '"]');
        if (!mount || !source) return;
        mount.innerHTML = source.innerHTML;
        if (key === "activity") {
          const card = document.getElementById("dashActivityCard");
          if (card) {
            card.dataset.latestId = source.getAttribute("data-latest-id") || "0";
            card.dataset.bound = "0";
          }
        }
      });
      root.dataset.dashLazy = "0";
      initLucide(root);
      initDashChart();
      initDashActivityFeed();
      refreshDashboardViewsIfPending(doc);
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (!document.body.contains(root)) return;
      const kpi = mounts.kpi;
      if (kpi) {
        kpi.innerHTML = '<div class="og-empty">Não foi possível carregar o painel agora.</div>';
      }
    }
  }

  function initDashActivityFeed() {
    if (typeof dashActivityCleanup === "function") {
      try { dashActivityCleanup(); } catch (_) {}
      dashActivityCleanup = null;
    }
    const card = document.getElementById("dashActivityCard");
    const feed = document.getElementById("dashActivityFeed");
    if (!card || !feed) return;
    if (card.dataset.demo === "1") return;
    if (card.dataset.bound === "1") return;
    card.dataset.bound = "1";

    const emptyEl = document.getElementById("dashActivityEmpty");
    const MAX_ITEMS = 12;
    let latest = Number(card.dataset.latestId || 0) || 0;
    let es = null;
    let pollTimer = null;
    let destroyed = false;

    const statusLabel = (s) =>
      ({ success: "Sucesso", failed: "Erro", skipped: "Ignorada" }[s] || s);
    const statusIcon = (s) =>
      ({ success: "check", failed: "x", skipped: "minus" }[s] || "minus");
    const badgeClass = (s) =>
      ({ success: "badge-green", failed: "badge-red", skipped: "badge-yellow" }[s] || "badge-yellow");

    function trimFeed() {
      while (feed.children.length > MAX_ITEMS) {
        feed.removeChild(feed.lastElementChild);
      }
    }

    function buildItem(item) {
      const li = document.createElement("li");
      li.className = "og-timeline-item log-row-new";
      li.dataset.logId = String(item.id);
      const when = item.created_at
        ? new Date(item.created_at).toLocaleString("pt-BR", {
            day: "2-digit",
            month: "2-digit",
            hour: "2-digit",
            minute: "2-digit",
          }).replace(",", "")
        : "";
      const err =
        item.status === "failed" && item.error
          ? " — " + escapeHtml(String(item.error))
          : "";
      const st = item.status || "skipped";
      li.innerHTML =
        '<span class="og-timeline-icon og-timeline-icon--' +
        escapeHtml(st) +
        '"><i data-lucide="' +
        statusIcon(st) +
        '"></i></span>' +
        '<div class="og-timeline-body"><strong>' +
        '<span class="ig-handle">@' +
        escapeHtml(item.username || "?") +
        "</span>" +
        (item.automation ? " · " + escapeHtml(item.automation) : "") +
        "</strong><span>" +
        escapeHtml(when) +
        err +
        "</span></div>" +
        '<span class="og-badge og-timeline-badge ' +
        badgeClass(st) +
        '">' +
        statusLabel(st) +
        "</span>";
      return li;
    }

    function prependItems(items) {
      if (!items.length) return;
      if (emptyEl) {
        emptyEl.hidden = true;
        emptyEl.remove();
      }
      feed.hidden = false;
      const ordered = items.slice().sort((a, b) => a.id - b.id);
      for (const item of ordered) {
        if (feed.querySelector('[data-log-id="' + item.id + '"]')) continue;
        feed.prepend(buildItem(item));
        latest = Math.max(latest, item.id);
      }
      card.dataset.latestId = String(latest);
      trimFeed();
      try {
        if (window.lucide) lucide.createIcons({ nodes: [feed] });
      } catch (_) {}
    }

    function ingest(items) {
      if (!items || !items.length) return;
      const fresh = items.filter(
        (it) => it && it.id && !feed.querySelector('[data-log-id="' + it.id + '"]')
      );
      if (!fresh.length) return;
      prependItems(fresh);
    }

    async function pollOnce() {
      if (destroyed) return;
      try {
        const res = await fetch("/api/logs/latest?since_id=" + latest, {
          headers: { "X-Requested-With": "fetch" },
        });
        if (!res.ok) return;
        const data = await res.json();
        ingest(data.items || []);
        if (data.latest_id) latest = Math.max(latest, Number(data.latest_id) || 0);
      } catch (_) {}
    }

    function startPollFallback() {
      if (pollTimer) return;
      pollTimer = setInterval(pollOnce, 4000);
    }

    function startSSE() {
      if (typeof EventSource === "undefined") {
        startPollFallback();
        return;
      }
      try {
        es = new EventSource("/api/logs/stream?since_id=" + latest);
      } catch (_) {
        startPollFallback();
        return;
      }
      es.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data || "{}");
          ingest(data.items || []);
          if (data.latest_id) latest = Math.max(latest, Number(data.latest_id) || 0);
        } catch (_) {}
      };
      es.addEventListener("bye", () => {
        try { es.close(); } catch (_) {}
        es = null;
        if (!destroyed) startSSE();
      });
      es.onerror = () => {
        try { es.close(); } catch (_) {}
        es = null;
        if (!destroyed) startPollFallback();
      };
    }

    const onGone = () => {
      destroyed = true;
      card.dataset.bound = "0";
      if (es) {
        try { es.close(); } catch (_) {}
        es = null;
      }
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };
    dashActivityCleanup = onGone;
    window.addEventListener("pagehide", onGone, { once: true });

    startSSE();
  }

  function initOgDashboard() {
    const tooltip = document.getElementById("og-chart-tooltip");
    const chartWrap = document.getElementById("og-line-chart");
    const chartDots = Array.from(document.querySelectorAll(".og-chart-dot"));

    function showChartTip(dot) {
      if (!tooltip || !chartWrap || !dot) return;
      tooltip.textContent = dot.dataset.tip || "";
      tooltip.style.opacity = "1";
      const wr = chartWrap.getBoundingClientRect();
      const dr = dot.getBoundingClientRect();
      tooltip.style.left = (dr.left - wr.left + dr.width / 2) + "px";
      tooltip.style.top = (dr.top - wr.top - 36) + "px";
    }

    function hideChartTip() {
      if (tooltip) tooltip.style.opacity = "0";
    }

    if (chartWrap && chartDots.length) {
      chartWrap.addEventListener("mousemove", (e) => {
        const wr = chartWrap.getBoundingClientRect();
        const x = e.clientX;
        let best = null;
        let bestDist = Infinity;
        chartDots.forEach((dot) => {
          const dr = dot.getBoundingClientRect();
          const cx = dr.left + dr.width / 2;
          const dist = Math.abs(cx - x);
          if (dist < bestDist) {
            bestDist = dist;
            best = dot;
          }
        });
        // Só mostra se o mouse está dentro da área horizontal do gráfico
        if (best && x >= wr.left && x <= wr.right) showChartTip(best);
      });
      chartWrap.addEventListener("mouseleave", hideChartTip);
    }

    document.querySelectorAll(".og-bar-fill").forEach((bar, i) => {
      bar.style.animationDelay = (i * 0.06) + "s";
    });

    document.querySelectorAll(".og-rank-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        const target = tab.dataset.rankTab;
        if (!target) return;
        document.querySelectorAll(".og-rank-tab").forEach((t) => {
          const active = t.dataset.rankTab === target;
          t.classList.toggle("active", active);
          t.setAttribute("aria-selected", active ? "true" : "false");
        });
        document.querySelectorAll(".og-rank-panel").forEach((panel) => {
          const show = panel.id === `rank-panel-${target}`;
          panel.hidden = !show;
          panel.classList.toggle("active", show);
        });
      });
    });

    const rankModal = document.getElementById("rankModal");
    const rankEye = document.getElementById("rankEyeBtn");
    const rankClose = document.getElementById("rankModalClose");
    const openRankModal = () => {
      if (!rankModal) return;
      if (typeof rankModal.showModal === "function") rankModal.showModal();
      else rankModal.setAttribute("open", "");
      try { if (window.lucide) lucide.createIcons(); } catch (_) {}
    };
    const closeRankModal = () => {
      if (!rankModal) return;
      if (typeof rankModal.close === "function") rankModal.close();
      else rankModal.removeAttribute("open");
    };
    rankEye?.addEventListener("click", openRankModal);
    rankClose?.addEventListener("click", closeRankModal);
    rankModal?.addEventListener("click", (e) => {
      if (e.target === rankModal) closeRankModal();
    });
    loadDashboardRank();
    initDashChart();
    if (document.querySelector(".ib2[data-dash-lazy='1']")) {
      hydrateDashboardPanel();
    } else {
      initDashActivityFeed();
    }
  }

  function initDashChart() {
    const mount = document.getElementById("dash-chart-mount");
    if (!mount || mount.dataset.chartBound === "1") return;
    mount.dataset.chartBound = "1";

    function clearChartHover(canvas) {
      if (!canvas) return;
      canvas.querySelectorAll(".ib2-chart-dot.is-active, .ib2-chart-prev-dot.is-active").forEach((dot) => {
        dot.classList.remove("is-active");
      });
      const guide = canvas.querySelector(".ib2-chart-hover");
      if (guide) guide.setAttribute("hidden", "");
    }

    mount.addEventListener("mousemove", (event) => {
      const tip = mount.querySelector(".ib2-chart-tooltip");
      const canvas = mount.querySelector(".ib2-chart-canvas");
      const svg = canvas && canvas.querySelector(".ib2-chart-svg");
      if (!tip || !canvas || !svg) return;
      const dots = Array.from(canvas.querySelectorAll(".ib2-chart-dot"));
      if (!dots.length) {
        tip.hidden = true;
        clearChartHover(canvas);
        return;
      }
      const svgRect = svg.getBoundingClientRect();
      if (event.clientY < svgRect.top - 8 || event.clientY > svgRect.bottom + 28) {
        tip.hidden = true;
        clearChartHover(canvas);
        return;
      }
      const x = ((event.clientX - svgRect.left) / Math.max(svgRect.width, 1)) * 700;
      let dot = dots[0];
      let best = Math.abs(Number(dot.getAttribute("cx")) - x);
      dots.forEach((item) => {
        const dist = Math.abs(Number(item.getAttribute("cx")) - x);
        if (dist < best) {
          best = dist;
          dot = item;
        }
      });
      clearChartHover(canvas);
      dot.classList.add("is-active");
      const prevDots = canvas.querySelectorAll(".ib2-chart-prev-dot");
      const prevDot = prevDots[dots.indexOf(dot)];
      if (prevDot) prevDot.classList.add("is-active");
      const guide = canvas.querySelector(".ib2-chart-hover");
      if (guide) {
        const cx = dot.getAttribute("cx") || "0";
        guide.removeAttribute("hidden");
        guide.setAttribute("x1", cx);
        guide.setAttribute("x2", cx);
      }
      const now = Number(dot.getAttribute("data-now") || 0);
      const prev = Number(dot.getAttribute("data-prev") || 0);
      const timeEl = tip.querySelector(".ib2-chart-tooltip__time");
      const rows = tip.querySelectorAll(".ib2-chart-tooltip__row b");
      if (timeEl) timeEl.textContent = dot.getAttribute("data-label") || "";
      if (rows[0]) rows[0].textContent = String(now);
      if (rows[1]) rows[1].textContent = String(prev);
      tip.hidden = false;
      const rect = canvas.getBoundingClientRect();
      const tipW = tip.offsetWidth || 160;
      const left = Math.min(rect.width - tipW - 8, Math.max(8, event.clientX - rect.left + 14));
      const top = Math.max(8, event.clientY - rect.top - tip.offsetHeight - 12);
      tip.style.left = left + "px";
      tip.style.top = top + "px";
    });
    mount.addEventListener("mouseleave", () => {
      const tip = mount.querySelector(".ib2-chart-tooltip");
      if (tip) tip.hidden = true;
      clearChartHover(mount.querySelector(".ib2-chart-canvas"));
    });
  }

  const directUploadConcurrency = 6;

  async function fetchStep(label, url, options) {
    try {
      return await fetch(url, options);
    } catch (err) {
      const offline = typeof navigator !== "undefined" && navigator.onLine === false;
      const e = new Error(
        offline
          ? `Sem internet durante: ${label}. Reconecte e tente de novo.`
          : `Conexão caiu durante: ${label}. Tente de novo em instantes.`
      );
      e.network = true;
      e.cause = err;
      throw e;
    }
  }

  const sleepMs = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function postVideoViaServer(automationId, file) {
    let lastError;
    for (let attempt = 1; attempt <= 3; attempt += 1) {
      const data = new FormData();
      data.append("videos", file);
      let res;
      try {
        res = await fetch(`/automations/${automationId}/upload-batch`, {
          method: "POST",
          body: data,
          headers: { "X-Requested-With": "fetch" },
        });
      } catch (err) {
        lastError = new Error("Conexão caiu");
        if (attempt < 3) await sleepMs(attempt * 1500);
        continue;
      }
      const payload = await res.json().catch(() => ({}));
      if (res.ok && !payload.error) return payload;
      lastError = new Error(payload.error || `Servidor respondeu HTTP ${res.status}`);
      // 4xx (limite de mídias, arquivo inválido) não melhora tentando de novo.
      if (res.status >= 400 && res.status < 500 && res.status !== 408 && res.status !== 429) {
        lastError.fatal = true;
        throw lastError;
      }
      if (attempt < 3) await sleepMs(attempt * 1500);
    }
    throw lastError || new Error("Falha ao enviar pelo servidor");
  }

  /** Envia todos os vídeos; um que falha não derruba os outros. */
  async function uploadReelFiles(automationId, files, onProgress) {
    const failed = [];
    let total = 0;
    let done = 0;
    const tick = () => { done += 1; if (onProgress) onProgress(done, files.length); };

    async function viaServer(list) {
      let next = 0;
      let fatal = null;
      const workers = Array.from({ length: Math.min(3, list.length) }, async () => {
        while (next < list.length && !fatal) {
          const file = list[next];
          next += 1;
          try {
            const result = await postVideoViaServer(automationId, file);
            total = result.total || total;
          } catch (err) {
            failed.push({ name: file.name, error: err.message });
            if (err.fatal) fatal = err;
          }
          tick();
        }
      });
      await Promise.all(workers);
      if (fatal) {
        list.slice(next).forEach((f) => failed.push({ name: f.name, error: fatal.message }));
      }
    }

    const presignResponse = await fetchStep("preparar envio dos vídeos", `/automations/${automationId}/direct-upload-urls`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Requested-With": "fetch" },
      body: JSON.stringify({
        files: files.map((file) => ({ name: file.name, size: file.size, type: file.type })),
      }),
    });
    const presign = await presignResponse.json().catch(() => ({}));
    if (presignResponse.status === 409 && presign.fallback) {
      await viaServer(files);
      return { total, failed, saved: files.length - failed.length };
    }
    if (!presignResponse.ok || presign.error || !Array.isArray(presign.uploads)) {
      throw new Error(presign.error || "Não foi possível preparar o upload dos vídeos.");
    }

    const okIndexes = [];
    const retryList = [];
    let next = 0;
    const workers = Array.from({ length: Math.min(directUploadConcurrency, files.length) }, async () => {
      while (next < files.length) {
        const index = next;
        next += 1;
        const upload = presign.uploads[index];
        let ok = false;
        for (let attempt = 1; attempt <= 4 && !ok; attempt += 1) {
          try {
            // A URL assinada vai direto ao storage, sem os cabeçalhos internos do painel.
            const response = await _fetch(upload.url, {
              method: "PUT",
              credentials: "omit",
              headers: { "Content-Type": upload.content_type },
              body: files[index],
            });
            ok = response.ok;
          } catch (_) {
            ok = false;
          }
          if (!ok && attempt < 4) await sleepMs(attempt * 1000);
        }
        if (ok) {
          okIndexes.push(index);
          tick();
        } else {
          retryList.push(files[index]);
        }
      }
    });
    await Promise.all(workers);

    okIndexes.sort((a, b) => a - b);
    if (okIndexes.length) {
      const body = JSON.stringify({
        uploads: okIndexes.map((i) => ({ key: presign.uploads[i].key, name: presign.uploads[i].name })),
      });
      let registered = null;
      for (let attempt = 1; attempt <= 3 && !registered; attempt += 1) {
        let res = null;
        try {
          res = await fetch(`/automations/${automationId}/register-direct-uploads`, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-Requested-With": "fetch" },
            body,
          });
        } catch (_) {
          res = null;
        }
        if (res) {
          const j = await res.json().catch(() => ({}));
          if (res.ok && !j.error) {
            registered = j;
            break;
          }
          if (res.status >= 400 && res.status < 500) {
            throw new Error(j.error || "Não foi possível registrar os vídeos.");
          }
        }
        if (attempt < 3) await sleepMs(attempt * 1500);
      }
      if (!registered) throw new Error("Os vídeos subiram, mas a conexão caiu ao registrar a playlist. Tente de novo.");
      total = registered.total || total;
    }

    if (retryList.length) await viaServer(retryList);
    return { total, failed, saved: files.length - failed.length };
  }

  function uploadFailureText(result, totalFiles) {
    const names = result.failed.slice(0, 8).map((f) => "• " + f.name).join("\n");
    const more = result.failed.length > 8 ? `\n… e mais ${result.failed.length - 8}` : "";
    const reason = result.failed[0] ? `\n\nMotivo: ${result.failed[0].error}` : "";
    return `Subiram ${result.saved} de ${totalFiles} vídeos. Estes não subiram:\n${names}${more}${reason}\n\nAdicione os que faltaram pela tela Editar da automação.`;
  }

  function mediaQuotaFromForm(form) {
    if (form.dataset.reelVideosLimit === "") {
      return { limit: Infinity, remaining: Infinity };
    }
    const limit = parseInt(form.dataset.reelVideosLimit || "150", 10);
    const remaining = parseInt(form.dataset.reelVideosRemaining || "150", 10);
    return { limit, remaining };
  }

  function initAutomationForm() {
    const form = document.getElementById("automation-form");
    if (!form) return;

    const contentType = document.getElementById("content-type");
    const videoInput = document.getElementById("video-input");
    const videoName = document.getElementById("video-file-name");
    const videoList = document.getElementById("video-file-list");
    const submitBtn = document.getElementById("submit-btn");

    const videoExt = /\.(mp4|mov|webm|m4v|mkv)$/i;
    const imageExt = /\.(jpe?g|png|webp)$/i;
    const { limit: reelVideosLimit, remaining: maxReelFiles } = mediaQuotaFromForm(form);

    function filesTotalMb(files) {
      return Math.round(files.reduce((s, f) => s + f.size, 0) / 1024 / 1024 * 10) / 10;
    }

    function setSubmitState(disabled, text) {
      if (!submitBtn) return;
      submitBtn.disabled = disabled;
      submitBtn.textContent = text;
    }

    async function postForm(url, data, label) {
      const res = await fetchStep(label, url, {
        method: "POST",
        body: data,
        headers: { Accept: "application/json", "X-Requested-With": "fetch" },
      });
      const payload = await res.json().catch(() => null);
      if (res.ok && payload?.ok === true) return payload;
      const detail = typeof payload?.detail === "string" ? payload.detail : "";
      let message;
      if (res.status === 401 || (res.redirected && new URL(res.url).pathname === "/login") || payload?.error === "csrf_invalid") {
        message = "Sua sessão precisa ser renovada. Abra o painel em outra aba, entre novamente e recarregue este formulário.";
      } else if (res.status === 413) {
        message = "O envio excedeu o tamanho aceito pelo servidor. Verifique o tamanho das imagens de capa.";
      } else if (detail === "database_busy" || detail === "database_unavailable") {
        message = "O banco de dados está temporariamente indisponível. Tente novamente em instantes.";
      } else {
        message = (typeof payload?.error === "string" && payload.error) || detail ||
          (res.ok ? "O servidor não confirmou o envio." : `O servidor respondeu com HTTP ${res.status}.`);
      }
      throw new Error(`Não foi possível ${label}. ${message}`);
    }

    function draftFormData() {
      const data = new FormData();
      const nameField = form.querySelector('[name="name"]');
      data.append("name", (nameField?.value || "").trim() || "Reels");
      ["content_type", "caption", "story_link", "story_sticker_text", "interval_minutes", "jitter_minutes", "posts_per_batch", "rest_minutes", "stagger_min_minutes", "stagger_max_minutes", "loop_max"].forEach((name) => {
        const field = form.querySelector(`[name="${name}"]`);
        if (field) data.append(name, field.value || "");
      });
      const mode = form.querySelector('[name="schedule_mode"]:checked');
      data.append("schedule_mode", mode ? mode.value : "recurring");
      if (mode && mode.value === "calendar") {
        const calDays = form.querySelector('[name="calendar_days"]');
        data.append("calendar_days", calDays ? calDays.value || "[]" : "[]");
        form.querySelectorAll('[name="calendar_times"]').forEach((field) => {
          if (field.value) data.append("calendar_times", field.value);
        });
      }
      if (!mode || mode.value === "recurring") {
        const startDate = form.querySelector('[name="interval_start_date"]');
        const startTime = form.querySelector('[name="interval_start_time"]');
        if (startDate && startDate.value) data.append("interval_start_date", startDate.value);
        if (startTime && startTime.value) data.append("interval_start_time", startTime.value);
      }
      const jitter = form.querySelector('[name="jitter_enabled"]');
      if (jitter && jitter.checked) data.append("jitter_enabled", "1");
      const stagger = form.querySelector('[name="stagger_enabled"]');
      if (stagger && stagger.checked) data.append("stagger_enabled", "1");
      const loop = form.querySelector('[name="loop_enabled"]');
      if (loop && loop.checked) data.append("loop_enabled", "1");
      form.querySelectorAll('[name="account_ids"]:checked').forEach((field) => {
        data.append("account_ids", field.value);
      });
      const thumb = form.querySelector('[name="thumb"]');
      if (thumb?.files?.[0]) data.append("thumb", thumb.files[0]);
      const camuEnabled = form.querySelector('#camouflage-enabled');
      if (camuEnabled && camuEnabled.checked) {
        data.append("camouflage_enabled", "1");
        const camuCover = form.querySelector('[name="camouflage_cover"]');
        if (camuCover?.files?.[0]) data.append("camouflage_cover", camuCover.files[0]);
        const camuOpacity = form.querySelector('[name="camouflage_opacity_pct"]');
        if (camuOpacity) data.append("camouflage_opacity_pct", camuOpacity.value || "25");
      }
      return data;
    }

    async function submitReelsInBatches(files) {
      setSubmitState(true, "Criando rascunho…");
      const draft = await postForm("/automations/new/reel-draft", draftFormData(), "criar rascunho da automação");
      const automationId = draft.automation_id;
      if (!Number.isSafeInteger(automationId) || automationId <= 0) {
        throw new Error("O servidor não confirmou o número do rascunho. Confira a aba Automações.");
      }
      const result = await uploadReelFiles(automationId, files, (done, totalFiles) => {
        setSubmitState(true, `Enviando vídeos: ${done}/${totalFiles}…`);
        if (videoName) {
          videoName.textContent = `Enviando vídeos: ${done}/${totalFiles}`;
          videoName.style.color = "var(--green, #22c55e)";
        }
      });
      if (!result.saved) {
        throw new Error(uploadFailureText(result, files.length));
      }
      if (result.failed.length) {
        alert(uploadFailureText(result, files.length));
      }
      setSubmitState(true, "Finalizando rascunho…");
      let finished;
      try {
        finished = await postForm(`/automations/${automationId}/upload-finish`, new FormData(), "finalizar automação");
      } catch (err) {
        alert(`${err.message}\n\nOs vídeos já estão salvos na automação #${automationId}. Confira o status na aba Automações antes de criar outra.`);
        window.location.href = "/automations";
        return;
      }
      window.location.href = finished.redirect || "/automations?ok=draft";
    }

    function updateVideoLabel() {
      const files = videoInput?.files ? Array.from(videoInput.files) : [];
      const isReel = contentType?.value === "reel";
      const countInput = document.getElementById("video-count-input");
      if (countInput) countInput.value = String(files.length);
      if (!videoName) return;
      if (!files.length) {
        videoName.textContent = isReel
          ? "Nenhum vídeo selecionado — escolha um ou mais .mp4"
          : "Nenhum arquivo selecionado";
        videoName.style.color = "var(--red, #ef4444)";
        if (videoList) videoList.style.display = "none";
        return;
      }
      if (isReel) {
        const bad = files.filter((f) => !videoExt.test(f.name));
        if (bad.length) {
          videoName.textContent = "Arquivo inválido: " + bad.map((f) => f.name).join(", ") + " — use .mp4";
          videoName.style.color = "var(--red, #ef4444)";
        } else if (maxReelFiles <= 0) {
          videoName.textContent = "Limite de " + reelVideosLimit + " vídeos Reels atingido nesta conta. Apague vídeos antigos para liberar espaço.";
          videoName.style.color = "var(--red, #ef4444)";
        } else if (files.length > maxReelFiles) {
          videoName.textContent = "Limite: no máximo " + maxReelFiles + " vídeo(s) agora (" + reelVideosLimit + " no total por conta).";
          videoName.style.color = "var(--red, #ef4444)";
        } else {
          const mb = filesTotalMb(files);
          videoName.textContent = files.length + " vídeo(s) — " + mb + " MB total";
          videoName.style.color = "var(--green, #22c55e)";
        }
        if (videoList) {
          videoList.innerHTML = files.map((f, i) =>
            "<li>" + escapeHtml(f.name) +
            ' <button type="button" class="btn btn-sm" data-remove-picked="' + i + '" title="Remover este vídeo">×</button></li>'
          ).join("");
          videoList.style.display = "block";
        }
      } else {
        const isPhoto = contentType?.value === "photo";
        if (isPhoto) {
          const bad = files.filter((f) => !imageExt.test(f.name));
          if (bad.length) {
            videoName.textContent = "Arquivo inválido: " + bad.map((f) => f.name).join(", ") + " — use .jpg/.png";
            videoName.style.color = "var(--red, #ef4444)";
          } else if (maxReelFiles <= 0) {
            videoName.textContent = "Limite de " + reelVideosLimit + " fotos/vídeos atingido. Apague mídias antigas para liberar espaço.";
            videoName.style.color = "var(--red, #ef4444)";
          } else if (files.length > maxReelFiles) {
            videoName.textContent = "Limite: no máximo " + maxReelFiles + " foto(s) agora (" + reelVideosLimit + " no total por conta).";
            videoName.style.color = "var(--red, #ef4444)";
          } else {
            videoName.textContent = files.length === 1
              ? files[0].name
              : files.length + " foto(s) selecionada(s)";
            videoName.style.color = "var(--green, #22c55e)";
          }
          if (videoList) {
            videoList.innerHTML = files.map((f) => "<li>" + escapeHtml(f.name) + "</li>").join("");
            videoList.style.display = files.length > 1 ? "block" : "none";
          }
        } else {
        videoName.textContent = files[0].name;
        videoName.style.color = "var(--green, #22c55e)";
        if (videoList && contentType?.value === "story") {
          videoName.textContent = files.length === 1
            ? files[0].name
            : files.length + " Stories selecionados — um por horário";
          videoList.innerHTML = files.map((f) => "<li>" + escapeHtml(f.name) + "</li>").join("");
          videoList.style.display = files.length > 1 ? "block" : "none";
        } else if (videoList) {
          videoList.style.display = "none";
        }
        }
      }
    }

    // O input nativo troca a seleção a cada abertura; para Reels/fotos as escolhas somam.
    let pickedFiles = [];
    const pickedKey = (f) => `${f.name}|${f.size}|${f.lastModified}`;
    const accumulates = () => contentType?.value === "reel" || contentType?.value === "photo";

    function applyPicked() {
      const dt = new DataTransfer();
      pickedFiles.forEach((f) => dt.items.add(f));
      videoInput.files = dt.files;
    }

    videoInput?.addEventListener("change", () => {
      const fresh = Array.from(videoInput.files || []);
      if (accumulates() && typeof DataTransfer !== "undefined") {
        const seen = new Set(pickedFiles.map(pickedKey));
        fresh.forEach((f) => {
          if (!seen.has(pickedKey(f))) {
            pickedFiles.push(f);
            seen.add(pickedKey(f));
          }
        });
        try {
          applyPicked();
        } catch (_) {
          pickedFiles = fresh;
        }
      } else {
        pickedFiles = fresh;
      }
      updateVideoLabel();
    });

    videoList?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-remove-picked]");
      if (!btn) return;
      e.preventDefault();
      const idx = Number(btn.dataset.removePicked);
      pickedFiles = Array.from(videoInput.files || []);
      pickedFiles.splice(idx, 1);
      try {
        applyPicked();
      } catch (_) {}
      updateVideoLabel();
      document.dispatchEvent(new CustomEvent("automation-media-changed"));
    });

    document.addEventListener("automation-media-changed", updateVideoLabel);
    updateVideoLabel();

    form.addEventListener("submit", async (e) => {
      const files = videoInput?.files ? Array.from(videoInput.files) : [];
      const isReel = contentType?.value === "reel";
      const isPhoto = contentType?.value === "photo";
      if (!files.length) {
        e.preventDefault();
        alert(isReel
          ? "Selecione pelo menos um vídeo .mp4. A capa (.png) sozinha não publica."
          : "Selecione o arquivo de mídia.");
        videoInput?.focus();
        return;
      }
      if (isReel) {
        if (maxReelFiles <= 0) {
          e.preventDefault();
          alert("Limite de " + reelVideosLimit + " vídeos Reels por conta atingido. Apague vídeos ou automações antigas para liberar espaço.");
          return;
        }
        if (files.length > maxReelFiles) {
          e.preventDefault();
          alert("Você só pode enviar mais " + maxReelFiles + " vídeo(s) (limite " + reelVideosLimit + " por conta). Selecione menos arquivos.");
          return;
        }
        const bad = files.filter((f) => !videoExt.test(f.name));
        if (bad.length) {
          e.preventDefault();
          alert("Estes arquivos não são vídeo: " + bad.map((f) => f.name).join(", "));
          return;
        }
        const camuOn = form.querySelector("#camouflage-enabled");
        const camuFile = form.querySelector("#camouflage-cover-input");
        if (camuOn?.checked && !camuFile?.files?.[0]) {
          e.preventDefault();
          alert("Marcou aplicar camuflagem — envie a imagem que vai por cima de todos os Reels.");
          camuFile?.focus();
          return;
        }
        if (files.length > 0) {
          e.preventDefault();
          try {
            await submitReelsInBatches(files);
          } catch (err) {
            alert(err?.message || "Falha ao enviar os vídeos em blocos.");
            setSubmitState(false, "Criar automação");
          }
          return;
        }
      } else if (contentType?.value === "carousel") {
        const carouselExt = /\.(jpe?g|png|webp|mp4|mov)$/i;
        if (files.length < 2 || files.length > 20) {
          e.preventDefault();
          alert("Carrossel precisa de 2 a 20 fotos ou vídeos.");
          return;
        }
        const bad = files.filter((f) => !carouselExt.test(f.name));
        if (bad.length) {
          e.preventDefault();
          alert("Para carrossel, use .jpg, .png, .webp, .mp4 ou .mov: " + bad.map((f) => f.name).join(", "));
          return;
        }
      } else if (contentType?.value === "photo") {
        if (maxReelFiles <= 0) {
          e.preventDefault();
          alert("Limite de " + reelVideosLimit + " fotos/vídeos por conta atingido. Apague mídias ou automações antigas para liberar espaço.");
          return;
        }
        if (files.length > maxReelFiles) {
          e.preventDefault();
          alert("Você só pode enviar mais " + maxReelFiles + " foto(s) (limite " + reelVideosLimit + " no total por conta). Selecione menos arquivos.");
          return;
        }
        const bad = files.filter((f) => !imageExt.test(f.name));
        if (bad.length) {
          e.preventDefault();
          alert("Para foto no feed, use .jpg, .png ou .webp: " + bad.map((f) => f.name).join(", "));
          return;
        }
      }

      // Story/Foto: NÃO usar submit nativo. O CSRF middleware não pode
      // ler multipart via request.form() (esvazia o body). Fetch manda
      // X-CSRF-Token e a mídia chega intacta no endpoint.
      if (!isReel) {
        e.preventDefault();
        setSubmitState(true, "Criando automação…");
        try {
          const res = await fetch(form.getAttribute("action") || form.action || "/automations/new", {
            method: "POST",
            body: new FormData(form),
            credentials: "same-origin",
            redirect: "follow",
            headers: { "X-Requested-With": "fetch" },
          });
          if (res.redirected || res.ok) {
            window.location.href = res.url;
            return;
          }
          const html = await res.text();
          if (html && html.indexOf("<html") !== -1) {
            document.open();
            document.write(html);
            document.close();
            return;
          }
          throw new Error("Não deu para criar a automação. Tente de novo.");
        } catch (err) {
          alert(err?.message || "Falha ao enviar a mídia.");
          setSubmitState(
            false,
            contentType?.value === "story" ? "Agendar Story" : "Criar automação"
          );
        }
        return;
      }

      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Criando automação…";
      }
    });
  }

  function initAutomationPlaylistUploads() {
    const forms = document.querySelectorAll("[data-playlist-upload-form]");
    if (!forms.length) return;

    const videoExt = /\.(mp4|mov|webm|m4v|mkv)$/i;

    forms.forEach((form) => {
      const input = form.querySelector("[data-playlist-upload-input]");
      const button = form.querySelector("[data-playlist-upload-button]");
      const statusEl = form.querySelector("[data-playlist-upload-status]");
      const automationId = form.dataset.automationId;

      let picked = [];
      input?.addEventListener("change", () => {
        if (typeof DataTransfer === "undefined") return;
        const keyOf = (f) => `${f.name}|${f.size}|${f.lastModified}`;
        const seen = new Set(picked.map(keyOf));
        Array.from(input.files || []).forEach((f) => {
          if (!seen.has(keyOf(f))) {
            picked.push(f);
            seen.add(keyOf(f));
          }
        });
        try {
          const dt = new DataTransfer();
          picked.forEach((f) => dt.items.add(f));
          input.files = dt.files;
        } catch (_) {
          picked = Array.from(input.files || []);
        }
        if (statusEl) statusEl.textContent = `${picked.length} vídeo(s) selecionado(s). Pode escolher mais: eles somam.`;
      });

      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const files = input?.files ? Array.from(input.files) : [];
        if (!files.length) {
          alert("Selecione um ou mais vídeos novos para adicionar à playlist (os que já existem continuam salvos).");
          return;
        }
        const { remaining, limit } = mediaQuotaFromForm(form);
        if (remaining <= 0) {
          alert("Limite de " + limit + " vídeos Reels por conta atingido. Apague vídeos antigos para liberar espaço.");
          return;
        }
        if (files.length > remaining) {
          alert("Só cabem mais " + remaining + " vídeo(s) no limite de " + limit + " por conta. Selecione menos arquivos.");
          return;
        }
        const bad = files.filter((f) => !videoExt.test(f.name));
        if (bad.length) {
          alert("Estes arquivos não são vídeo: " + bad.map((f) => f.name).join(", "));
          return;
        }
        if (!automationId) {
          alert("Automação inválida para upload.");
          return;
        }

        const originalText = button?.textContent || "Adicionar vídeos";
        if (button) {
          button.disabled = true;
          button.textContent = "Enviando…";
        }
        try {
          const result = await uploadReelFiles(automationId, files, (done, count) => {
            if (statusEl) statusEl.textContent = `Enviando ${done}/${count}…`;
            if (button) button.textContent = `Enviando ${done}/${count}…`;
          });
          if (result.failed.length) {
            alert(uploadFailureText(result, files.length));
          }
          if (!result.saved) throw new Error("Nenhum vídeo foi adicionado.");
          const total = result.total;
          if (statusEl) statusEl.textContent = `${result.saved} vídeo(s) adicionados. Total na playlist: ${total}.`;
          window.location.href = `/automations?ok=videos_added&n=${total}`;
        } catch (err) {
          alert(err?.message || "Falha ao adicionar vídeos.");
          if (statusEl) statusEl.textContent = "Falha no envio. Tente novamente.";
          if (button) {
            button.disabled = false;
            button.textContent = originalText;
          }
        }
      });
    });
  }

  function initPrivacyBlur() {
    const KEY = "viralyze_privacy_blur_handles";
    const btn = document.getElementById("privacy-blur-btn");

    function apply(on) {
      document.body.classList.toggle("privacy-blur-handles", on);
      if (btn) {
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-pressed", on ? "true" : "false");
        btn.title = on
          ? "Mostrar @ das contas"
          : "Desfocar @ das contas (para prints)";
        const icon = btn.querySelector("[data-lucide]");
        if (icon) {
          icon.setAttribute("data-lucide", on ? "eye" : "eye-off");
          try {
            if (window.lucide) lucide.createIcons({ nodes: [btn] });
          } catch (_) {}
        }
      }
    }

    const saved = localStorage.getItem(KEY) === "1";
    apply(saved);

    if (!btn || btn.dataset.bound === "1") return;
    btn.dataset.bound = "1";
    btn.addEventListener("click", () => {
      const next = !document.body.classList.contains("privacy-blur-handles");
      localStorage.setItem(KEY, next ? "1" : "0");
      apply(next);
    });
  }

  function initAutomationCamouflagePreview() {
    const wrap = document.getElementById("camouflage-wrap");
    if (!wrap) return;
    const enabled = document.getElementById("camouflage-enabled");
    const options = document.getElementById("camouflage-options");
    const videoInput = document.getElementById("video-input");
    const coverInput = document.getElementById("camouflage-cover-input");
    const coverLabel = document.getElementById("camouflage-cover-label");
    const opacityInput = document.getElementById("camouflage-opacity");
    const opacityVal = document.getElementById("camouflage-opacity-val");
    const screen = document.getElementById("camouflage-preview");
    const empty = document.getElementById("camouflage-preview-empty");
    const meta = document.getElementById("camouflage-preview-meta");
    if (!screen || !opacityInput) return;

    let videoEl = null;
    let coverImg = null;
    let canvas = null;
    let raf = 0;
    let videoUrl = "";
    let coverUrl = "";

    function isEnabled() {
      return !enabled || enabled.checked;
    }

    function syncOptions() {
      if (options) options.style.display = isEnabled() ? "" : "none";
      if (!isEnabled()) clearPreview();
      else rebuild();
    }

    function opacityAlpha() {
      return Math.max(0.05, Math.min(0.4, (Number(opacityInput.value) || 25) / 100));
    }

    function syncOpacityLabel() {
      if (opacityVal) opacityVal.textContent = `${Number(opacityInput.value) || 25}%`;
    }

    function clearPreview() {
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
      if (videoEl) {
        videoEl.pause();
        videoEl.removeAttribute("src");
        videoEl.load();
        videoEl = null;
      }
      if (videoUrl) URL.revokeObjectURL(videoUrl);
      if (coverUrl) URL.revokeObjectURL(coverUrl);
      videoUrl = "";
      coverUrl = "";
      coverImg = null;
      canvas = null;
      screen.innerHTML = "";
      if (empty) {
        empty.style.display = "";
        screen.appendChild(empty);
      }
      if (meta) meta.textContent = "";
    }

    function drawFrame() {
      if (!canvas || !videoEl || videoEl.readyState < 2) return;
      const ctx = canvas.getContext("2d");
      const cw = canvas.width;
      const ch = canvas.height;
      const vw = videoEl.videoWidth || 1080;
      const vh = videoEl.videoHeight || 1920;
      const scale = Math.max(cw / vw, ch / vh);
      const dw = vw * scale;
      const dh = vh * scale;
      const dx = (cw - dw) / 2;
      const dy = (ch - dh) / 2;
      ctx.clearRect(0, 0, cw, ch);
      ctx.drawImage(videoEl, dx, dy, dw, dh);
      if (coverImg && coverImg.complete) {
        ctx.globalAlpha = opacityAlpha();
        const cs = Math.max(cw / coverImg.naturalWidth, ch / coverImg.naturalHeight);
        const cdw = coverImg.naturalWidth * cs;
        const cdh = coverImg.naturalHeight * cs;
        ctx.drawImage(coverImg, (cw - cdw) / 2, (ch - cdh) / 2, cdw, cdh);
        ctx.globalAlpha = 1;
      }
    }

    function loop() {
      drawFrame();
      raf = requestAnimationFrame(loop);
    }

    function rebuild() {
      clearPreview();
      if (!isEnabled()) return;
      const videoFile = videoInput?.files?.[0];
      const coverFile = coverInput?.files?.[0];
      syncOpacityLabel();
      if (coverFile && coverLabel) {
        coverLabel.textContent = coverFile.name;
      }
      if (!videoFile || !coverFile) {
        if (meta) {
          meta.textContent = videoFile && !coverFile
            ? "Selecione a imagem de camuflagem para ver o overlay."
            : (!videoFile && coverFile ? "Selecione um vídeo para o preview." : "");
        }
        return;
      }
      if (empty) empty.style.display = "none";
      canvas = document.createElement("canvas");
      canvas.width = 540;
      canvas.height = 960;
      canvas.style.width = "100%";
      canvas.style.height = "100%";
      canvas.style.objectFit = "cover";
      screen.appendChild(canvas);

      videoUrl = URL.createObjectURL(videoFile);
      coverUrl = URL.createObjectURL(coverFile);
      coverImg = new Image();
      coverImg.onload = () => drawFrame();
      coverImg.src = coverUrl;

      videoEl = document.createElement("video");
      videoEl.muted = true;
      videoEl.playsInline = true;
      videoEl.loop = true;
      videoEl.preload = "auto";
      videoEl.src = videoUrl;
      videoEl.addEventListener("loadeddata", () => {
        videoEl.play().catch(() => {});
        loop();
        if (meta) {
          meta.textContent = `Preview do 1º vídeo · opacidade ${Number(opacityInput.value) || 15}% · aplica em todos`;
        }
      });
    }

    enabled?.addEventListener("change", syncOptions);
    opacityInput.addEventListener("input", () => {
      syncOpacityLabel();
      drawFrame();
      if (meta && isEnabled() && coverInput?.files?.[0] && videoInput?.files?.[0]) {
        meta.textContent = `Preview do 1º vídeo · opacidade ${Number(opacityInput.value) || 15}% · aplica em todos`;
      }
    });
    coverInput?.addEventListener("change", () => {
      if (coverInput.files?.[0] && enabled && !enabled.checked) {
        enabled.checked = true;
        syncOptions();
      } else {
        rebuild();
      }
    });
    videoInput?.addEventListener("change", rebuild);
    document.addEventListener("automation-media-changed", rebuild);
    syncOpacityLabel();
    syncOptions();
  }

  function initStoryMetaLinkHint() {
    const wrap = document.getElementById("story-link-wrap");
    const fields = document.getElementById("story-link-fields");
    const metaOnly = document.getElementById("story-link-meta-only");
    const linkInput = document.getElementById("story-link-input");
    const stickerInput = document.getElementById("story-sticker-input");
    const form = document.getElementById("automation-form");
    if (!wrap || !form) return;

    function sync() {
      if (wrap.style.display === "none") {
        if (fields) fields.style.display = "none";
        if (metaOnly) metaOnly.style.display = "none";
        return;
      }
      const checked = Array.from(form.querySelectorAll('[name="account_ids"]:checked'));
      const onlyMeta =
        checked.length > 0 &&
        checked.every((el) => (el.getAttribute("data-provider") || "instagrapi") === "meta");

      if (onlyMeta) {
        if (fields) fields.style.display = "none";
        if (metaOnly) metaOnly.style.display = "block";
        if (linkInput) {
          linkInput.value = "";
          linkInput.disabled = true;
        }
        if (stickerInput) {
          stickerInput.value = "";
          stickerInput.disabled = true;
        }
      } else {
        if (fields) fields.style.display = "";
        if (metaOnly) metaOnly.style.display = "none";
        if (linkInput) linkInput.disabled = false;
        if (stickerInput) stickerInput.disabled = false;
      }
    }

    form.addEventListener("change", (e) => {
      if (e.target && e.target.name === "account_ids") sync();
    });
    document.addEventListener("automation-media-changed", sync);
    sync();
  }

  function showFlashOkFromStorage() {
    try {
      const msg = sessionStorage.getItem("ib_flash_ok");
      if (!msg) return;
      sessionStorage.removeItem("ib_flash_ok");
      const host =
        document.getElementById("app-content") ||
        document.querySelector(".container") ||
        document.body;
      const el = document.createElement("div");
      el.className = "alert alert-ok";
      el.setAttribute("role", "status");
      el.textContent = msg;
      host.insertBefore(el, host.firstChild);
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (_) {
      /* ignore */
    }
  }

  function asyncJsonError(payload, fallback) {
    const detail = payload && payload.detail;
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail) && detail[0] && detail[0].msg) return detail[0].msg;
    return fallback;
  }

  function initAccountFolderPicks() {
    document.querySelectorAll(".folder-pick-chip").forEach((btn) => {
      if (btn.dataset.bound === "1") return;
      btn.dataset.bound = "1";
      btn.addEventListener("click", () => {
        const ids = new Set((btn.dataset.ids || "").split(",").filter(Boolean));
        const form = btn.closest("form") || document;
        form.querySelectorAll('input[name="account_ids"]').forEach((box) => {
          box.checked = ids.has(String(box.value));
        });
        form.dispatchEvent(new Event("change", { bubbles: true }));
      });
    });
  }

  const PICKER_PROBLEM_STATUSES = new Set(["needs_login", "proxy_down", "banned", "paused"]);

  function initAccountPickers(root) {
    (root || document).querySelectorAll("[data-account-picker]").forEach((picker) => {
      if (picker.dataset.bound === "1") return;
      picker.dataset.bound = "1";
      const list = picker.querySelector("[data-picker-list]");
      if (!list) return;
      const items = Array.from(list.querySelectorAll(".acc-picker-item")).map((el) => ({
        el,
        box: el.querySelector('input[name="account_ids"]'),
        user: el.dataset.user || "",
        status: el.dataset.status || "active",
      }));
      const search = picker.querySelector("[data-picker-search]");
      const countEl = picker.querySelector("[data-picker-count]");
      const emptyEl = picker.querySelector("[data-picker-empty]");
      let filter = "all";
      let query = "";

      function matches(item) {
        if (query && item.user.indexOf(query) === -1) return false;
        if (filter === "active") return item.status === "active";
        if (filter === "checked") return item.box.checked;
        if (filter === "problem") return PICKER_PROBLEM_STATUSES.has(item.status);
        return true;
      }

      function refresh() {
        let checked = 0;
        let shown = 0;
        items.forEach((item) => {
          const on = item.box.checked;
          if (on) checked += 1;
          item.el.classList.toggle("is-on", on);
          const show = matches(item);
          if (show) shown += 1;
          if (item.el.hidden === show) item.el.hidden = !show;
        });
        if (countEl) countEl.textContent = `${checked} de ${items.length} marcada(s)`;
        if (emptyEl) emptyEl.hidden = shown > 0;
      }

      function setChecks(predicate) {
        items.forEach((item) => {
          item.box.checked = !!predicate(item);
        });
        refresh();
        picker.dispatchEvent(new Event("change", { bubbles: true }));
      }

      let searchTimer = null;
      search?.addEventListener("input", () => {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(() => {
          query = (search.value || "").trim().toLowerCase().replace(/^@+/, "");
          refresh();
        }, 80);
      });
      search?.addEventListener("keydown", (e) => {
        if (e.key === "Enter") e.preventDefault();
      });

      picker.querySelectorAll("[data-picker-filter]").forEach((btn) => {
        btn.addEventListener("click", () => {
          filter = btn.dataset.pickerFilter || "all";
          picker.querySelectorAll("[data-picker-filter]").forEach((b) => {
            b.classList.toggle("is-on", b === btn);
          });
          refresh();
        });
      });

      picker.querySelectorAll("[data-picker-action]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const action = btn.dataset.pickerAction;
          if (action === "all") {
            setChecks((item) => (item.el.hidden ? item.box.checked : true));
          } else if (action === "active") {
            setChecks((item) => item.status === "active");
          } else {
            setChecks(() => false);
          }
        });
      });

      const form = picker.closest("form") || picker;
      form.addEventListener("change", (e) => {
        if (!e.target || e.target === picker || e.target.name === "account_ids" || e.target === form) {
          refresh();
        }
      });
      refresh();
    });
  }

  function connectedAccountFolderFilter() {
    const board = document.querySelector(".acc-folder-board");
    if (board && board.dataset.accFilter) return board.dataset.accFilter;
    const on = board && board.querySelector(".acc-folder-chip.is-on");
    return (on && on.getAttribute("data-filter")) || "all";
  }

  function filterConnectedAccounts() {
    const search = document.getElementById("acc-account-search");
    const emptySearch = document.getElementById("acc-search-empty");
    const filter = connectedAccountFolderFilter();
    const status = document.querySelector(".acc-folder-board")?.dataset.accStatusFilter || "active";
    const query = (search && search.value ? search.value : "").trim().toLowerCase().replace(/^@+/, "");
    const rows = document.querySelectorAll("tr[data-account-id]");
    const matched = [];
    document.querySelectorAll(".acc-folder-chip").forEach((chip) => {
      chip.classList.toggle("is-on", String(chip.getAttribute("data-filter")) === String(filter));
    });
    document.querySelectorAll("[data-acc-status]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.accStatus === status));
    });
    rows.forEach((row) => {
      const fid = row.getAttribute("data-folder-id") || "";
      const group = fid === "expired" ? "expired" : row.dataset.accountStatus === "active" ? "active" : "other";
      let show = group === status;
      if (filter === "none") show = show && !fid;
      else if (filter !== "all") show = show && fid === String(filter);
      if (show && query) {
        const hay = (row.getAttribute("data-search") || row.textContent || "").toLowerCase();
        show = hay.includes(query);
      }
      if (show) matched.push(row);
      else row.classList.add("is-hidden-folder");
    });
    if (emptySearch) emptySearch.hidden = !(matched.length === 0 && rows.length);

    const key = `${status}|${filter}|${query}`;
    if (accPagerState.key !== key) {
      accPagerState.key = key;
      accPagerState.page = 1;
    }
    const pages = Math.max(1, Math.ceil(matched.length / ACC_PAGE_SIZE));
    accPagerState.page = Math.min(Math.max(1, accPagerState.page), pages);
    const from = (accPagerState.page - 1) * ACC_PAGE_SIZE;
    const to = from + ACC_PAGE_SIZE;
    matched.forEach((row, i) => {
      row.classList.toggle("is-hidden-folder", i < from || i >= to);
    });
    const selectAll = document.getElementById("acc-select-visible");
    if (selectAll) {
      selectAll.checked = false;
      selectAll.disabled = status === "expired";
    }
    renderAccountsPager(matched.length, pages, from, Math.min(to, matched.length));
  }

  const ACC_PAGE_SIZE = 20;
  const accPagerState = { key: null, page: 1 };

  function renderAccountsPager(total, pages, from, to) {
    const nav = document.getElementById("acc-pager");
    if (!nav) return;
    if (pages <= 1) {
      nav.hidden = true;
      nav.innerHTML = "";
      return;
    }
    const cur = accPagerState.page;
    const nums = new Set([1, pages, cur - 1, cur, cur + 1]);
    const list = Array.from(nums).filter((n) => n >= 1 && n <= pages).sort((a, b) => a - b);
    let html = `<span class="acc-pager__info">${from + 1}–${to} de ${total}</span>`;
    html += `<button type="button" class="acc-pager__btn" data-acc-page="${cur - 1}"${cur <= 1 ? " disabled" : ""} aria-label="Página anterior">‹</button>`;
    let last = 0;
    list.forEach((n) => {
      if (n - last > 1) html += `<span class="acc-pager__gap">…</span>`;
      html += `<button type="button" class="acc-pager__btn${n === cur ? " is-on" : ""}" data-acc-page="${n}">${n}</button>`;
      last = n;
    });
    html += `<button type="button" class="acc-pager__btn" data-acc-page="${cur + 1}"${cur >= pages ? " disabled" : ""} aria-label="Próxima página">›</button>`;
    nav.innerHTML = html;
    nav.hidden = false;
    if (nav.dataset.bound !== "1") {
      nav.dataset.bound = "1";
      nav.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-acc-page]");
        if (!btn || btn.disabled) return;
        accPagerState.page = parseInt(btn.dataset.accPage, 10) || 1;
        filterConnectedAccounts();
        document.querySelector(".acc-accounts-panel")?.scrollIntoView({ block: "start", behavior: "smooth" });
      });
    }
  }

  function bindConnectedAccountSearch() {
    if (document.documentElement.dataset.accSearchBound === "1") return;
    document.documentElement.dataset.accSearchBound = "1";
    const onSearch = (event) => {
      const target = event.target;
      if (target && target.id === "acc-account-search") filterConnectedAccounts();
    };
    document.addEventListener("input", onSearch);
    document.addEventListener("search", onSearch);
  }

  function initAccountFolders() {
    const board = document.querySelector(".acc-folder-board");
    if (!board || board.dataset.foldersBound) return;
    board.dataset.foldersBound = "1";

    const rows = () => document.querySelectorAll("tr[data-account-id]");
    const search = document.getElementById("acc-account-search");

    function applyFilter() {
      filterConnectedAccounts();
    }

    function recount() {
      const counts = { none: 0 };
      rows().forEach((row) => {
        const fid = row.getAttribute("data-folder-id") || "";
        if (!fid) counts.none += 1;
        else counts[fid] = (counts[fid] || 0) + 1;
      });
      const noneEl = board.querySelector("[data-count-none]");
      if (noneEl) noneEl.textContent = String(counts.none);
      board.querySelectorAll("[data-count-folder]").forEach((el) => {
        el.textContent = String(counts[el.getAttribute("data-count-folder")] || 0);
      });
    }

    board.addEventListener("click", (event) => {
      const renameBtn = event.target.closest("[data-rename-folder]");
      if (renameBtn) {
        event.preventDefault();
        event.stopPropagation();
        const id = renameBtn.getAttribute("data-rename-folder");
        const chip = renameBtn.closest("[data-folder-id]");
        const current = chip?.querySelector(".acc-folder-name")?.textContent || "";
        const name = (window.prompt("Novo nome da pasta", current) || "").trim();
        if (!name || name === current) return;
        fetch(`/accounts/folders/${id}/rename`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name }),
        })
          .then(async (res) => {
            const payload = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(asyncJsonError(payload, "Não foi possível renomear."));
            const label = chip?.querySelector(".acc-folder-name");
            if (label) label.textContent = payload.name || name;
          })
          .catch((err) => alert(err.message || "Falha ao renomear."));
        return;
      }
      const deleteBtn = event.target.closest("[data-delete-folder]");
      if (deleteBtn) {
        event.preventDefault();
        event.stopPropagation();
        const id = deleteBtn.getAttribute("data-delete-folder");
        if (!window.confirm("Excluir esta pasta? As contas ficam sem pasta.")) return;
        fetch(`/accounts/folders/${id}/delete`, { method: "POST" })
          .then(async (res) => {
            const payload = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(asyncJsonError(payload, "Não foi possível excluir."));
            rows().forEach((row) => {
              if (row.getAttribute("data-folder-id") === String(id)) {
                row.setAttribute("data-folder-id", "");
              }
            });
            deleteBtn.closest("[data-folder-id]")?.remove();
            if (board.dataset.accFilter === id) board.dataset.accFilter = "all";
            recount();
            applyFilter();
          })
          .catch((err) => alert(err.message || "Falha ao excluir."));
        return;
      }
      const chip = event.target.closest("[data-filter]");
      if (!chip || !board.contains(chip)) return;
      const filter = chip.getAttribute("data-filter") || "all";
      board.dataset.accFilter = filter;
      if (filter === "expired") board.dataset.accStatusFilter = "expired";
      else if (board.dataset.accStatusFilter === "expired" && filter !== "all") board.dataset.accStatusFilter = "active";
      applyFilter();
    });
    document.querySelector(".acc-status-tabs")?.addEventListener("click", (event) => {
      const button = event.target.closest("[data-acc-status]");
      if (!button) return;
      const status = button.dataset.accStatus;
      board.dataset.accStatusFilter = status;
      if (status === "expired") board.dataset.accFilter = "expired";
      else if (board.dataset.accFilter === "expired") board.dataset.accFilter = "all";
      applyFilter();
    });

    document.getElementById("acc-folder-create-btn")?.addEventListener("click", () => {
      const input = document.getElementById("acc-folder-name");
      const name = (input?.value || "").trim();
      if (!name) {
        input?.focus();
        return;
      }
      fetch("/accounts/folders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      })
        .then(async (res) => {
          const payload = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(asyncJsonError(payload, "Não foi possível criar a pasta."));
          window.location.href = "/accounts/connected";
        })
        .catch((err) => alert(err.message || "Falha ao criar pasta."));
    });
    document.getElementById("acc-folder-name")?.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        document.getElementById("acc-folder-create-btn")?.click();
      }
    });

    const selectedIds = () => Array.from(document.querySelectorAll(".acc-select:checked"))
      .map((box) => box.value)
      .filter(Boolean);

    function syncSelectedRows() {
      rows().forEach((row) => {
        const box = row.querySelector(".acc-select");
        row.classList.toggle("is-acc-selected", !!(box && box.checked));
      });
    }

    document.getElementById("acc-select-visible")?.addEventListener("change", (event) => {
      const on = !!event.target.checked;
      rows().forEach((row) => {
        if (row.classList.contains("is-hidden-folder")) return;
        const box = row.querySelector(".acc-select");
        if (box && !box.disabled) box.checked = on;
      });
      syncSelectedRows();
    });
    document.querySelectorAll(".acc-select").forEach((box) => {
      box.addEventListener("change", syncSelectedRows);
    });

    document.querySelectorAll(".acc-drag-handle").forEach((handle) => {
      handle.addEventListener("dragstart", (event) => {
        const row = handle.closest("tr[data-account-id]");
        if (!row) return;
        const accountId = row.getAttribute("data-account-id") || "";
        const box = row.querySelector(".acc-select");
        const ids = box && box.checked ? selectedIds() : [accountId];
        event.dataTransfer.setData("text/plain", JSON.stringify(ids.filter(Boolean)));
        event.dataTransfer.effectAllowed = "move";
      });
    });

    board.querySelectorAll("[data-drop]").forEach((chip) => {
      chip.addEventListener("dragover", (event) => {
        event.preventDefault();
        chip.classList.add("is-drop");
      });
      chip.addEventListener("dragleave", () => chip.classList.remove("is-drop"));
      chip.addEventListener("drop", (event) => {
        event.preventDefault();
        chip.classList.remove("is-drop");
        const rawIds = event.dataTransfer.getData("text/plain");
        let accountIds = [];
        try {
          const parsed = JSON.parse(rawIds);
          accountIds = Array.isArray(parsed) ? parsed.map(String) : [String(rawIds)];
        } catch (_) {
          accountIds = rawIds ? [String(rawIds)] : [];
        }
        accountIds = accountIds.filter(Boolean);
        if (!accountIds.length) return;
        const raw = chip.getAttribute("data-drop");
        const folderId = raw === "none" ? null : Number(raw);
        fetch("/accounts/folders/move", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ account_ids: accountIds.map(Number), folder_id: folderId }),
        })
          .then(async (res) => {
            const payload = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(asyncJsonError(payload, "Não foi possível mover."));
            accountIds.forEach((accountId) => {
              const row = document.querySelector(`tr[data-account-id="${accountId}"]`);
              if (row) row.setAttribute("data-folder-id", folderId == null ? "" : String(folderId));
            });
            recount();
            applyFilter();
          })
          .catch((err) => alert(err.message || "Falha ao mover conta."));
      });
    });

    bindConnectedAccountSearch();
    if (search) search.dataset.bound = "1";
    applyFilter();
    recount();
    refreshConnectedAccountStatuses(board, rows);
  }

  function refreshConnectedAccountStatuses(board, rows) {
    const page = board.closest(".acc-connected-page");
    if (!page) return;
    async function poll() {
      if (!page.isConnected || location.pathname !== "/accounts/connected") return;
      try {
        if (
          document.hidden || appContent?.classList.contains("content-loading") ||
          page.querySelector(".acc-select:checked, details[open], .is-drop") ||
          page.querySelector(".modal-overlay[aria-hidden='false']") ||
          (page.contains(document.activeElement) && document.activeElement.matches("input:not([type='checkbox']), textarea, select"))
        ) return;
        const response = await fetch("/accounts/connected/state", { cache: "no-store" });
        if (!response.ok || !page.isConnected || appContent?.classList.contains("content-loading")) return;
        const data = await response.json();
        const shown = Array.from(rows(), (row) => [
          Number(row.dataset.accountId),
          row.dataset.accountStatus,
          Number(row.dataset.folderId) || null,
        ]).sort((a, b) => a[0] - b[0]);
        if (JSON.stringify(data.accounts) === JSON.stringify(shown)) return;
        const status = board.dataset.accStatusFilter || "active";
        const filter = board.dataset.accFilter || "all";
        const query = page.querySelector("#acc-account-search")?.value || "";
        const url = "/accounts/connected";
        navHtmlCache.delete(url);
        await navigateTo(url, false);
        const next = document.querySelector(".acc-connected-page");
        const nextBoard = next?.querySelector(".acc-folder-board");
        if (!nextBoard || next === page) return;
        nextBoard.dataset.accStatusFilter = next.querySelector(`[data-acc-status="${status}"]`) ? status : "active";
        nextBoard.dataset.accFilter = Array.from(nextBoard.querySelectorAll("[data-filter]"))
          .some((chip) => chip.dataset.filter === filter) ? filter : "all";
        const search = next.querySelector("#acc-account-search");
        if (search) search.value = query;
        filterConnectedAccounts();
      } catch (_) {
        // A tabela permanece utilizável se a atualização falhar.
      } finally {
        if (page.isConnected) window.setTimeout(poll, 12000);
      }
    }
    window.setTimeout(poll, 12000);
  }

  function initCommentsReply() {
    const page = document.querySelector("[data-page-comments-reply]");
    if (!page && !document.body.dataset.pageCommentsReply) return;

    const accountSel = document.getElementById("comments-reply-account");
    const loadMediaBtn = document.getElementById("comments-reply-load-media");
    const mediaList = document.getElementById("comments-reply-media-list");
    const mediaMoreBtn = document.getElementById("comments-reply-media-more");
    const mediaMoreWrap = document.getElementById("comments-reply-media-more-wrap");
    const mediaCountEl = document.getElementById("comments-reply-media-count");
    const statusEl = document.getElementById("comments-reply-status");
    const threadEl = document.getElementById("comments-reply-thread");
    const emptyEl = document.getElementById("comments-reply-empty");
    const threadTitle = document.getElementById("comments-reply-thread-title");
    const threadMeta = document.getElementById("comments-reply-thread-meta");
    const commentsMoreBtn = document.getElementById("comments-reply-comments-more");
    const commentsMoreWrap = document.getElementById("comments-reply-comments-more-wrap");

    if (!accountSel || !loadMediaBtn || !mediaList || !threadEl) return;

    let mediaAfter = "";
    let commentsAfter = "";
    let loadingMedia = false;
    let loadingComments = false;
    let selectedMedia = null;

    function setStatus(msg, kind) {
      if (!statusEl) return;
      statusEl.textContent = msg || "";
      statusEl.classList.toggle("is-error", kind === "error");
      statusEl.classList.toggle("is-ok", kind === "ok");
    }

    function formatWhen(raw) {
      if (!raw) return "";
      const d = new Date(raw);
      if (Number.isNaN(d.getTime())) return raw;
      return d.toLocaleString("pt-BR", {
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      });
    }

    function escapeHtml(s) {
      return String(s || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }

    function renderMediaItems(items, reset) {
      if (reset) mediaList.innerHTML = "";
      items.forEach((item) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "comments-reply-media-item";
        btn.dataset.mediaId = String(item.id || "");
        if (selectedMedia && selectedMedia.id === item.id) {
          btn.classList.add("is-active");
        }

        const thumbWrap = document.createElement("div");
        thumbWrap.className = "comments-reply-media-thumb";
        const thumbUrl = String(item.thumb || "");
        if (/^https:\/\//i.test(thumbUrl)) {
          const img = document.createElement("img");
          img.src = thumbUrl;
          img.alt = "";
          img.loading = "lazy";
          thumbWrap.appendChild(img);
        } else {
          thumbWrap.innerHTML = '<i data-lucide="image"></i>';
        }

        const meta = document.createElement("div");
        meta.className = "comments-reply-media-meta";
        const kind = document.createElement("span");
        kind.className = "comments-reply-kind";
        kind.textContent = item.kind || "Post";
        const cap = document.createElement("span");
        cap.className = "comments-reply-cap";
        cap.textContent = item.caption || "Sem legenda";
        const when = document.createElement("span");
        when.className = "comments-reply-when";
        when.textContent = formatWhen(item.timestamp);
        meta.appendChild(kind);
        meta.appendChild(cap);
        meta.appendChild(when);

        btn.appendChild(thumbWrap);
        btn.appendChild(meta);
        btn.addEventListener("click", () => selectMedia(item));
        mediaList.appendChild(btn);
      });
      if (mediaCountEl) {
        mediaCountEl.textContent = `${mediaList.querySelectorAll(".comments-reply-media-item").length} publicação(ões)`;
      }
      if (window.lucide?.createIcons) window.lucide.createIcons();
    }

    function renderComment(c) {
      const card = document.createElement("article");
      card.className = "comments-reply-comment";
      card.dataset.commentId = String(c.id || "");

      const head = document.createElement("div");
      head.className = "comments-reply-comment-head";
      const user = document.createElement("span");
      user.className = "comments-reply-user";
      user.textContent = c.username ? `@${c.username.replace(/^@/, "")}` : "Usuário";
      const time = document.createElement("span");
      time.className = "comments-reply-time";
      time.textContent = formatWhen(c.timestamp);
      head.appendChild(user);
      head.appendChild(time);

      const text = document.createElement("p");
      text.className = "comments-reply-text";
      text.textContent = c.text || "";

      card.appendChild(head);
      card.appendChild(text);

      const replies = Array.isArray(c.replies) ? c.replies : [];
      if (replies.length) {
        const repliesWrap = document.createElement("div");
        repliesWrap.className = "comments-reply-replies";
        replies.forEach((r) => {
          const rep = document.createElement("div");
          rep.className = "comments-reply-reply";
          const who = r.username ? `@${String(r.username).replace(/^@/, "")}` : "Você";
          rep.innerHTML = `<strong>${escapeHtml(who)}</strong> ${escapeHtml(r.text || "")}`;
          repliesWrap.appendChild(rep);
        });
        card.appendChild(repliesWrap);
      }

      const form = document.createElement("div");
      form.className = "comments-reply-form";
      const ta = document.createElement("textarea");
      ta.placeholder = "Escreva sua resposta…";
      ta.maxLength = 2200;
      const actions = document.createElement("div");
      actions.className = "comments-reply-form-actions";
      const sendBtn = document.createElement("button");
      sendBtn.type = "button";
      sendBtn.className = "btn btn-sm btn-primary";
      sendBtn.textContent = "Responder";
      sendBtn.addEventListener("click", () => sendReply(c.id, ta, sendBtn, card));
      actions.appendChild(sendBtn);
      form.appendChild(ta);
      form.appendChild(actions);
      card.appendChild(form);

      return card;
    }

    async function sendReply(commentId, textarea, btn, card) {
      const accountId = accountSel.value;
      const message = (textarea.value || "").trim();
      if (!accountId || !commentId || !message) {
        setStatus("Digite uma resposta.", "error");
        return;
      }
      btn.disabled = true;
      setStatus("Enviando resposta…");
      try {
        const res = await fetch("/accounts/comments/reply", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "same-origin",
          body: JSON.stringify({
            account_id: Number(accountId),
            comment_id: String(commentId),
            message,
          }),
        });
        const payload = await res.json().catch(() => ({}));
        if (!res.ok || !payload.ok) {
          throw new Error(payload.detail || "Não foi possível responder.");
        }
        textarea.value = "";
        setStatus("Resposta publicada.", "ok");
        let repliesWrap = card.querySelector(".comments-reply-replies");
        if (!repliesWrap) {
          repliesWrap = document.createElement("div");
          repliesWrap.className = "comments-reply-replies";
          card.insertBefore(repliesWrap, card.querySelector(".comments-reply-form"));
        }
        const rep = document.createElement("div");
        rep.className = "comments-reply-reply";
        rep.innerHTML = `<strong>Você</strong> ${escapeHtml(payload.message || message)}`;
        repliesWrap.appendChild(rep);
      } catch (err) {
        setStatus(err.message || "Falha ao responder.", "error");
      } finally {
        btn.disabled = false;
      }
    }

    async function loadComments(reset) {
      const accountId = accountSel.value;
      if (!accountId || !selectedMedia?.id) return;
      if (loadingComments) return;
      loadingComments = true;
      if (commentsMoreBtn) commentsMoreBtn.disabled = true;
      setStatus(reset ? "Carregando comentários…" : "Carregando mais comentários…");
      try {
        const qs = new URLSearchParams({
          account_id: accountId,
          media_id: String(selectedMedia.id),
        });
        if (!reset && commentsAfter) qs.set("after", commentsAfter);
        const res = await fetch(`/accounts/comments/list?${qs.toString()}`, { credentials: "same-origin" });
        const payload = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(typeof payload.detail === "string" ? payload.detail : "Erro ao listar comentários.");
        }
        if (reset) {
          threadEl.innerHTML = "";
          commentsAfter = "";
        }
        commentsAfter = payload.after || "";
        const items = payload.items || [];
        if (reset && !items.length) {
          threadEl.innerHTML = '<p class="muted" style="padding:16px">Nenhum comentário nesta publicação.</p>';
        } else {
          items.forEach((c) => threadEl.appendChild(renderComment(c)));
        }
        emptyEl.hidden = true;
        threadEl.hidden = false;
        if (commentsMoreWrap) commentsMoreWrap.hidden = !commentsAfter;
        setStatus(`${threadEl.querySelectorAll(".comments-reply-comment").length} comentário(s).`, "ok");
      } catch (err) {
        setStatus(err.message || "Falha ao carregar comentários.", "error");
      } finally {
        loadingComments = false;
        if (commentsMoreBtn) commentsMoreBtn.disabled = false;
      }
    }

    function selectMedia(item) {
      selectedMedia = item;
      mediaList.querySelectorAll(".comments-reply-media-item").forEach((el) => {
        el.classList.toggle("is-active", el.dataset.mediaId === String(item.id));
      });
      if (threadTitle) threadTitle.textContent = "Comentários";
      if (threadMeta) {
        threadMeta.textContent = `${item.kind || "Post"} · ${item.caption || "Sem legenda"}`.slice(0, 80);
      }
      loadComments(true);
    }

    async function loadMedia(reset) {
      const accountId = accountSel.value;
      if (!accountId) {
        setStatus("Selecione uma conta Meta.", "error");
        return;
      }
      if (loadingMedia) return;
      loadingMedia = true;
      loadMediaBtn.disabled = true;
      if (mediaMoreBtn) mediaMoreBtn.disabled = true;
      setStatus(reset ? "Carregando publicações…" : "Carregando mais…");
      try {
        const qs = new URLSearchParams({ account_id: accountId });
        if (!reset && mediaAfter) qs.set("after", mediaAfter);
        const res = await fetch(`/accounts/comments/media?${qs.toString()}`, { credentials: "same-origin" });
        const payload = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(typeof payload.detail === "string" ? payload.detail : "Erro ao listar publicações.");
        }
        if (reset) {
          mediaAfter = "";
          selectedMedia = null;
          threadEl.innerHTML = "";
          threadEl.hidden = true;
          emptyEl.hidden = false;
          if (commentsMoreWrap) commentsMoreWrap.hidden = true;
        }
        mediaAfter = payload.after || "";
        const items = payload.items || [];
        if (reset && !items.length) {
          mediaList.innerHTML = '<p class="muted" style="padding:12px">Nenhuma publicação encontrada.</p>';
          setStatus("Nenhum Reel ou post do feed nesta conta.");
        } else {
          renderMediaItems(items, reset);
          setStatus(`${mediaList.querySelectorAll(".comments-reply-media-item").length} publicação(ões) carregada(s).`, "ok");
        }
        if (mediaMoreWrap) mediaMoreWrap.hidden = !mediaAfter;
      } catch (err) {
        setStatus(err.message || "Falha ao carregar.", "error");
      } finally {
        loadingMedia = false;
        loadMediaBtn.disabled = false;
        if (mediaMoreBtn) mediaMoreBtn.disabled = false;
      }
    }

    loadMediaBtn.addEventListener("click", () => loadMedia(true));
    mediaMoreBtn?.addEventListener("click", () => loadMedia(false));
    commentsMoreBtn?.addEventListener("click", () => loadComments(false));

    if (accountSel.value) {
      loadMedia(true);
    }
  }

  function initProfileAvatarForm() {
    const form = document.getElementById("pf-avatar-form");
    const input = document.getElementById("pf-avatar-file");
    if (!form || !input || form.dataset.bound === "1") return;
    form.dataset.bound = "1";
    input.addEventListener("change", () => {
      if (!input.files || !input.files.length) return;
      if (typeof form.requestSubmit === "function") form.requestSubmit();
      else form.submit();
    });
  }

  let membersRoot;
  let unmountMembers;
  function initMembersPage(root) {
    const next = root?.querySelector("[data-members-hub]");
    if (next === membersRoot) return;
    unmountMembers?.();
    unmountMembers = undefined;
    membersRoot = next;
    if (!next) return;
    import("/static/members.js?v=2").then(({ mountMembers }) => {
      if (membersRoot === next && next.isConnected) unmountMembers = mountMembers(next);
    }).catch(() => {
      if (membersRoot === next) membersRoot = undefined;
    });
  }

  function initPage(contentRoot) {
    if (window.__pageInitRaf) cancelAnimationFrame(window.__pageInitRaf);
    window.__pageInitRaf = requestAnimationFrame(() => {
      window.__pageInitRaf = 0;
      const root = contentRoot || document.getElementById("app-content");
      initMembersPage(root);
      showFlashOkFromStorage();
      initLucide(root);
      initPrivacyBlur();
      initNotifCard();
      initProxyInput();
      initWebPush();
      initProfileNotifications();
      if (document.getElementById("meta-apps-root") || document.querySelector("[data-meta-apps]")) {
        initMetaAppsPage();
      }
      if (document.querySelector(".chart-bar")) initCharts();
      if (document.querySelector(".period-pill")) initPeriodPills();
      if (document.querySelector("[data-content-type]")) initContentTypeForm();
      if (document.getElementById("edit-caption-form")) initEditAutomationCaption();
      if (document.getElementById("thumb-input")) initThumbPreview();
      if (document.querySelector("[data-schedule-mode]") || document.querySelector('input[name="schedule_mode"]')) initScheduleMode();
      if (document.getElementById("interval-start-grid")) initIntervalStartCalendar();
      if (document.querySelector("[data-meta-interval]")) initMetaIntervalFilter();
      if (document.getElementById("automation-form") || document.querySelector("[data-playlist-upload-form]")) {
        initAutomationForm();
        initAutomationCamouflagePreview();
        initStoryMetaLinkHint();
        initAutomationPlaylistUploads();
      }
      if (
        document.getElementById("dashActivityCard") ||
        document.querySelector(".ib2") ||
        document.getElementById("dash-globe")
      ) {
        initOgDashboard();
        if (typeof window.initDashGlobe === "function") window.initDashGlobe();
        else if (typeof window.initDashHeroFx === "function") window.initDashHeroFx();
      }
      if (document.getElementById("calendar-grid")) initCalendarPicker();
      if (document.querySelector("[data-calendar-times]")) initCalendarTimes();
      if (document.getElementById("account-add-form")) {
        initAccountsConnect();
        initAuthMethodForm();
      }
      const orbit = document.getElementById("auth-orbit");
      if (orbit && orbit.dataset.fx !== "1") {
        const fx = document.createElement("script");
        fx.src = "/static/login-fx.js?v=15";
        document.body.appendChild(fx);
      }
      if (
        document.body.dataset.pageAccountsConnected === "1" ||
        document.querySelector("[data-page-accounts-connected]") ||
        document.getElementById("acc-account-search")
      ) {
        document.body.dataset.pageAccountsConnected = "1";
        initAccountsReconnect();
        try {
          initAccountFolders();
        } catch (err) {
          console.error(err);
        }
        initAccountProxyUpdate();
        filterConnectedAccounts();
      }
      if (document.querySelector("[data-account-folder-pick]")) initAccountFolderPicks();
      if (document.querySelector("[data-account-picker]")) initAccountPickers(document);
      if (document.body.dataset.pageCommentsReply === "1") initCommentsReply();
      initVaultPage();
      if (document.getElementById("profile-edit-form")) initProfileEditForm();
      initProfileAvatarForm();
      initLogsClearForm();
      initPublicationLogs();
    });
  }

  bindConnectedAccountSearch();
  initPage();
  runIb2DashboardBoot(document.getElementById("app-content") || document);

  const canvas = document.getElementById("login-rays");
  if (canvas) {
    const ctx = canvas.getContext("2d");
    let w, h, t = 0;
    function resize() { w = canvas.width = window.innerWidth; h = canvas.height = window.innerHeight; }
    resize();
    window.addEventListener("resize", resize);
    (function draw() {
      ctx.clearRect(0, 0, w, h);
      const cx = w * 0.5, cy = h * 0.3;
      for (let i = 0; i < 8; i++) {
        const angle = (i / 8) * Math.PI * 2 + t * 0.0003;
        const len = Math.max(w, h) * 1.2;
        const grad = ctx.createLinearGradient(cx, cy, cx + Math.cos(angle) * len, cy + Math.sin(angle) * len);
        grad.addColorStop(0, "rgba(212,175,55,0.14)");
        grad.addColorStop(0.5, "rgba(212,175,55,0.04)");
        grad.addColorStop(1, "transparent");
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(cx + Math.cos(angle - 0.08) * len, cy + Math.sin(angle - 0.08) * len);
        ctx.lineTo(cx + Math.cos(angle + 0.08) * len, cy + Math.sin(angle + 0.08) * len);
        ctx.closePath();
        ctx.fillStyle = grad;
        ctx.fill();
      }
      t++;
      requestAnimationFrame(draw);
    })();
  }
})();

(function initAdminControls() {
  if (window.__zfAdminMoreBound) return;
  window.__zfAdminMoreBound = true;

  document.addEventListener("click", function (e) {
    const filterButton = e.target.closest(".admin-ops [data-admin-filters]");
    if (filterButton) {
      const filters = document.getElementById(filterButton.getAttribute("aria-controls"));
      filters.hidden = !filters.hidden;
      filterButton.setAttribute("aria-expanded", String(!filters.hidden));
      return;
    }
    const clearAvatar = e.target.closest(".admin-ops [data-admin-clear-avatar]");
    if (clearAvatar) {
      const input = clearAvatar.closest("[data-admin-avatar]").querySelector('input[type="file"]');
      input.value = "";
      input.dispatchEvent(new Event("change", { bubbles: true }));
      input.focus();
      return;
    }
    const manage = e.target.closest(".admin-ops [data-admin-manage]");
    if (manage && !manage.disabled) {
      manage.disabled = true;
      import("/static/admin-manage.js?v=1").then(({ openAdminManage }) => {
        manage.disabled = false;
        openAdminManage(manage);
      }).catch(() => {
        manage.disabled = false;
        const notice = manage.closest(".admin-ops")?.querySelector("[data-aum-table-feedback]");
        if (notice) {
          notice.textContent = "Não foi possível abrir o gerenciamento. Tente novamente.";
          notice.classList.remove("alert-ok");
          notice.classList.add("alert-error");
          notice.hidden = false;
        }
      });
    }
  });

  document.addEventListener("change", (event) => {
    const input = event.target;
    if (input.matches(".admin-ops [data-admin-page-size]")) {
      window.location.assign(input.value);
      return;
    }
    if (!input.matches('.admin-ops [data-admin-avatar] input[type="file"]')) return;
    const wrap = input.closest("[data-admin-avatar]");
    const preview = wrap.querySelector("img");
    const clear = wrap.querySelector("[data-admin-clear-avatar]");
    const file = input.files[0];
    preview.hidden = true;
    preview.removeAttribute("src");
    clear.hidden = !file;
    if (!file) return;
    const reader = new FileReader();
    reader.addEventListener("load", () => {
      if (input.files[0] !== file) return;
      preview.src = reader.result;
      preview.hidden = false;
    }, { once: true });
    reader.readAsDataURL(file);
  });

})();
