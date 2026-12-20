// Page « Alertes » : améliorations sans rechargement. Sans JavaScript, tous les liens et formulaires gardent leur
// comportement d'origine (page complète), ce script ne fait qu'intercepter.
//
// 1. Rubriques par type : ouverture / fermeture animées (hauteur), au lieu du saut instantané de <details>.
// 2. Pagination d'une rubrique (précédent, suivant, champ « Aller ») : seul le contenu de cette rubrique est
//    remplacé par le fragment /alertes/groupe ; l'adresse de la page est mise à jour pour qu'un rechargement
//    retombe au même endroit.
// 3. « Voir le log original » : ouvre le panneau latéral droit rempli par /alertes/{id}/apercu.
//
// Le HTML inséré vient toujours du serveur (Jinja2, valeurs des logs échappées) : rien n'est construit ici à
// partir du contenu d'un log.
(function () {
  "use strict";

  const GROUP_FRAGMENT_PATH = "/alertes/groupe";
  const ANIMATION_DURATION_MILLISECONDS = 320;
  const ANIMATION_EASING = "cubic-bezier(.2, .8, .2, 1)";
  const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ---------- 1. Ouverture / fermeture animées des rubriques ----------

  function animateGroupBody(groupElement, isOpening) {
    const body = groupElement.querySelector(".alert-type-group-body");
    if (!body || prefersReducedMotion || typeof body.animate !== "function") {
      groupElement.open = isOpening;
      return;
    }
    if (groupElement.runningAnimation) {
      groupElement.runningAnimation.cancel();
    }
    if (isOpening) {
      groupElement.open = true;
    }
    const fullHeight = body.scrollHeight;
    const frames = isOpening
      ? [{ height: "0px", opacity: 0, transform: "translateY(-8px)" },
         { height: fullHeight + "px", opacity: 1, transform: "translateY(0)" }]
      : [{ height: fullHeight + "px", opacity: 1, transform: "translateY(0)" },
         { height: "0px", opacity: 0, transform: "translateY(-8px)" }];
    body.style.overflow = "hidden";
    const animation = body.animate(frames, { duration: ANIMATION_DURATION_MILLISECONDS, easing: ANIMATION_EASING });
    groupElement.runningAnimation = animation;
    groupElement.classList.toggle("is-opening", isOpening);
    animation.onfinish = function () {
      body.style.overflow = "";
      groupElement.runningAnimation = null;
      groupElement.classList.remove("is-opening");
      if (!isOpening) {
        groupElement.open = false;
      }
    };
    animation.oncancel = function () {
      body.style.overflow = "";
    };
  }

  document.addEventListener("click", function (event) {
    const summary = event.target.closest(".alert-type-group > summary");
    if (!summary) {
      return;
    }
    event.preventDefault();
    const groupElement = summary.parentElement;
    const isClosingAnimationRunning = groupElement.runningAnimation && !groupElement.classList.contains("is-opening");
    animateGroupBody(groupElement, !groupElement.open || isClosingAnimationRunning);
  });

  // ---------- 2. Pagination d'une rubrique sans recharger la page ----------

  function buildGroupFragmentUrl(pageUrl) {
    const fragmentUrl = new URL(GROUP_FRAGMENT_PATH, window.location.origin);
    fragmentUrl.search = pageUrl.search;
    return fragmentUrl;
  }

  async function replaceGroupPage(groupElement, pageUrl) {
    const body = groupElement.querySelector(".alert-type-group-body");
    body.classList.add("is-loading");
    body.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(buildGroupFragmentUrl(pageUrl), { headers: { Accept: "text/html" } });
      if (!response.ok) {
        throw new Error("HTTP " + response.status);
      }
      body.innerHTML = await response.text();
      window.history.replaceState(null, "", pageUrl.pathname + pageUrl.search);
      const scrollArea = body.querySelector(".alert-group-scroll");
      if (scrollArea) {
        scrollArea.scrollTop = 0;
      }
      // Le haut de la rubrique reste visible : on ne remonte que si son titre est sorti de l'écran.
      const summaryTop = groupElement.querySelector("summary").getBoundingClientRect().top;
      if (summaryTop < 0) {
        groupElement.scrollIntoView({ block: "start", behavior: prefersReducedMotion ? "auto" : "smooth" });
      }
    } catch (error) {
      // Repli : la navigation classique affiche la même page (et une éventuelle erreur) en entier.
      window.location.assign(pageUrl.href);
    } finally {
      body.classList.remove("is-loading");
      body.removeAttribute("aria-busy");
    }
  }

  document.addEventListener("click", function (event) {
    const paginationLink = event.target.closest(".alert-type-group .pagination a");
    if (!paginationLink || event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    replaceGroupPage(paginationLink.closest(".alert-type-group"), new URL(paginationLink.href));
  });

  document.addEventListener("submit", function (event) {
    const pageForm = event.target.closest(".alert-type-group .page-number-form");
    if (!pageForm) {
      return;
    }
    event.preventDefault();
    const pageUrl = new URL(pageForm.getAttribute("action"), window.location.origin);
    pageUrl.search = new URLSearchParams(new FormData(pageForm)).toString();
    replaceGroupPage(pageForm.closest(".alert-type-group"), pageUrl);
  });

  // ---------- 3. Panneau latéral du log original ----------

  const drawer = document.getElementById("alert-log-drawer");
  const drawerContent = document.getElementById("alert-log-drawer-content");
  const drawerTitle = document.getElementById("alert-log-drawer-title");
  const drawerBackdrop = document.querySelector(".side-drawer-backdrop");
  let elementFocusedBeforeDrawer = null;

  function openDrawer() {
    elementFocusedBeforeDrawer = document.activeElement;
    drawer.hidden = false;
    drawerBackdrop.hidden = false;
    document.body.classList.add("has-side-drawer-open");
    // Une image plus tard, pour que la transition CSS parte de l'état fermé.
    window.requestAnimationFrame(function () {
      drawer.classList.add("is-open");
      drawerBackdrop.classList.add("is-open");
    });
    drawer.querySelector("[data-side-drawer-close]").focus();
  }

  function closeDrawer() {
    if (drawer.hidden) {
      return;
    }
    drawer.classList.remove("is-open");
    drawerBackdrop.classList.remove("is-open");
    document.body.classList.remove("has-side-drawer-open");
    window.setTimeout(function () {
      drawer.hidden = true;
      drawerBackdrop.hidden = true;
    }, prefersReducedMotion ? 0 : ANIMATION_DURATION_MILLISECONDS);
    if (elementFocusedBeforeDrawer) {
      elementFocusedBeforeDrawer.focus();
    }
  }

  async function showSourceLogInDrawer(previewLink) {
    drawerTitle.textContent = "Log de l'alerte";
    drawerContent.innerHTML = '<p class="side-drawer-loading">Chargement du log…</p>';
    drawerContent.scrollTop = 0;
    openDrawer();
    try {
      const response = await fetch(previewLink.dataset.logPreviewUrl, { headers: { Accept: "text/html" } });
      if (!response.ok) {
        throw new Error("HTTP " + response.status);
      }
      drawerContent.innerHTML = await response.text();
      const summary = drawerContent.querySelector("[data-drawer-title]");
      if (summary) {
        drawerTitle.textContent = summary.dataset.drawerTitle;
      }
    } catch (error) {
      drawerContent.innerHTML = "";
      const message = document.createElement("p");
      message.className = "empty-state";
      message.textContent = "Impossible de charger ce log. ";
      const fullPageLink = document.createElement("a");
      fullPageLink.className = "text-button";
      fullPageLink.href = previewLink.getAttribute("href");
      fullPageLink.textContent = "Ouvrir la page du log";
      message.appendChild(fullPageLink);
      drawerContent.appendChild(message);
    }
  }

  if (drawer && drawerContent && drawerBackdrop) {
    document.addEventListener("click", function (event) {
      const previewLink = event.target.closest("[data-log-preview-url]");
      if (previewLink && !event.ctrlKey && !event.metaKey && !event.shiftKey && event.button === 0) {
        event.preventDefault();
        showSourceLogInDrawer(previewLink);
        return;
      }
      if (event.target.closest("[data-side-drawer-close]")) {
        closeDrawer();
      }
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        closeDrawer();
      }
    });
  }
})();
