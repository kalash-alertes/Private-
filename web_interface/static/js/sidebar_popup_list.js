/*
  Mini-fenêtre ouverte par un bouton du menu latéral (ex. Assistant IA › Historique).

  Le bouton porte `data-sidebar-popup-list` (adresse JSON : [{url, titre, detail}]) et `data-sidebar-popup-title`.
  Un clic ouvre la fenêtre à droite du bouton et charge la liste à chaque ouverture (toujours à jour).
  Les titres sont affichés avec textContent, jamais comme HTML. Sans JavaScript, le bouton reste un lien vers sa page.
  Fermeture : second clic, clic en dehors, touche Échap.
*/
(function () {
  "use strict";

  const POPUP_GAP_PIXELS = 10;
  const VIEWPORT_MARGIN_PIXELS = 12;
  let openPopup = null;
  let openButton = null;

  function closePopup() {
    if (!openPopup) return;
    openPopup.remove();
    openButton.setAttribute("aria-expanded", "false");
    openButton.classList.remove("is-open");
    openPopup = null;
    openButton = null;
  }

  // Facteur de taille de l'interface (`zoom` sur <html>, foundation.css). Les mesures (getBoundingClientRect,
  // innerWidth) sont en pixels de l'écran ; left/top s'écrivent en pixels CSS, multipliés par ce facteur.
  function readInterfaceZoom() {
    return parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
  }

  function placePopupNextToButton(popup, button) {
    const buttonBox = button.getBoundingClientRect();
    const popupBox = popup.getBoundingClientRect();
    let left = buttonBox.right + POPUP_GAP_PIXELS;
    // Menu mobile (plein écran) : la fenêtre passe sous le bouton.
    if (left + popupBox.width > window.innerWidth - VIEWPORT_MARGIN_PIXELS) {
      left = Math.max(VIEWPORT_MARGIN_PIXELS, buttonBox.left);
    }
    const maximumTop = window.innerHeight - popupBox.height - VIEWPORT_MARGIN_PIXELS;
    const top = Math.max(VIEWPORT_MARGIN_PIXELS, Math.min(buttonBox.top - 8, maximumTop));
    const interfaceZoom = readInterfaceZoom();
    popup.style.left = left / interfaceZoom + "px";
    popup.style.top = top / interfaceZoom + "px";
  }

  function buildPopup(button) {
    const popup = document.createElement("div");
    popup.className = "sidebar-popup";
    popup.setAttribute("role", "dialog");
    popup.setAttribute("aria-label", button.dataset.sidebarPopupTitle || "Liste");

    const header = document.createElement("div");
    header.className = "sidebar-popup-header";
    const title = document.createElement("strong");
    title.textContent = button.dataset.sidebarPopupTitle || "";
    const fullPageLink = document.createElement("a");
    fullPageLink.href = button.getAttribute("href");
    fullPageLink.textContent = "Tout voir";
    header.append(title, fullPageLink);

    const list = document.createElement("div");
    list.className = "sidebar-popup-list";
    const loading = document.createElement("p");
    loading.className = "sidebar-popup-message";
    loading.textContent = "Chargement…";
    list.appendChild(loading);

    popup.append(header, list);
    return { popup: popup, list: list };
  }

  function fillList(list, items) {
    list.replaceChildren();
    if (items.length === 0) {
      const empty = document.createElement("p");
      empty.className = "sidebar-popup-message";
      empty.textContent = "Aucune conversation pour l'instant.";
      list.appendChild(empty);
      return;
    }
    const currentAddress = window.location.pathname + window.location.search;
    items.forEach(function (item) {
      const link = document.createElement("a");
      link.className = "sidebar-popup-item";
      link.href = item.url;
      if (item.url === currentAddress) link.classList.add("is-current");
      const itemTitle = document.createElement("span");
      itemTitle.textContent = item.titre;
      const itemDetail = document.createElement("small");
      itemDetail.textContent = item.detail || "";
      link.append(itemTitle, itemDetail);
      list.appendChild(link);
    });
  }

  async function openPopupFor(button) {
    const built = buildPopup(button);
    document.body.appendChild(built.popup);
    openPopup = built.popup;
    openButton = button;
    button.setAttribute("aria-expanded", "true");
    button.classList.add("is-open");
    placePopupNextToButton(built.popup, button);
    try {
      const response = await fetch(button.dataset.sidebarPopupList, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const items = await response.json();
      if (openPopup !== built.popup) return;
      fillList(built.list, items);
    } catch (error) {
      if (openPopup !== built.popup) return;
      built.list.replaceChildren();
      const failure = document.createElement("p");
      failure.className = "sidebar-popup-message";
      failure.textContent = "Liste indisponible : ouvrez « Tout voir ».";
      built.list.appendChild(failure);
    }
    placePopupNextToButton(built.popup, button);
  }

  document.addEventListener("click", function (event) {
    const button = event.target.closest("[data-sidebar-popup-list]");
    if (button) {
      event.preventDefault();
      const isSameButton = button === openButton;
      closePopup();
      if (!isSameButton) openPopupFor(button);
      return;
    }
    if (openPopup && !openPopup.contains(event.target)) closePopup();
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && openPopup) {
      const button = openButton;
      closePopup();
      button.focus();
    }
  });
  window.addEventListener("resize", closePopup);
})();
