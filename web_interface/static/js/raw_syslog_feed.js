// Page « Logs bruts » : ajoute en tête de liste les messages arrivés depuis le dernier passage, toutes les
// REFRESH_INTERVAL_MILLISECONDS, et met à jour le bilan par niveau. Le HTML vient du serveur (fragment Jinja2,
// texte des logs échappé) : ce script ne fabrique aucun contenu à partir des logs.
// Pendant la lecture (ligne dépliée ou liste défilée), rien ne bouge : les nouveaux logs attendent derrière un bouton.
(function () {
  "use strict";

  const REFRESH_INTERVAL_MILLISECONDS = 3000;
  // Au-delà, les lignes les plus anciennes sont retirées de la page (le navigateur resterait fluide).
  const MAXIMUM_ENTRIES_DISPLAYED = 500;
  const NEW_ENTRY_HIGHLIGHT_MILLISECONDS = 2500;

  const entriesContainer = document.getElementById("raw-feed-entries");
  const statisticsContainer = document.getElementById("raw-feed-statistics");
  const pauseButton = document.getElementById("raw-feed-pause-button");
  const liveState = document.getElementById("raw-feed-live-state");
  const emptyMessage = document.getElementById("raw-feed-empty");
  if (!entriesContainer) {
    return;
  }

  let lastNumber = Number(entriesContainer.dataset.lastNumber || 0);
  let isPaused = false;
  let isRequestInProgress = false;

  let pendingEntries = [];

  // Bouton affiché quand des logs attendent : un clic les insère et remonte en tête.
  const pendingButton = document.createElement("button");
  pendingButton.type = "button";
  pendingButton.className = "button button-primary button-small raw-feed-pending-button";
  pendingButton.hidden = true;
  // Placé à côté de « Pause » (en-tête du panneau) : son apparition ne décale pas la liste en cours de lecture.
  pauseButton.parentNode.insertBefore(pendingButton, pauseButton);
  pendingButton.addEventListener("click", () => {
    insertPendingEntries();
    entriesContainer.scrollTop = 0;
  });

  // Lecture en cours = une ligne dépliée ou la liste défilée. Insérer des lignes à ce moment-là déplaçait ce
  // qu'on lisait (le recalage par mesure de position ne tenait pas avec le zoom de l'interface) : on n'insère
  // donc RIEN pendant la lecture, les nouveaux logs attendent derrière le bouton « N nouveaux logs ».
  function isUserReading() {
    return entriesContainer.scrollTop > 2 || entriesContainer.querySelector("details[open]") !== null;
  }

  function showPendingButton() {
    const count = pendingEntries.length;
    pendingButton.hidden = count === 0;
    pendingButton.textContent = count + (count > 1 ? " nouveaux logs" : " nouveau log") + " · afficher";
  }

  function insertPendingEntries() {
    for (const newEntry of pendingEntries.slice().reverse()) {
      newEntry.classList.add("raw-log-new");
      entriesContainer.prepend(newEntry);
      window.setTimeout(() => newEntry.classList.remove("raw-log-new"), NEW_ENTRY_HIGHLIGHT_MILLISECONDS);
    }
    pendingEntries = [];
    showPendingButton();
    const closedEntries = Array.from(entriesContainer.querySelectorAll("details:not([open])"));
    let excessCount = entriesContainer.children.length - MAXIMUM_ENTRIES_DISPLAYED;
    while (excessCount > 0 && closedEntries.length > 0) {
      closedEntries.pop().remove();
      excessCount -= 1;
    }
    emptyMessage.hidden = entriesContainer.children.length > 0;
  }

  // Fin de lecture (liste remontée en haut, plus rien de déplié) : les logs en attente s'affichent seuls.
  entriesContainer.addEventListener("scroll", () => {
    if (pendingEntries.length > 0 && !isUserReading()) insertPendingEntries();
  });
  entriesContainer.addEventListener("toggle", () => {
    if (pendingEntries.length > 0 && !isUserReading()) insertPendingEntries();
  }, true);

  function buildUpdateUrl() {
    const updateUrl = new URL(entriesContainer.dataset.updateUrl, window.location.origin);
    updateUrl.searchParams.set("apres", String(lastNumber));
    return updateUrl;
  }

  function showLiveState(label, cssModifier) {
    liveState.lastChild.textContent = label;
    liveState.className = "raw-feed-live-state " + (cssModifier || "");
  }

  async function fetchNewMessages() {
    if (isPaused || isRequestInProgress || document.hidden) {
      return;
    }
    isRequestInProgress = true;
    try {
      const response = await fetch(buildUpdateUrl(), { headers: { Accept: "text/html" } });
      if (!response.ok) {
        throw new Error("HTTP " + response.status);
      }
      const fragment = new DOMParser().parseFromString(await response.text(), "text/html");
      if (isPaused || document.hidden) {
        return;
      }
      const updateRoot = fragment.querySelector("[data-last-number]");
      lastNumber = Number(updateRoot.dataset.lastNumber || lastNumber);
      const newEntries = Array.from(fragment.querySelector('template[data-role="entries"]').content.children);
      // Le serveur renvoie le plus récent d'abord ; la file d'attente garde le même ordre (plus récent en tête).
      pendingEntries = newEntries.concat(pendingEntries).slice(0, MAXIMUM_ENTRIES_DISPLAYED);
      if (isUserReading()) {
        showPendingButton();
      } else {
        insertPendingEntries();
      }
      statisticsContainer.replaceChildren(
        ...fragment.querySelector('template[data-role="statistics"]').content.childNodes
      );
      showLiveState("En direct", "");
    } catch (fetchError) {
      showLiveState("Connexion perdue, nouvel essai...", "raw-feed-live-error");
    } finally {
      isRequestInProgress = false;
    }
  }

  pauseButton.addEventListener("click", () => {
    isPaused = !isPaused;
    pauseButton.textContent = isPaused ? "Reprendre" : "Pause";
    showLiveState(isPaused ? "En pause" : "En direct", isPaused ? "raw-feed-live-paused" : "");
    if (!isPaused) {
      fetchNewMessages();
    }
  });

  window.setInterval(fetchNewMessages, REFRESH_INTERVAL_MILLISECONDS);
})();
