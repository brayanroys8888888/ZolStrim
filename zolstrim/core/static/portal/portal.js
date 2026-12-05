"use strict";
/* ==========================================================================
   zolstrim : Logique du portail client interactive & responsive
   Toutes les données texte passent par textContent / DOM APIs (conforme CSP)
   ========================================================================== */

(() => {
  const CONFIG = Object.assign({
    supportWhatsapp: "237692214183",
    pollMs: 3500,
    pollMax: 10,
    pushPollMax: 45,
    revealSeconds: 60,
  }, window.ZOLSTRIM_CONFIG);

  const TOKEN_KEY = "zolstrim.token";
  const PENDING_KEY = "zolstrim.pending";

  const STATUS = {
    active: { label: "Actif", tone: "ok" },
    suspended: { label: "Suspendu", tone: "warn" },
    expired: { label: "Expiré", tone: "off" },
    cancelled: { label: "Annulé", tone: "off" },
  };
  const LIVE = ["active", "suspended"];

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const navigate = (url) => window.location.assign(url);

  // État local de l'application
  let accountData = null;
  let subs = [];
  let offers = [];
  let publicOffers = [];
  let publicTrending = [];
  let trendingFilter = "all";
  let payments = [];
  let devices = [];
  let securityLogs = [];
  let operators = [];

  // Filtres actifs
  let activeTab = "offers";
  let filterCategory = "all";
  let filterStatus = "all";
  let filterSearch = "";
  let offerFilterType = "all";
  let landingOfferFilter = "all";
  let deviceFilterService = "all";
  let payFilterStatus = "all";
  let payFilterOperator = "all";

  let selectedOffer = null;
  let selectedOfferMonths = 1;
  let pendingOfferAfterAuth = null;
  let offerDeviceMode = "existing";
  let offerWaitToken = 0;

  let paying = null;
  let waitToken = 0;
  let secret = "";
  let countdown = null;

  // ------------------------------------------------------------ Formats & Dates
  const money = (n) => `${new Intl.NumberFormat("fr-FR").format(n || 0)} FCFA`;

  const parseDay = (iso) => {
    if (!iso) return new Date();
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d);
  };

  const formatDate = (iso) => {
    if (!iso) return "-";
    return parseDay(iso).toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });
  };

  const formatDateTime = (iso) => {
    if (!iso) return "-";
    const d = new Date(iso);
    return d.toLocaleDateString("fr-FR", {
      day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit"
    });
  };

  function dayDiff(iso) {
    if (!iso) return 0;
    const now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    return Math.round((parseDay(iso) - today) / 86400000);
  }

  function relativeDue(iso) {
    const n = dayDiff(iso);
    if (n > 1) return { text: `dans ${n} jours`, late: false, urgent: n <= 5, days: n };
    if (n === 1) return { text: "demain", late: false, urgent: true, days: 1 };
    if (n === 0) return { text: "aujourd'hui", late: false, urgent: true, days: 0 };
    if (n === -1) return { text: "en retard d'un jour", late: true, urgent: true, days: -1 };
    return { text: `en retard de ${-n} jours`, late: true, urgent: true, days: n };
  }

  // ------------------------------------------------------------ Toasts
  function showToast(message, type = "info") {
    const container = $("#toast-container");
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    toast.textContent = message;
    container.append(toast);
    setTimeout(() => {
      toast.style.opacity = "0";
      toast.style.transform = "translateY(1rem) scale(0.95)";
      toast.style.transition = "all 0.25s ease";
      setTimeout(() => toast.remove(), 250);
    }, 2500);
  }

  // ------------------------------------------------------------ API
  class ApiError extends Error {
    constructor(status, message) { super(message); this.status = status; }
  }

  async function api(path, { method = "GET", body, auth = true } = {}) {
    const headers = { Accept: "application/json" };
    if (body) headers["Content-Type"] = "application/json";
    const token = sessionStorage.getItem(TOKEN_KEY);
    if (auth && token) headers.Authorization = `Token ${token}`;

    let res;
    try {
      res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined, cache: "no-store" });
    } catch (_) {
      throw new ApiError(0, "Connexion impossible. Vérifie ton accès réseau.");
    }
    if (res.status === 401 && auth) {
      logout("Ta session a expiré. Reconnecte-toi.");
      throw new ApiError(401, "Session expirée.");
    }
    let data = null;
    try { data = await res.json(); } catch (_) { /* corps vide */ }
    if (!res.ok) {
      let message = (data && data.detail) || "Une erreur est survenue.";
      if (res.status === 429) message = "Trop de tentatives. Réessaie dans une minute.";
      else if (res.status >= 500) message = "Service momentanément indisponible.";
      throw new ApiError(res.status, message);
    }
    return data;
  }

  // ------------------------------------------------------------ Vues & Onglets
  function showView(name) {
    document.body.classList.toggle("is-landing", name === "login");
    $("#view-login").hidden = name !== "login";
    $("#view-home").hidden = name !== "home";
    $("#guest-nav").hidden = name !== "login";
    $("#user-nav").hidden = name !== "home";
    $("#bottom-nav").hidden = name !== "home";
    $("#support").hidden = name !== "home";
    if (name === "login") loadPublicOffers();
    const heading = $(name === "login" ? "#view-login h1" : "#greeting");
    if (heading) heading.focus({ preventScroll: true });
  }

  function showBanner(text, kind = "info") {
    const banner = $("#banner");
    banner.className = `banner banner-${kind}`;
    banner.textContent = text;
    banner.hidden = false;
  }
  const clearBanner = () => { $("#banner").hidden = true; };

  function switchTab(tabName) {
    activeTab = tabName;
    const tabs = [
      { id: "subs", btn: "#tab-btn-subs", panel: "#panel-subs" },
      { id: "offers", btn: "#tab-btn-offers", panel: "#panel-offers" },
      { id: "payments", btn: "#tab-btn-payments", panel: "#panel-payments" },
      { id: "devices", btn: "#tab-btn-devices", panel: "#panel-devices" },
      { id: "account", btn: "#tab-btn-account", panel: "#panel-account" },
    ];
    for (const tab of tabs) {
      const isCurrent = tab.id === tabName;
      const b = $(tab.btn);
      const p = $(tab.panel);
      if (b) {
        b.classList.toggle("active", isCurrent);
        b.setAttribute("aria-selected", String(isCurrent));
      }
      if (p) p.hidden = !isCurrent;
    }
    // Synchroniser la bottom nav mobile
    for (const btn of $$("#bottom-nav .bnav-btn")) {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    }
    // Remonter au contenu sur mobile
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // ------------------------------------------------------------ Déconnexion
  function logout(message) {
    const token = sessionStorage.getItem(TOKEN_KEY);
    if (token) {
      fetch("/api/auth/logout/", { method: "POST", headers: { Authorization: `Token ${token}` } }).catch(() => {});
    }
    sessionStorage.removeItem(TOKEN_KEY);
    accountData = null;
    subs = [];
    payments = [];
    devices = [];
    securityLogs = [];
    wipeCredentials();
    for (const id of ["#creds", "#pay"]) {
      const open = $(id);
      if (open && open.open) open.close();
    }
    $("#tickets").replaceChildren();
    showView("login");
    if (message) showBanner(message, "info"); else clearBanner();
  }

  // ------------------------------------------------------------ Authentification (Connexion & Inscription)
  const loginModal = $("#login-modal");
  const registerModal = $("#register-modal");
  const forgotModal = $("#forgot-modal");
  let forgotEmail = "";

  function openLoginModal() {
    $("#login-error").hidden = true;
    loginModal.showModal();
  }

  function openForgotModal() {
    if (loginModal.open) loginModal.close();
    $("#forgot-step1-error").hidden = true;
    $("#forgot-step2-error").hidden = true;
    $("#forgot-dev-hint").hidden = true;
    $("#forgot-step1-form").hidden = false;
    $("#forgot-step2-form").hidden = true;
    $("#forgot-email").value = "";
    forgotModal.showModal();
  }

  function openRegisterModal(offer = null) {
    pendingOfferAfterAuth = offer;
    $("#register-error").hidden = true;
    const banner = $("#reg-offer-banner");
    if (offer) {
      $("#reg-offer-title").textContent = offer.title;
      $("#reg-offer-price").textContent = `${money(offer.price_fcfa)} / mois`;
      banner.hidden = false;
    } else {
      banner.hidden = true;
    }
    registerModal.showModal();
  }

  $("#btn-open-login").addEventListener("click", openLoginModal);
  $("#btn-open-register").addEventListener("click", () => openRegisterModal(null));
  $("#hero-email-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const emailVal = $("#hero-email-input").value.trim();
    if (emailVal) $("#reg-email").value = emailVal;
    openRegisterModal(null);
  });

  $("#nf-trending-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-filter");
    if (!btn) return;
    $$("#nf-trending-chips .chip-filter").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    trendingFilter = btn.dataset.trend;
    renderTrendingItems();
  });

  $("#trend-prev").addEventListener("click", () => {
    $("#nf-trending-row").scrollBy({ left: -380, behavior: "smooth" });
  });
  $("#trend-next").addEventListener("click", () => {
    $("#nf-trending-row").scrollBy({ left: 380, behavior: "smooth" });
  });

  $("#nf-trending-row").addEventListener("click", (e) => {
    const card = e.target.closest(".nf-trend-card");
    if (!card) return;
    const targetType = card.dataset.offerTarget;
    if (targetType) {
      landingOfferFilter = targetType;
      $$("#landing-offer-chips .chip-filter").forEach((c) => c.classList.toggle("active", c.dataset.offerType === targetType));
      renderLandingOffers();
    }
    $("#landing-offers").scrollIntoView({ behavior: "smooth" });
  });
  $("#login-modal-close").addEventListener("click", () => loginModal.close());
  $("#register-modal-close").addEventListener("click", () => registerModal.close());
  loginModal.addEventListener("click", (e) => { if (e.target === loginModal) loginModal.close(); });
  registerModal.addEventListener("click", (e) => { if (e.target === registerModal) registerModal.close(); });

  $("#switch-to-register").addEventListener("click", () => {
    loginModal.close();
    openRegisterModal(pendingOfferAfterAuth);
  });
  $("#switch-to-login").addEventListener("click", () => {
    registerModal.close();
    openLoginModal();
  });

  $("#open-forgot-pw").addEventListener("click", openForgotModal);
  $("#forgot-modal-close").addEventListener("click", () => forgotModal.close());
  forgotModal.addEventListener("click", (e) => { if (e.target === forgotModal) forgotModal.close(); });
  $("#forgot-back-btn").addEventListener("click", () => {
    $("#forgot-step1-form").hidden = false;
    $("#forgot-step2-form").hidden = true;
  });

  $("#forgot-step1-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("#forgot-step1-error");
    const btn = $("#forgot-step1-submit");
    errEl.hidden = true;
    const email = $("#forgot-email").value.trim();
    if (!email) {
      errEl.textContent = "Entre ton adresse e-mail.";
      errEl.hidden = false;
      return;
    }
    btn.disabled = true;
    btn.textContent = "Envoi en cours…";
    try {
      const res = await api("/api/auth/forgot-password/", {
        method: "POST",
        auth: false,
        body: { email },
      });
      forgotEmail = email;
      $("#forgot-step1-form").hidden = true;
      $("#forgot-step2-form").hidden = false;
      $("#forgot-code").value = "";
      $("#forgot-new-pw").value = "";
      $("#forgot-confirm-pw").value = "";
      const hint = $("#forgot-dev-hint");
      if (res.dev_code) {
        hint.textContent = `Code de vérification (mode local) : ${res.dev_code}`;
        hint.hidden = false;
      } else {
        hint.textContent = res.detail || "Vérifie ta boîte e-mail pour récupérer ton code.";
        hint.hidden = false;
      }
    } catch (err) {
      errEl.textContent = err.message;
      errEl.hidden = false;
    } finally {
      btn.disabled = false;
      btn.textContent = "Recevoir le code";
    }
  });

  $("#forgot-step2-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("#forgot-step2-error");
    const btn = $("#forgot-step2-submit");
    errEl.hidden = true;

    const code = $("#forgot-code").value.trim();
    const new_password = $("#forgot-new-pw").value;
    const confirm_pw = $("#forgot-confirm-pw").value;

    if (!code || !new_password) {
      errEl.textContent = "Entre le code et le nouveau mot de passe.";
      errEl.hidden = false;
      return;
    }
    if (new_password.length < 6) {
      errEl.textContent = "Le nouveau mot de passe doit contenir au moins 6 caractères.";
      errEl.hidden = false;
      return;
    }
    if (new_password !== confirm_pw) {
      errEl.textContent = "Les deux mots de passe ne correspondent pas.";
      errEl.hidden = false;
      return;
    }

    btn.disabled = true;
    btn.textContent = "Réinitialisation…";
    try {
      const res = await api("/api/auth/reset-password/", {
        method: "POST",
        auth: false,
        body: { email: forgotEmail, code, new_password },
      });
      if (res.token) sessionStorage.setItem(TOKEN_KEY, res.token);
      forgotModal.close();
      clearBanner();
      await enterHome();
      showToast("Mot de passe réinitialisé !", "ok");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.hidden = false;
    } finally {
      btn.disabled = false;
      btn.textContent = "Réinitialiser et me connecter";
    }
  });

  // Landing page : offres publiques & tendances
  async function loadPublicOffers() {
    try {
      const [offersRes, trendRes] = await Promise.all([
        api("/api/offers/", { auth: false }),
        api("/api/trending/", { auth: false }),
      ]);
      publicOffers = offersRes || [];
      publicTrending = trendRes || [];
      renderLandingOffers();
      renderTrendingItems();
    } catch (_) {}
  }

  function renderTrendingItems() {
    const row = $("#nf-trending-row");
    const tpl = $("#trending-card-tpl");
    if (!row || !tpl) return;
    row.replaceChildren();
    const filtered = publicTrending.filter((t) => trendingFilter === "all" || t.category === trendingFilter);
    for (const item of filtered) {
      const node = tpl.content.firstElementChild.cloneNode(true);
      node.dataset.trendCat = item.category;
      node.dataset.offerTarget = item.offer_target;
      $(".nf-rank", node).textContent = String(item.rank);
      const img = $("img", node);
      img.src = item.poster_url || "";
      img.alt = item.title;
      const tag = $(".nf-live-tag", node);
      tag.textContent = item.badge || "";
      tag.hidden = !item.badge;
      if (item.badge_hot) tag.classList.add("hot");
      $(".nf-trend-meta strong", node).textContent = item.title;
      const subParts = [item.platform, item.subtitle].filter(Boolean);
      $(".nf-trend-meta span", node).textContent = subParts.join(" • ");
      row.append(node);
    }
  }

  function renderLandingOffers() {
    const grid = $("#landing-offers-grid");
    if (!grid) return;
    grid.replaceChildren();
    const filtered = publicOffers.filter((o) => landingOfferFilter === "all" || o.type === landingOfferFilter);
    const tpl = $("#offer-card-tpl");
    for (const offer of filtered) {
      const node = tpl.content.firstElementChild.cloneNode(true);
      node.classList.add(`offer-${offer.type}`);
      $(".offer-type-pill", node).textContent = offer.category;
      $(".offer-promo-badge", node).textContent = offer.badge || "";
      $(".offer-promo-badge", node).hidden = !offer.badge;
      $(".offer-title", node).textContent = offer.title;
      $(".offer-subtitle", node).textContent = offer.subtitle;

      const servicesRow = $(".offer-services-row", node);
      for (const srv of offer.services || []) {
        const tag = document.createElement("span");
        tag.className = "offer-service-tag";
        tag.textContent = srv;
        servicesRow.append(tag);
      }

      const oldPriceEl = $(".offer-old-price", node);
      if (offer.original_price_fcfa) {
        oldPriceEl.textContent = money(offer.original_price_fcfa);
        oldPriceEl.hidden = false;
      } else {
        oldPriceEl.hidden = true;
      }
      $(".offer-price", node).textContent = money(offer.price_fcfa);

      const featList = $(".offer-features", node);
      for (const feat of offer.features || []) {
        const li = document.createElement("li");
        li.textContent = feat;
        featList.append(li);
      }

      $(".offer-active-pill", node).hidden = true;
      const btn = $(".offer-order-btn", node);
      btn.textContent = "Choisir cette offre";
      btn.addEventListener("click", () => openRegisterModal(offer));
      grid.append(node);
    }
  }

  $("#landing-offer-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-filter");
    if (!btn) return;
    $$("#landing-offer-chips .chip-filter").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    landingOfferFilter = btn.dataset.offerType;
    renderLandingOffers();
  });

  $("#login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const error = $("#login-error");
    const button = $("#login-submit");
    const username = $("#username").value.replace(/\s+/g, "");
    const password = $("#password").value;
    error.hidden = true;
    if (!username || !password) {
      error.textContent = "Entre ton numéro WhatsApp et ton mot de passe.";
      error.hidden = false;
      return;
    }
    button.disabled = true;
    button.textContent = "Connexion en cours…";
    try {
      const { token } = await api("/api/auth/login/", { method: "POST", body: { username, password }, auth: false });
      sessionStorage.setItem(TOKEN_KEY, token);
      $("#password").value = "";
      if (loginModal.open) loginModal.close();
      clearBanner();
      await enterHome();
      showToast("Connexion réussie !", "ok");
      if (pendingOfferAfterAuth) {
        const match = offers.find((o) => o.id === pendingOfferAfterAuth.id) || pendingOfferAfterAuth;
        pendingOfferAfterAuth = null;
        openOfferModal(match);
      }
    } catch (err) {
      error.textContent = err.status === 401 ? "Numéro ou mot de passe incorrect." : err.message;
      error.hidden = false;
    } finally {
      button.disabled = false;
      button.textContent = "Se connecter";
    }
  });

  $("#register-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const errEl = $("#register-error");
    const submitBtn = $("#register-submit");
    errEl.hidden = true;

    const first_name = $("#reg-firstname").value.trim();
    const last_name = $("#reg-lastname").value.trim();
    const phone = $("#reg-phone").value.replace(/\s+/g, "");
    const email = $("#reg-email").value.trim();
    const password = $("#reg-password").value;

    if (!first_name || !last_name || !phone || !email || !password) {
      errEl.textContent = "Merci de remplir tous les champs.";
      errEl.hidden = false;
      return;
    }
    if (password.length < 6) {
      errEl.textContent = "Le mot de passe doit contenir au moins 6 caractères.";
      errEl.hidden = false;
      return;
    }

    submitBtn.disabled = true;
    submitBtn.textContent = "Création du compte…";
    try {
      const { token } = await api("/api/auth/register/", {
        method: "POST",
        auth: false,
        body: { first_name, last_name, phone, email, password },
      });
      sessionStorage.setItem(TOKEN_KEY, token);
      $("#register-form").reset();
      if (registerModal.open) registerModal.close();
      clearBanner();
      await enterHome();
      showToast("Compte créé avec succès !", "ok");
      if (pendingOfferAfterAuth) {
        const match = offers.find((o) => o.id === pendingOfferAfterAuth.id) || pendingOfferAfterAuth;
        pendingOfferAfterAuth = null;
        openOfferModal(match);
      }
    } catch (err) {
      errEl.textContent = err.message;
      errEl.hidden = false;
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "Créer mon compte";
    }
  });

  $("#logout").addEventListener("click", () => {
    logout("Tu as été déconnecté avec succès.");
    showToast("Déconnexion effectuée.");
  });

  $("#btn-refresh").addEventListener("click", async () => {
    const btn = $("#btn-refresh");
    btn.style.transform = "rotate(360deg)";
    btn.disabled = true;
    try {
      await refreshData();
      showToast("Données actualisées avec succès", "ok");
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setTimeout(() => {
        btn.style.transform = "none";
        btn.disabled = false;
      }, 300);
    }
  });

  // ------------------------------------------------------------ Chargement données
  async function refreshData() {
    const data = await api("/api/me/");
    accountData = data;
    subs = data.subscriptions || [];
    offers = data.offers || [];
    payments = data.payments || [];
    devices = data.devices || [];
    securityLogs = data.security_logs || [];
    operators = data.operators || [];

    renderDashboardHero();
    buildCategoryFilters(data.service_categories || []);
    buildDeviceServiceFilters(data.device_services || []);
    renderTickets();
    renderOffers();
    renderPayments();
    renderDevices();
    renderSecurityLogs();
    renderAccountPanel();
  }

  async function enterHome() {
    await refreshData();
    showView("home");
    switchTab(activeTab);
    await handleReturn();
  }

  // ------------------------------------------------------------ Dashboard Hero
  function renderDashboardHero() {
    const client = accountData.client || {};
    const stats = accountData.stats || {};
    const firstName = (client.full_name || accountData.full_name || "Client").split(" ")[0];

    $("#greeting").textContent = `Bonjour ${firstName}`;
    $("#lead").textContent = subs.length
      ? "Gère tes profils de streaming, surveille tes appareils et renouvelle tes accès."
      : "Bienvenue sur ton espace zolstrim.";

    $("#user-short-name").textContent = firstName;
    $("#user-avatar").textContent = firstName.charAt(0).toUpperCase();

    // Badges dans les onglets
    $("#badge-subs-count").textContent = subs.length;
    $("#badge-offers-count").textContent = offers.length;
    $("#badge-payments-count").textContent = payments.length;
    $("#badge-devices-count").textContent = devices.length;

    // Cartes statistiques rapides
    const activeSubs = stats.active_subscriptions || 0;
    $("#stat-active-subs").textContent = activeSubs;
    $("#stat-devices-count").textContent = `${devices.length || 1} enrôlé`;
    $("#stat-total-spent").textContent = money(stats.total_spent_fcfa || 0);

    // Calcul de l'échéance la plus proche
    const activeList = subs.filter((s) => s.status === "active" && s.next_due_date);
    if (activeList.length > 0) {
      activeList.sort((a, b) => dayDiff(a.next_due_date) - dayDiff(b.next_due_date));
      const nearest = activeList[0];
      const rel = relativeDue(nearest.next_due_date);
      $("#stat-due-val").textContent = rel.text;
      $("#stat-due-label").textContent = `Prochain : ${nearest.service}`;
      if (rel.late) $("#stat-due-val").style.color = "var(--error)";
      else if (rel.urgent) $("#stat-due-val").style.color = "var(--warn)";
      else $("#stat-due-val").style.color = "var(--ok)";
    } else {
      $("#stat-due-val").textContent = "Aucune";
      $("#stat-due-label").textContent = "Prochaine échéance";
      $("#stat-due-val").style.color = "var(--muted)";
    }
  }

  // ------------------------------------------------------------ Filtres Abonnements
  function buildCategoryFilters(serverCategories) {
    const container = $("#category-chips");
    container.replaceChildren();

    const allBtn = document.createElement("button");
    allBtn.className = `chip-filter ${filterCategory === "all" ? "active" : ""}`;
    allBtn.type = "button";
    allBtn.dataset.filterType = "category";
    allBtn.dataset.val = "all";
    allBtn.textContent = "Tous les types";
    container.append(allBtn);

    // Rassembler les catégories uniques
    const catSet = new Set(serverCategories);
    for (const s of subs) {
      if (s.service_category) catSet.add(s.service_category);
      if (s.service) catSet.add(s.service); // Permettre aussi de filtrer par nom de service !
    }

    for (const cat of catSet) {
      const btn = document.createElement("button");
      btn.className = `chip-filter ${filterCategory === cat ? "active" : ""}`;
      btn.type = "button";
      btn.dataset.filterType = "category";
      btn.dataset.val = cat;
      btn.textContent = cat;
      container.append(btn);
    }
  }

  // Écouteurs pour les filtres d'abonnements
  $("#category-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-filter");
    if (!btn) return;
    $$("#category-chips .chip-filter").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    filterCategory = btn.dataset.val;
    renderTickets();
  });

  $("#status-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-filter");
    if (!btn) return;
    $$("#status-chips .chip-filter").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    filterStatus = btn.dataset.val;
    renderTickets();
  });

  $("#sub-search").addEventListener("input", (e) => {
    filterSearch = e.target.value.trim().toLowerCase();
    $("#sub-search-clear").hidden = !filterSearch;
    renderTickets();
  });

  $("#sub-search-clear").addEventListener("click", () => {
    $("#sub-search").value = "";
    filterSearch = "";
    $("#sub-search-clear").hidden = true;
    renderTickets();
    $("#sub-search").focus();
  });

  const resetAllSubFilters = () => {
    filterCategory = "all";
    filterStatus = "all";
    filterSearch = "";
    $("#sub-search").value = "";
    $("#sub-search-clear").hidden = true;
    $$("#category-chips .chip-filter").forEach((c) => c.classList.toggle("active", c.dataset.val === "all"));
    $$("#status-chips .chip-filter").forEach((c) => c.classList.toggle("active", c.dataset.val === "all"));
    renderTickets();
  };

  $("#btn-reset-filters").addEventListener("click", resetAllSubFilters);
  $("#empty-reset-btn").addEventListener("click", resetAllSubFilters);

  // ------------------------------------------------------------ Rendu des Abonnements
  function renderTickets() {
    const box = $("#tickets");
    box.replaceChildren();

    // 1. Filtrage
    const filtered = subs.filter((sub) => {
      // Filtre catégorie / service
      if (filterCategory !== "all") {
        const matchCat = sub.service_category && sub.service_category.toLowerCase() === filterCategory.toLowerCase();
        const matchName = sub.service && sub.service.toLowerCase() === filterCategory.toLowerCase();
        if (!matchCat && !matchName) return false;
      }

      // Filtre statut
      if (filterStatus !== "all") {
        if (filterStatus === "active" && sub.status !== "active") return false;
        if (filterStatus === "suspended" && sub.status !== "suspended") return false;
        if (filterStatus === "ended" && LIVE.includes(sub.status)) return false;
        if (filterStatus === "due_soon") {
          if (sub.status !== "active" || !sub.next_due_date) return false;
          const diff = dayDiff(sub.next_due_date);
          if (diff > 5) return false; // Pas urgent
        }
      }

      // Filtre recherche textuelle
      if (filterSearch) {
        const text = `${sub.service} ${sub.profile} ${sub.plan_name || ""} #${sub.id}`.toLowerCase();
        if (!text.includes(filterSearch)) return false;
      }

      return true;
    });

    // 2. Gestion de l'affichage des états vides
    $("#empty").hidden = subs.length > 0;
    const hasFilters = filterCategory !== "all" || filterStatus !== "all" || filterSearch !== "";
    $("#search-empty").hidden = filtered.length > 0 || subs.length === 0;
    $("#btn-reset-filters").hidden = !hasFilters;

    const countLabel = $("#filter-results-count");
    if (subs.length === 0) {
      countLabel.textContent = "Aucun abonnement";
    } else if (hasFilters) {
      countLabel.textContent = `${filtered.length} abonnement(s) affiché(s) sur ${subs.length}`;
    } else {
      countLabel.textContent = `${subs.length} abonnement(s) actif(s)`;
    }

    // 3. Tri et construction des cartes tickets
    const rank = (s) => (s.status === "active" ? 0 : s.status === "suspended" ? 1 : 2);
    const template = $("#ticket-tpl");

    for (const sub of filtered.slice().sort((a, b) => rank(a) - rank(b))) {
      const node = template.content.firstElementChild.cloneNode(true);
      const status = STATUS[sub.status] || { label: sub.status, tone: "off" };
      const live = LIVE.includes(sub.status);

      node.dataset.subId = sub.id;
      $(".service", node).textContent = sub.service;
      $(".service-category-tag", node).textContent = sub.service_category || "Streaming";
      $(".plan-name", node).textContent = sub.plan_name ? `${sub.plan_name} • 1 écran` : "Profil Partagé";
      $(".profile-name", node).textContent = sub.profile;
      $(".badge-text", node).textContent = status.label;
      $(".badge", node).dataset.tone = status.tone;
      $(".ref-id", node).textContent = `${sub.id}`;
      $(".price-val", node).textContent = money(sub.monthly_price_fcfa);

      // Copie rapide du profil
      const btnCopyProf = $(".btn-copy-mini", node);
      btnCopyProf.addEventListener("click", async () => {
        const ok = await copyText(sub.profile);
        if (ok) showToast(`Profil « ${sub.profile} » copié !`, "ok");
      });

      // Gestion des dates et jauges
      const note = $(".note", node);
      const progressFill = $(".due-progress-fill", node);

      if (live) {
        $(".due-date", node).textContent = formatDate(sub.next_due_date);
        const rel = relativeDue(sub.next_due_date);
        const relNode = $(".due-rel", node);
        relNode.textContent = rel.text;
        if (rel.late) relNode.dataset.late = "";

        // Jauge de temps
        const remaining = Math.max(0, rel.days);
        const percent = Math.min(100, Math.max(8, (remaining / 30) * 100));
        progressFill.style.width = `${percent}%`;
        if (rel.late) progressFill.className = "due-progress-fill late";
        else if (rel.urgent) progressFill.className = "due-progress-fill warn";
        else progressFill.className = "due-progress-fill";
      } else {
        $(".due", node).hidden = true;
        $(".price-tag", node).hidden = true;
        $(".due-progress-wrap", node).hidden = true;
        note.textContent = sub.terminated_reason || "Cet abonnement est terminé. Écris-nous pour obtenir un nouveau profil.";
        note.hidden = false;
      }

      if (sub.status === "suspended") {
        note.textContent = "Ton accès est suspendu. Règle ton paiement pour le rétablir immédiatement.";
        note.hidden = false;
      }

      const credsButton = $(".act-creds", node);
      const payButton = $(".act-pay", node);
      const payText = $(".act-pay-text", node);

      credsButton.hidden = sub.status !== "active";
      payButton.hidden = !live;
      payText.textContent = `Renouveler (${money(sub.monthly_price_fcfa)})`;
      $(".actions", node).hidden = !live;

      credsButton.addEventListener("click", () => openCredentials(sub, credsButton));
      payButton.addEventListener("click", () => openPay(sub));

      box.append(node);
    }
  }

  // ------------------------------------------------------------ Historique des Paiements
  $("#pay-status-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-filter");
    if (!btn) return;
    $$("#pay-status-chips .chip-filter").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    payFilterStatus = btn.dataset.val;
    renderPayments();
  });

  $("#pay-operator-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-filter");
    if (!btn) return;
    $$("#pay-operator-chips .chip-filter").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    payFilterOperator = btn.dataset.val;
    renderPayments();
  });

  function renderPayments() {
    const box = $("#payments-list");
    box.replaceChildren();

    // Résumé
    const successCount = payments.filter((p) => p.status === "success").length;
    const pendingCount = payments.filter((p) => p.status === "pending").length;
    $("#summary-success-count").textContent = `${successCount} validé(s)`;
    $("#summary-pending-count").textContent = `${pendingCount} en attente`;

    const filtered = payments.filter((p) => {
      if (payFilterStatus !== "all" && p.status !== payFilterStatus) return false;
      if (payFilterOperator !== "all" && (p.operator || "").toLowerCase() !== payFilterOperator.toLowerCase()) return false;
      return true;
    });

    $("#payments-empty").hidden = filtered.length > 0;

    const template = $("#payment-card-tpl");
    for (const p of filtered) {
      const node = template.content.firstElementChild.cloneNode(true);
      const opBadge = $(".pay-operator-badge", node);
      const opCode = (p.operator || "").toLowerCase();
      opBadge.textContent = opCode ? opCode.toUpperCase() : "PAIEMENT";
      if (opCode === "mtn") opBadge.className = "pay-operator-badge mtn";
      else if (opCode === "orange") opBadge.className = "pay-operator-badge orange";
      else opBadge.className = "pay-operator-badge default";

      $(".pay-service", node).textContent = p.service || "Abonnement";
      $(".pay-profile", node).textContent = p.profile ? `(${p.profile})` : "";
      $(".pay-date", node).textContent = formatDateTime(p.created_at || p.paid_at);
      $(".pay-ref", node).textContent = `Réf: ${p.provider_reference || `#${p.id}`}`;

      $(".pay-total", node).textContent = money(p.total_paid_fcfa || p.amount_net_fcfa);
      const feeText = p.provider_fee_fcfa > 0 ? `Net ${money(p.amount_net_fcfa)} + ${money(p.provider_fee_fcfa)} frais` : "Sans frais ajoutés";
      $(".pay-fee-breakdown", node).textContent = feeText;

      const badge = $(".pay-badge", node);
      badge.className = `pay-badge ${p.status}`;
      badge.textContent = p.status_label || (p.status === "success" ? "Confirmé" : p.status === "pending" ? "En attente" : "Échoué");

      const retryBtn = $(".btn-retry-pay", node);
      if (p.status === "failed") {
        retryBtn.hidden = false;
        retryBtn.addEventListener("click", () => {
          const sub = subs.find((s) => s.id === p.subscription_id);
          if (sub) openPay(sub);
          else showToast("Abonnement introuvable pour réessayer.", "error");
        });
      }

      box.append(node);
    }
  }

  // ------------------------------------------------------------ Appareils & Sécurité
  function deviceIconFor(type) {
    const t = (type || "").toLowerCase();
    if (t.includes("tv")) return "fa-solid fa-tv";
    if (t.includes("ordi") || t.includes("pc") || t.includes("mac")) return "fa-solid fa-laptop";
    if (t.includes("tab")) return "fa-solid fa-tablet-screen-button";
    if (t.includes("console")) return "fa-solid fa-gamepad";
    return "fa-solid fa-mobile-screen-button";
  }

  function buildDeviceServiceFilters(servicesList) {
    const container = $("#device-service-chips");
    if (!container) return;
    container.replaceChildren();

    const allBtn = document.createElement("button");
    allBtn.className = `chip-filter ${deviceFilterService === "all" ? "active" : ""}`;
    allBtn.type = "button";
    allBtn.dataset.deviceService = "all";
    allBtn.textContent = "Tous les services";
    container.append(allBtn);

    const srvSet = new Set(servicesList || []);
    for (const d of devices) {
      for (const s of d.services || []) srvSet.add(s);
    }

    for (const srv of srvSet) {
      const btn = document.createElement("button");
      btn.className = `chip-filter ${deviceFilterService === srv ? "active" : ""}`;
      btn.type = "button";
      btn.dataset.deviceService = srv;
      btn.textContent = srv;
      container.append(btn);
    }
  }

  $("#device-service-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-filter");
    if (!btn) return;
    $$("#device-service-chips .chip-filter").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    deviceFilterService = btn.dataset.deviceService;
    renderDevices();
  });

  function renderDevices() {
    const box = $("#devices-list");
    box.replaceChildren();

    const filtered = devices.filter((d) => {
      if (deviceFilterService === "all") return true;
      return (d.services || []).some((s) => s.toLowerCase() === deviceFilterService.toLowerCase());
    });

    const empty = $("#devices-empty");
    if (!filtered.length) {
      empty.hidden = false;
      return;
    }
    empty.hidden = true;

    const template = $("#device-card-tpl");
    for (const d of filtered) {
      const node = template.content.firstElementChild.cloneNode(true);
      $(".device-icon", node).className = `device-icon ${deviceIconFor(d.device_type)}`;
      $(".device-name", node).textContent = d.device_label || d.model || "Appareil";
      const typeParts = [d.device_type, d.model].filter(Boolean);
      $(".device-meta-type", node).textContent = typeParts.join(" • ");

      const tagsBox = $(".device-profiles-tags", node);
      const linked = d.profiles || [];
      if (linked.length) {
        for (const p of linked) {
          const pill = document.createElement("span");
          pill.className = "device-profile-pill";
          pill.textContent = `${p.service} • ${p.name}`;
          tagsBox.append(pill);
        }
      } else {
        const pill = document.createElement("span");
        pill.className = "device-profile-pill";
        pill.textContent = d.service && d.service !== "Non lié" ? d.service : "Aucun profil lié";
        tagsBox.append(pill);
      }

      $(".device-dates", node).textContent = `Enrôlé le ${formatDate(d.enrolled_at || d.activated_at)}`;

      const delBtn = $(".btn-delete-device", node);
      delBtn.addEventListener("click", async () => {
        if (!window.confirm(`Supprimer l'appareil "${d.device_label}" ?`)) return;
        delBtn.disabled = true;
        try {
          await api(`/api/me/devices/${d.id}/`, { method: "DELETE" });
          showToast("Appareil supprimé.", "ok");
          await refreshData();
        } catch (err) {
          showToast(err.message, "error");
          delBtn.disabled = false;
        }
      });

      box.append(node);
    }
  }

  // Modal Ajouter un appareil
  const addDeviceDialog = $("#add-device-modal");
  $("#btn-open-add-device").addEventListener("click", () => {
    $("#add-device-form").reset();
    $("#add-device-error").hidden = true;
    const profSelect = $("#dev-profile-input");
    profSelect.replaceChildren();
    const emptyOpt = document.createElement("option");
    emptyOpt.value = "";
    emptyOpt.textContent = "-- Aucun profil pour l'instant --";
    profSelect.append(emptyOpt);
    for (const s of subs.filter((x) => LIVE.includes(x.status))) {
      const opt = document.createElement("option");
      opt.value = String(s.profile_id);
      opt.textContent = `${s.service} — ${s.profile}`;
      profSelect.append(opt);
    }
    addDeviceDialog.showModal();
  });
  $("#add-device-close").addEventListener("click", () => addDeviceDialog.close());
  addDeviceDialog.addEventListener("click", (e) => { if (e.target === addDeviceDialog) addDeviceDialog.close(); });

  $("#add-device-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("#add-device-error");
    errEl.hidden = true;
    const label = $("#dev-label-input").value.trim();
    if (!label) {
      errEl.textContent = "Indique le nom de l'appareil.";
      errEl.hidden = false;
      return;
    }
    const submitBtn = $("#add-device-submit");
    submitBtn.disabled = true;
    try {
      const profileVal = $("#dev-profile-input").value;
      await api("/api/me/devices/", {
        method: "POST",
        body: {
          device_label: label,
          device_type: $("#dev-type-input").value,
          model: $("#dev-model-input").value.trim(),
          profile_id: profileVal ? Number(profileVal) : null,
        },
      });
      addDeviceDialog.close();
      showToast("Appareil ajouté avec succès !", "ok");
      await refreshData();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.hidden = false;
    } finally {
      submitBtn.disabled = false;
    }
  });

  function renderSecurityLogs() {
    const box = $("#security-logs-list");
    box.replaceChildren();

    const empty = $("#security-logs-empty");
    if (!securityLogs.length) {
      empty.hidden = false;
      return;
    }
    empty.hidden = true;

    const template = $("#log-item-tpl");
    for (const l of securityLogs) {
      const node = template.content.firstElementChild.cloneNode(true);
      $(".log-service", node).textContent = `Consultation mot de passe • ${l.service}`;
      $(".log-time", node).textContent = formatDateTime(l.accessed_at);
      $(".log-desc", node).textContent = l.success ? "Identifiants affichés et masqués avec succès" : "Tentative d'accès refusée";
      if (!l.success) {
        $(".log-dot", node).className = "log-dot error";
      }
      box.append(node);
    }
  }

  // ------------------------------------------------------------ Mon Compte
  function renderAccountPanel() {
    const client = accountData.client || {};
    $("#acc-name").textContent = client.full_name || "-";
    $("#acc-email").textContent = client.email || "-";
    $("#acc-phone").textContent = client.whatsapp || "-";
    $("#acc-since").textContent = client.created_at ? formatDate(client.created_at) : "Nouveau client";

    const statusBadge = $("#acc-status-badge");
    statusBadge.textContent = client.status === "active" ? "Compte Actif" : client.status;
    statusBadge.className = `badge-mini ${client.status === "active" ? "ok" : ""}`;

    const waNum = (CONFIG.supportWhatsapp || "237692214183").replace(/\D/g, "");
    const msg = encodeURIComponent(`Bonjour zolstrim, je suis ${client.full_name || "un client"} (WhatsApp: ${client.whatsapp || ""}). J'ai une question concernant mes abonnements.`);
    $("#btn-direct-whatsapp").href = `https://wa.me/${waNum}?text=${msg}`;
    $("#empty-whatsapp-btn").href = `https://wa.me/${waNum}?text=${msg}`;
  }

  $("#change-pw-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = $("#cpw-error");
    const submitBtn = $("#cpw-submit");
    errEl.hidden = true;

    const current_password = $("#cpw-current").value;
    const new_password = $("#cpw-new").value;
    const confirm_pw = $("#cpw-confirm").value;

    if (!current_password || !new_password) {
      errEl.textContent = "Remplis tous les champs.";
      errEl.hidden = false;
      return;
    }
    if (new_password.length < 6) {
      errEl.textContent = "Le nouveau mot de passe doit contenir au moins 6 caractères.";
      errEl.hidden = false;
      return;
    }
    if (new_password !== confirm_pw) {
      errEl.textContent = "Les deux nouveaux mots de passe ne correspondent pas.";
      errEl.hidden = false;
      return;
    }

    submitBtn.disabled = true;
    submitBtn.textContent = "Mise à jour…";
    try {
      const res = await api("/api/auth/change-password/", {
        method: "POST",
        body: { current_password, new_password },
      });
      if (res.token) sessionStorage.setItem(TOKEN_KEY, res.token);
      $("#change-pw-form").reset();
      showToast("Mot de passe modifié avec succès !", "ok");
    } catch (err) {
      errEl.textContent = err.message;
      errEl.hidden = false;
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "Mettre à jour le mot de passe";
    }
  });

  // ------------------------------------------------------------ Modal Identifiants
  const MASK = "••••••••••••••";

  async function openCredentials(sub, button) {
    button.disabled = true;
    try {
      const creds = await api(`/api/me/subscriptions/${sub.id}/credentials/`, { method: "POST" });
      secret = creds.password;
      $("#cred-email").textContent = creds.email;
      $("#cred-password").textContent = MASK;
      $("#cred-profile").textContent = creds.profile;
      const pinField = $("#cred-pin-field");
      if (creds.pin) {
        $("#cred-pin").textContent = creds.pin;
        pinField.hidden = false;
      } else {
        $("#cred-pin").textContent = "";
        pinField.hidden = true;
      }
      $("#toggle-pw").textContent = "Afficher";
      $("#toggle-pw").setAttribute("aria-pressed", "false");
      $("#creds").showModal();
      startCountdown();
    } catch (err) {
      if (err.status === 403) showBanner("Accès refusé : cet abonnement n'est plus actif.", "error");
      else if (err.status !== 401) showBanner(err.message, "error");
    } finally {
      button.disabled = false;
    }
  }

  function startCountdown() {
    clearInterval(countdown);
    let left = CONFIG.revealSeconds;
    const total = CONFIG.revealSeconds;
    const timer = $("#creds-timer");
    const progress = $("#creds-progress");

    const tick = () => {
      timer.textContent = `Cette fenêtre se fermera automatiquement dans ${left} s.`;
      if (progress) progress.style.width = `${Math.max(0, (left / total) * 100)}%`;
      if (left-- <= 0) $("#creds").close();
    };
    tick();
    countdown = setInterval(tick, 1000);
  }

  function wipeCredentials() {
    clearInterval(countdown);
    secret = "";
    $("#cred-email").textContent = "";
    $("#cred-password").textContent = "";
    $("#cred-profile").textContent = "";
    $("#cred-pin").textContent = "";
    $("#cred-pin-field").hidden = true;
    $("#creds-timer").textContent = "";
    if ($("#creds-progress")) $("#creds-progress").style.width = "100%";
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (_) {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.cssText = "position:fixed;opacity:0";
      document.body.append(area);
      area.select();
      let done = false;
      try { done = document.execCommand("copy"); } catch (_) {}
      area.remove();
      return done;
    }
  }

  const credsDialog = $("#creds");
  credsDialog.addEventListener("close", wipeCredentials);
  credsDialog.addEventListener("click", (event) => { if (event.target === credsDialog) credsDialog.close(); });
  $("#creds-close").addEventListener("click", () => credsDialog.close());

  $("#toggle-pw").addEventListener("click", (event) => {
    const shown = event.currentTarget.getAttribute("aria-pressed") === "true";
    event.currentTarget.setAttribute("aria-pressed", String(!shown));
    event.currentTarget.textContent = shown ? "Afficher" : "Masquer";
    $("#cred-password").textContent = shown ? MASK : secret;
  });

  for (const button of document.querySelectorAll("[data-copy]")) {
    button.addEventListener("click", async () => {
      const type = button.dataset.copy;
      const value = type === "password" ? secret : type === "pin" ? $("#cred-pin").textContent : $("#cred-email").textContent;
      const done = await copyText(value);
      if (done) {
        button.classList.add("copied");
        setTimeout(() => button.classList.remove("copied"), 1500);
        const msg = type === "password" ? "Mot de passe copié !" : type === "pin" ? "Code PIN copié !" : "E-mail copié !";
        showToast(msg, "ok");
      }
    });
  }

  // ------------------------------------------------------------ Modal Paiement
  const payDialog = $("#pay");

  function showPayForm(errorText = "") {
    $("#pay-form").hidden = false;
    $("#pay-wait").hidden = true;
    const error = $("#pay-error");
    error.textContent = errorText;
    error.hidden = !errorText;
    $("#pay-submit").disabled = false;
    $("#pay-submit").textContent = "Valider et payer";
  }

  function buildOperatorOption(op, radioName, checked) {
    const label = document.createElement("label");
    label.className = "op";
    const input = document.createElement("input");
    input.type = "radio";
    input.name = radioName;
    input.value = op.code;
    if (checked) input.checked = true;

    const code = (op.code || "").toLowerCase();
    const badge = document.createElement("span");
    badge.className = `op-badge ${code === "mtn" ? "mtn" : code === "orange" ? "orange" : "default"}`;
    badge.textContent = code === "mtn" ? "MTN" : code === "orange" ? "OM" : code.toUpperCase().slice(0, 3);
    badge.setAttribute("aria-hidden", "true");

    const text = document.createElement("span");
    text.textContent = op.label;
    label.append(input, badge, text);
    return label;
  }

  function openPay(sub) {
    if (!operators.length) {
      showBanner("Le paiement est momentanément indisponible. Réessaie plus tard.", "error");
      return;
    }
    paying = sub;
    waitToken++;

    $("#pay-service-name").textContent = sub.service;
    $("#pay-profile-name").textContent = sub.profile;
    $("#pay-amount").textContent = money(sub.monthly_price_fcfa);

    const box = $("#pay-operators");
    box.replaceChildren();

    operators.forEach((op, index) => {
      box.append(buildOperatorOption(op, "operator", index === 0));
    });

    showPayForm();
    payDialog.showModal();
    const phoneInput = $("#pay-phone");
    phoneInput.value = (accountData && accountData.client && accountData.client.whatsapp) || "";
    phoneInput.focus();
  }

  payDialog.addEventListener("close", () => { waitToken++; });
  payDialog.addEventListener("click", (event) => { if (event.target === payDialog) payDialog.close(); });
  $("#pay-close").addEventListener("click", () => payDialog.close());

  function renderWaitLoader(prefix, state, { title, text, timer = "", actions = [] } = {}) {
    const box = $(`#${prefix}-wait`);
    const iconWrap = $(`#${prefix}-wait-icon`);
    const titleEl = $(`#${prefix}-wait-title`);
    const textEl = $(`#${prefix}-wait-text`);
    const timerEl = $(`#${prefix}-wait-timer`);
    const actionsEl = $(`#${prefix}-wait-actions`);

    box.dataset.state = state;
    iconWrap.replaceChildren();
    if (state === "pending") {
      const sp = document.createElement("div");
      sp.className = "wait-spinner";
      iconWrap.append(sp);
    } else {
      const icoWrap = document.createElement("span");
      icoWrap.className = `wait-state-icon ${state === "success" ? "ok" : state}`;
      const ico = document.createElement("i");
      ico.className = state === "success"
        ? "fa-solid fa-check"
        : state === "failed"
          ? "fa-solid fa-xmark"
          : "fa-solid fa-clock";
      icoWrap.append(ico);
      iconWrap.append(icoWrap);
    }

    titleEl.textContent = title || "";
    textEl.textContent = text || "";
    timerEl.textContent = timer || "";
    timerEl.hidden = !timer;

    actionsEl.replaceChildren();
    if (actions.length) {
      for (const act of actions) {
        const btn = document.createElement(act.href ? "a" : "button");
        btn.className = `btn ${act.kind || "secondary"}`;
        if (act.href) {
          btn.href = act.href;
          btn.target = "_blank";
          btn.rel = "noopener";
        } else {
          btn.type = "button";
          btn.addEventListener("click", act.onClick);
        }
        btn.textContent = act.label;
        actionsEl.append(btn);
      }
      actionsEl.hidden = false;
    } else {
      actionsEl.hidden = true;
    }
  }

  $("#pay-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const chosen = $('#pay-operators input[name="operator"]:checked');
    const phone = $("#pay-phone").value.trim();
    if (!chosen) return showPayForm("Choisis ton opérateur de paiement.");
    if (!phone) return showPayForm("Entre le numéro Mobile Money du payeur.");

    const button = $("#pay-submit");
    button.disabled = true;
    button.textContent = "Initiation du paiement…";
    $("#pay-error").hidden = true;

    try {
      const result = await api(`/api/me/subscriptions/${paying.id}/pay/`, {
        method: "POST", body: { operator: chosen.value, phone },
      });
      sessionStorage.setItem(PENDING_KEY, JSON.stringify({
        id: paying.id, due: paying.next_due_date, paymentId: result.payment_id,
      }));
      if (result.mode === "redirect" && result.url) {
        window.open(result.url, "_blank", "noopener");
      }
      await waitForPush(result);
    } catch (err) {
      if (err.status === 401) { payDialog.close(); return; }
      showPayForm(err.message);
    }
  });

  async function waitForPush(result) {
    const token = ++waitToken;
    $("#pay-form").hidden = true;
    $("#pay-wait").hidden = false;
    const amount = result.amount_fcfa ? ` de ${money(result.amount_fcfa)}` : "";
    const isRedirect = result.mode === "redirect" && result.url;
    const baseText = isRedirect
      ? "Finalise le paiement dans l'onglet sécurisé qui vient de s'ouvrir. Cette fenêtre se mettra à jour automatiquement."
      : `Demande${amount} envoyée. ${result.instructions || "Valide la demande de paiement sur ton téléphone (code secret)."}`;

    const pendingActions = isRedirect
      ? [{ label: "Ouvrir la page de paiement", href: result.url, kind: "secondary" }]
      : [];

    renderWaitLoader("pay", "pending", {
      title: isRedirect ? "Paiement en cours…" : "Validation requise sur ton téléphone",
      text: baseText,
      actions: pendingActions,
    });

    for (let i = 0; i < CONFIG.pushPollMax; i++) {
      $("#pay-wait-timer").textContent = `Vérification automatique en cours… (${i + 1}/${CONFIG.pushPollMax})`;
      await sleep(CONFIG.pollMs);
      if (token !== waitToken) return;
      let state;
      try {
        state = await api(`/api/me/payments/${result.payment_id}/`);
      } catch (err) {
        if (err.status === 401) return;
        continue;
      }
      if (state.status === "success") {
        await confirmPayment(state);
        return;
      }
      if (state.status === "failed") {
        sessionStorage.removeItem(PENDING_KEY);
        renderWaitLoader("pay", "failed", {
          title: "Paiement annulé ou refusé",
          text: "La transaction a été annulée, expirée ou refusée (solde insuffisant ou code annulé).",
          actions: [
            { label: "Réessayer", kind: "primary", onClick: () => showPayForm() },
            { label: "Fermer", kind: "secondary", onClick: () => payDialog.close() },
          ],
        });
        return;
      }
    }
    renderWaitLoader("pay", "timeout", {
      title: "Confirmation en attente",
      text: `Si tu as validé le paiement, ton abonnement sera activé automatiquement d'ici 1 à 2 minutes (Réf: #${result.payment_id}).`,
      actions: [
        { label: "Vérifier à nouveau", kind: "primary", onClick: () => waitForPush(result) },
        { label: "Fermer", kind: "secondary", onClick: () => payDialog.close() },
      ],
    });
  }

  async function confirmPayment(state) {
    sessionStorage.removeItem(PENDING_KEY);
    await refreshData();
    showToast("🎉 Paiement confirmé avec succès !", "ok");
    renderWaitLoader("pay", "success", {
      title: "Paiement confirmé !",
      text: `Ton abonnement est prolongé. Prochaine échéance : ${formatDate(state.next_due_date)}.`,
      actions: [
        { label: "Terminer", kind: "primary", onClick: () => payDialog.close() },
      ],
    });
    showBanner(`Paiement validé avec succès. Prochaine échéance le ${formatDate(state.next_due_date)}.`, "success");
  }

  async function handleReturn() {
    const params = new URLSearchParams(window.location.search);
    if (params.get("paiement") !== "retour") return;
    history.replaceState(null, "", window.location.pathname);

    let pending = null;
    try { pending = JSON.parse(sessionStorage.getItem(PENDING_KEY)); } catch (_) {}
    if (!pending || !pending.paymentId) {
      showBanner("Si tu viens de régler ton abonnement, il sera actualisé sous quelques instants.");
      return;
    }
    showBanner("Vérification de ton paiement Orange Money auprès de l'opérateur…", "info");
    for (let i = 0; i < CONFIG.pollMax; i++) {
      let state;
      try { state = await api(`/api/me/payments/${pending.paymentId}/`); } catch (_) { return; }
      if (state.status === "success") { await confirmPayment(state); return; }
      if (state.status === "failed") {
        sessionStorage.removeItem(PENDING_KEY);
        showBanner("Le paiement n'a pas abouti. Tu peux réessayer à tout moment.", "error");
        return;
      }
      await sleep(CONFIG.pollMs);
    }
    showBanner(`En attente de confirmation opérateur. Réf transaction: #${pending.paymentId}.`, "info");
  }

  // ------------------------------------------------------------ Navigation par Onglets
  $("#tab-btn-subs").addEventListener("click", () => switchTab("subs"));
  $("#tab-btn-offers").addEventListener("click", () => switchTab("offers"));
  $("#tab-btn-payments").addEventListener("click", () => switchTab("payments"));
  $("#tab-btn-devices").addEventListener("click", () => switchTab("devices"));
  $("#tab-btn-account").addEventListener("click", () => switchTab("account"));

  // ------------------------------------------------------------ Espace Offres & Packs Mixtes
  function renderOffers() {
    const grid = $("#offers-grid");
    if (!grid) return;
    grid.replaceChildren();

    const filtered = offers.filter((o) => offerFilterType === "all" || o.type === offerFilterType);
    const tpl = $("#offer-card-tpl");

    for (const offer of filtered) {
      const node = tpl.content.firstElementChild.cloneNode(true);
      node.classList.add(`offer-${offer.type}`);

      $(".offer-type-pill", node).textContent = offer.category;
      $(".offer-promo-badge", node).textContent = offer.badge || "";
      $(".offer-promo-badge", node).hidden = !offer.badge;
      $(".offer-title", node).textContent = offer.title;
      $(".offer-subtitle", node).textContent = offer.subtitle;

      const servicesRow = $(".offer-services-row", node);
      for (const srv of offer.services || []) {
        const tag = document.createElement("span");
        tag.className = "offer-service-tag";
        tag.textContent = srv;
        servicesRow.append(tag);
      }

      const oldPriceEl = $(".offer-old-price", node);
      if (offer.original_price_fcfa) {
        oldPriceEl.textContent = money(offer.original_price_fcfa);
        oldPriceEl.hidden = false;
      } else {
        oldPriceEl.hidden = true;
      }
      $(".offer-price", node).textContent = money(offer.price_fcfa);

      const featList = $(".offer-features", node);
      for (const feat of offer.features || []) {
        const li = document.createElement("li");
        li.textContent = feat;
        featList.append(li);
      }

      $(".offer-active-pill", node).hidden = !offer.already_subscribed;
      const orderBtn = $(".offer-order-btn", node);
      orderBtn.textContent = offer.already_subscribed ? "Commander un autre profil" : "Commander cette offre";
      orderBtn.addEventListener("click", () => openOfferModal(offer));

      grid.append(node);
    }
  }

  function updateOfferModalSummary() {
    if (!selectedOffer) return;
    const discounts = selectedOffer.duration_discounts || { "1": 0, "3": 5, "6": 10 };
    const discPct = Number(discounts[String(selectedOfferMonths)] || 0);
    const total = Math.round(selectedOffer.price_fcfa * selectedOfferMonths * (1 - discPct / 100));

    $("#offer-sum-name").textContent = selectedOffer.title;
    $("#offer-sum-services").textContent = (selectedOffer.services || []).join(" + ");
    $("#offer-sum-total").textContent = discPct > 0
      ? `${money(total)} (-${discPct}%)`
      : money(total);
  }

  function setOfferDeviceMode(mode) {
    offerDeviceMode = mode;
    $$("#offer-device-mode-chips .chip-filter").forEach((c) => c.classList.toggle("active", c.dataset.mode === mode));
    $("#offer-existing-device-box").hidden = mode !== "existing";
    $("#offer-new-device-box").hidden = mode !== "new";
  }

  function renderOfferOperators() {
    const box = $("#offer-operators");
    box.replaceChildren();
    operators.forEach((op, index) => {
      box.append(buildOperatorOption(op, "offer-operator", index === 0));
    });
  }

  function showOfferStep(step) {
    $("#offer-checkout-form").hidden = step !== "form";
    $("#offer-wait").hidden = step !== "wait";
    $("#offer-success-creds").hidden = step !== "creds";
  }

  function renderOfferSuccessCreds(credsList) {
    const box = $("#offer-creds-list");
    box.replaceChildren();
    for (const c of credsList || []) {
      const block = document.createElement("div");
      block.className = "offer-cred-block";

      const head = document.createElement("div");
      head.className = "offer-cred-head";
      const srvStrong = document.createElement("strong");
      srvStrong.textContent = c.service;
      const profSpan = document.createElement("span");
      profSpan.className = "offer-cred-profile";
      profSpan.textContent = `Profil : ${c.profile}`;
      head.append(srvStrong, profSpan);
      block.append(head);

      const rows = [
        { label: "E-mail", val: c.email },
        { label: "Mot de passe", val: c.password },
      ];
      if (c.pin) rows.push({ label: "Code PIN profil", val: c.pin });

      for (const r of rows) {
        const row = document.createElement("div");
        row.className = "offer-cred-row";
        const lbl = document.createElement("span");
        lbl.className = "offer-cred-label";
        lbl.textContent = r.label;
        const code = document.createElement("code");
        code.className = "offer-cred-code";
        code.textContent = r.val;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "chip";
        btn.textContent = "Copier";
        btn.addEventListener("click", async () => {
          if (await copyText(r.val)) {
            btn.classList.add("copied");
            setTimeout(() => btn.classList.remove("copied"), 1200);
            showToast(`${r.label} copié !`, "ok");
          }
        });
        row.append(lbl, code, btn);
        block.append(row);
      }

      box.append(block);
    }
  }

  function openOfferModal(offer) {
    selectedOffer = offer;
    selectedOfferMonths = 1;
    offerWaitToken++;
    $("#offer-modal-subtitle").textContent = offer.subtitle;
    $("#offer-error").hidden = true;
    $("#offer-submit").disabled = false;
    $("#offer-submit").textContent = "Procéder au paiement";
    $$("#offer-duration-chips .chip-filter").forEach((c) => c.classList.toggle("active", c.dataset.months === "1"));

    const select = $("#offer-device-select");
    select.replaceChildren();
    for (const d of devices) {
      const opt = document.createElement("option");
      opt.value = String(d.id);
      opt.textContent = `${d.device_label} (${d.device_type || "Appareil"})`;
      select.append(opt);
    }
    setOfferDeviceMode(devices.length ? "existing" : "new");
    $("#offer-new-dev-label").value = "";
    $("#offer-new-dev-model").value = "";

    renderOfferOperators();
    $("#offer-phone").value = (accountData && accountData.client && accountData.client.whatsapp) || "";
    updateOfferModalSummary();
    showOfferStep("form");
    $("#offer-modal").showModal();
  }

  $("#offer-type-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-filter");
    if (!btn) return;
    $$("#offer-type-chips .chip-filter").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    offerFilterType = btn.dataset.offerType;
    renderOffers();
  });

  $("#offer-duration-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-filter");
    if (!btn) return;
    $$("#offer-duration-chips .chip-filter").forEach((c) => c.classList.remove("active"));
    btn.classList.add("active");
    selectedOfferMonths = Number(btn.dataset.months) || 1;
    updateOfferModalSummary();
  });

  $("#offer-device-mode-chips").addEventListener("click", (e) => {
    const btn = e.target.closest(".chip-filter");
    if (!btn) return;
    setOfferDeviceMode(btn.dataset.mode);
  });

  $("#offer-checkout-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!selectedOffer) return;
    const errEl = $("#offer-error");
    errEl.hidden = true;

    const opEl = $("input[name='offer-operator']:checked", $("#offer-checkout-form"));
    if (!opEl) {
      errEl.textContent = "Choisis un opérateur Mobile Money.";
      errEl.hidden = false;
      return;
    }

    const payload = {
      offer_id: selectedOffer.id,
      months: selectedOfferMonths,
      operator: opEl.value,
      phone: $("#offer-phone").value.trim(),
    };

    if (offerDeviceMode === "existing") {
      const devId = $("#offer-device-select").value;
      if (!devId) {
        errEl.textContent = "Sélectionne un appareil ou crée-en un nouveau.";
        errEl.hidden = false;
        return;
      }
      payload.device_id = Number(devId);
    } else {
      const label = $("#offer-new-dev-label").value.trim();
      if (!label) {
        errEl.textContent = "Indique le nom du nouvel appareil.";
        errEl.hidden = false;
        return;
      }
      payload.new_device = {
        device_label: label,
        device_type: $("#offer-new-dev-type").value,
        model: $("#offer-new-dev-model").value.trim(),
      };
    }

    const submitBtn = $("#offer-submit");
    submitBtn.disabled = true;
    submitBtn.textContent = "Lancement du paiement…";

    async function pollOfferPayment(res) {
      showOfferStep("wait");
      const isRedirect = res.mode === "redirect" && res.url;
      if (isRedirect) {
        window.open(res.url, "_blank", "noopener");
      }
      renderWaitLoader("offer", "pending", {
        title: isRedirect ? "Paiement en cours…" : "Validation du paiement en cours…",
        text: isRedirect
          ? "Finalise le paiement dans l'onglet sécurisé qui vient de s'ouvrir. Cette fenêtre se mettra à jour automatiquement."
          : (res.instructions || "Valide la demande de paiement sur ton téléphone."),
        actions: isRedirect ? [{ label: "Ouvrir la page de paiement", href: res.url, kind: "secondary" }] : [],
      });

      const token = ++offerWaitToken;
      for (let i = 0; i < CONFIG.pushPollMax; i++) {
        if (token !== offerWaitToken) return;
        $("#offer-wait-timer").textContent = `Vérification automatique… (${Math.max(1, Math.round((CONFIG.pushPollMax - i) * CONFIG.pollMs / 1000))} s)`;
        await sleep(CONFIG.pollMs);
        if (token !== offerWaitToken) return;
        let state;
        try { state = await api(`/api/me/payments/${res.payment_id}/`); } catch (_) { continue; }
        if (state.status === "success") {
          await refreshData();
          showToast("Abonnement activé !", "ok");
          renderWaitLoader("offer", "success", {
            title: "Paiement confirmé !",
            text: "Ton abonnement est activé. Clique ci-dessous pour afficher tes identifiants.",
            actions: [
              {
                label: "Voir mes identifiants",
                kind: "primary",
                onClick: () => {
                  renderOfferSuccessCreds(state.credentials || []);
                  showOfferStep("creds");
                },
              },
            ],
          });
          return;
        }
        if (state.status === "failed") {
          renderWaitLoader("offer", "failed", {
            title: "Paiement annulé ou refusé",
            text: "La transaction a été annulée, expirée ou refusée. Aucun montant n'a été validé.",
            actions: [
              {
                label: "Réessayer",
                kind: "primary",
                onClick: () => {
                  showOfferStep("form");
                  submitBtn.disabled = false;
                  submitBtn.textContent = "Procéder au paiement";
                },
              },
              { label: "Fermer", kind: "secondary", onClick: () => $("#offer-modal").close() },
            ],
          });
          return;
        }
      }
      renderWaitLoader("offer", "timeout", {
        title: "Confirmation en attente",
        text: "La confirmation prend plus de temps que prévu. Tu peux revérifier ou consulter l'onglet Paiements.",
        actions: [
          { label: "Vérifier à nouveau", kind: "primary", onClick: () => pollOfferPayment(res) },
          {
            label: "Fermer",
            kind: "secondary",
            onClick: () => {
              $("#offer-modal").close();
              submitBtn.disabled = false;
              submitBtn.textContent = "Procéder au paiement";
            },
          },
        ],
      });
    }

    try {
      const res = await api("/api/me/offers/checkout/", { method: "POST", body: payload });
      sessionStorage.setItem(PENDING_KEY, JSON.stringify({ paymentId: res.payment_id }));
      await pollOfferPayment(res);
    } catch (err) {
      errEl.textContent = err.message;
      errEl.hidden = false;
      submitBtn.disabled = false;
      submitBtn.textContent = "Procéder au paiement";
    }
  });

  $("#offer-done-btn").addEventListener("click", () => {
    $("#offer-modal").close();
    switchTab("subs");
  });

  const offerDialog = $("#offer-modal");
  offerDialog.addEventListener("close", () => { offerWaitToken++; });
  offerDialog.addEventListener("click", (e) => { if (e.target === offerDialog) offerDialog.close(); });
  $("#offer-modal-close").addEventListener("click", () => offerDialog.close());

  // Bottom nav mobile
  $("#bottom-nav").addEventListener("click", (e) => {
    const btn = e.target.closest(".bnav-btn");
    if (!btn || !btn.dataset.tab) return;
    switchTab(btn.dataset.tab);
  });

  // Liens rapides depuis les cartes de stats
  $("#stat-subs-card").addEventListener("click", () => switchTab("subs"));
  $("#stat-spent-card").addEventListener("click", () => switchTab("payments"));
  $("#stat-device-card").addEventListener("click", () => switchTab("devices"));

  // ------------------------------------------------------------ Initialisation
  if (CONFIG.supportWhatsapp) {
    const cleanWa = CONFIG.supportWhatsapp.replace(/\D/g, "");
    $("#support-link").href = `https://wa.me/${cleanWa}`;
  }

  if (sessionStorage.getItem(TOKEN_KEY)) {
    enterHome().catch((err) => {
      if (err.status !== 401) {
        showView("login");
        showBanner(err.message, "error");
      }
    });
  } else {
    showView("login");
  }
})();
