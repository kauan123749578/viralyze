/* Landing ZayonFlow — preços/benefícios editáveis num só lugar */
(function () {
  const PLANS = [
    {
      id: "free",
      name: "Free",
      tagline: "Zayonflow Free",
      monthly: "0",
      cta: "Começar grátis",
      popular: false,
      free: true,
      benefits: [
        "7 dias grátis",
        "Até 3 contas Instagram",
        "Publicações em até 3 contas",
        "Agendamento de publicações",
        "Métricas de desempenho",
      ],
    },
    {
      id: "pro",
      name: "Pro",
      tagline: "Zayonflow Pro",
      monthly: "99,90",
      cta: "Assinar Pro",
      popular: false,
      benefits: [
        "20 contas Instagram",
        "Conta extra: R$ 5,00 / conta",
        "1.000 publicações por dia",
        "Publicações em várias contas",
        "Agendamento de publicações",
        "Métricas de desempenho",
      ],
    },
    {
      id: "master",
      name: "Master",
      tagline: "Zayonflow Master",
      monthly: "169,90",
      cta: "Assinar Master",
      popular: true,
      benefits: [
        "50 contas Instagram",
        "Conta extra: R$ 3,50 / conta",
        "2.000 publicações por dia",
        "Publicações em várias contas",
        "Agendamento de publicações",
        "Métricas de desempenho",
      ],
    },
    {
      id: "creator",
      name: "Creator",
      tagline: "Zayonflow Creator",
      monthly: "349,90",
      cta: "Assinar Creator",
      popular: false,
      benefits: [
        "150 contas Instagram",
        "Conta extra: R$ 2,65 / conta",
        "4.000 publicações por dia",
        "Publicações em várias contas",
        "Agendamento de publicações",
        "Métricas de desempenho",
        "Zayon Creator: criador de contas",
        "Contas com foto, bio, 2FA e perfil pro",
        "Story com link e destaque automático",
      ],
    },
  ];

  /* estrelas de fundo — sempre, mesmo se planos falharem */
  const sky = document.getElementById("lp-sky");
  if (sky && !sky.childElementCount) {
    const n = window.matchMedia("(max-width: 700px)").matches ? 80 : 140;
    for (let i = 0; i < n; i++) {
      const d = document.createElement("i");
      d.className = "lp-dot";
      const size = 1 + Math.random() * 2.2;
      d.style.width = size + "px";
      d.style.height = size + "px";
      d.style.left = Math.random() * 100 + "%";
      d.style.top = Math.random() * 100 + "%";
      d.style.animationDelay = Math.random() * 5 + "s";
      d.style.animationDuration = 3 + Math.random() * 4 + "s";
      d.style.opacity = String(0.2 + Math.random() * 0.65);
      sky.appendChild(d);
    }
  }

  const grid = document.getElementById("lp-plans-grid");
  if (!grid) return;

  const loggedIn = document.body.dataset.loggedIn === "1";
  const currentPlan = (document.body.dataset.plan || "").trim().toLowerCase();

  function renderPlans() {
    grid.innerHTML = PLANS.map((p) => {
      const isFree = !!p.free;
      const price = isFree ? "0" : p.monthly;
      const period = isFree ? "/ 7 dias" : "/mês";
      const pop = p.popular ? " lp-plan--pop" : " lp-plan--back";
      const depth = " lp-plan--" + p.id;
      const tag = p.popular
        ? '<span class="lp-plan__tag">Mais popular</span>'
        : isFree
          ? '<span class="lp-plan__tag lp-plan__tag--free">Trial</span>'
          : "";
      const benefits = p.benefits
        .map((b) => {
          const hi = /criador de contas|conta extra|story com link|foto, bio/i.test(b) ? " lp-plan__list-item--hi" : "";
          return `<li class="${hi.trim()}">${b}</li>`;
        })
        .join("");
      let href = isFree
        ? "/register"
        : `/billing/checkout?plan=${encodeURIComponent(p.id)}&cycle=m`;
      let cta = p.cta;
      if (loggedIn && isFree) {
        href = "/dashboard";
        cta = currentPlan === "free" || !currentPlan ? "Plano atual" : "Voltar ao painel";
      } else if (loggedIn && currentPlan === p.id) {
        cta = "Renovar " + p.name;
      }
      return `
        <article class="lp-plan${pop}${depth}" data-plan="${p.id}">
          ${tag}
          <p class="lp-plan__brand">Zayonflow</p>
          <h3>${p.name}</h3>
          <div class="lp-plan__price">
            <span class="lp-plan__currency">R$</span>
            <span class="lp-plan__value">${price}</span>
            <small>${period}</small>
          </div>
          <a class="lp-plan__btn" href="${href}">${cta}</a>
          <ul class="lp-plan__list">${benefits}</ul>
        </article>`;
    }).join("");
  }

  renderPlans();
  if (document.body.dataset.plansPage === "1") {
    document.getElementById("planos")?.scrollIntoView({ block: "start" });
  }

  /* nav mobile */
  const toggle = document.getElementById("lp-nav-toggle");
  const drawer = document.getElementById("lp-drawer");
  if (toggle && drawer) {
    toggle.addEventListener("click", () => {
      const open = drawer.hasAttribute("hidden");
      if (open) drawer.removeAttribute("hidden");
      else drawer.setAttribute("hidden", "");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    drawer.querySelectorAll("a").forEach((a) => {
      a.addEventListener("click", () => {
        drawer.setAttribute("hidden", "");
        toggle.setAttribute("aria-expanded", "false");
      });
    });
  }

  window.ZAYON_LANDING_PLANS = PLANS;

  /* WhatsApp: some no scroll pra baixo no mobile; volta ao subir / no topo */
  const wa = document.querySelector(".zf-wa-float");
  if (wa) {
    let lastY = window.scrollY || 0;
    let ticking = false;
    const updateWa = () => {
      ticking = false;
      const y = window.scrollY || document.documentElement.scrollTop || 0;
      const goingDown = y > lastY + 6;
      const goingUp = y < lastY - 6;
      if (y < 48 || goingUp) wa.classList.remove("is-away");
      else if (goingDown && y > 120) wa.classList.add("is-away");
      lastY = y;
    };
    window.addEventListener(
      "scroll",
      () => {
        if (!ticking) {
          ticking = true;
          requestAnimationFrame(updateWa);
        }
      },
      { passive: true }
    );
  }
})();
