/*
 * Glissière de confirmation (« glisser pour supprimer ») : une action dangereuse ne part que si la poignée est tirée
 * jusqu'au bout de la piste. Un clic seul, un tapotement ou un glissement inachevé ne font rien : la poignée revient.
 *
 * Fin du glissement : le champ caché reçoit la valeur attendue par le serveur, puis le formulaire est envoyé.
 * Le serveur refuse toute demande sans cette valeur : la glissière n'est pas une simple décoration.
 * Clavier : flèche droite (ou Fin) fait avancer la poignée par crans ; flèche gauche (ou Début) la fait reculer.
 */
(function () {
  "use strict";

  const CONFIRMATION_VALUE = "supprimer";
  const COMPLETION_RATIO = 0.96;
  const KEYBOARD_STEP_RATIO = 0.1;

  function setUpSlideToConfirm(form) {
    const track = form.querySelector(".slide-to-confirm");
    const handle = form.querySelector(".slide-to-confirm-handle");
    const fill = form.querySelector(".slide-to-confirm-fill");
    const confirmationInput = form.querySelector("input[name='confirmation_glissement']");
    if (!track || !handle || !confirmationInput) return;

    let dragStartPointerX = 0;
    let dragStartOffset = 0;
    let currentOffset = 0;
    let isDragging = false;
    let isConfirmed = false;

    function maximumOffset() {
      return Math.max(track.clientWidth - handle.offsetWidth - 8, 1);
    }

    function showOffset(offset, isAnimated) {
      currentOffset = Math.min(Math.max(offset, 0), maximumOffset());
      track.classList.toggle("is-returning", Boolean(isAnimated));
      handle.style.transform = "translateX(" + currentOffset + "px)";
      if (fill) fill.style.width = (currentOffset + handle.offsetWidth / 2 + 4) + "px";
      const progressPercent = Math.round((currentOffset / maximumOffset()) * 100);
      track.setAttribute("aria-valuenow", String(progressPercent));
      track.style.setProperty("--slide-progress", String(progressPercent / 100));
    }

    function confirmAndSubmit() {
      if (isConfirmed) return;
      isConfirmed = true;
      showOffset(maximumOffset(), false);
      track.classList.add("is-confirmed");
      confirmationInput.value = CONFIRMATION_VALUE;
      form.submit();
    }

    function finishMovement() {
      if (currentOffset >= maximumOffset() * COMPLETION_RATIO) {
        confirmAndSubmit();
      } else {
        showOffset(0, true);
      }
    }

    handle.addEventListener("pointerdown", function (event) {
      if (isConfirmed) return;
      isDragging = true;
      dragStartPointerX = event.clientX;
      dragStartOffset = currentOffset;
      handle.setPointerCapture(event.pointerId);
      track.classList.add("is-dragging");
      event.preventDefault();
    });

    handle.addEventListener("pointermove", function (event) {
      if (!isDragging) return;
      // Le zoom CSS de l'interface (--interface-zoom) agrandit l'affichage : on ramène le déplacement à l'échelle réelle.
      const zoom = parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
      showOffset(dragStartOffset + (event.clientX - dragStartPointerX) / zoom, false);
    });

    function endDrag() {
      if (!isDragging) return;
      isDragging = false;
      track.classList.remove("is-dragging");
      finishMovement();
    }

    handle.addEventListener("pointerup", endDrag);
    handle.addEventListener("pointercancel", endDrag);

    track.addEventListener("keydown", function (event) {
      if (isConfirmed) return;
      if (event.key === "ArrowRight" || event.key === "End") {
        const nextOffset = event.key === "End" ? maximumOffset() : currentOffset + maximumOffset() * KEYBOARD_STEP_RATIO;
        showOffset(nextOffset, true);
        if (currentOffset >= maximumOffset() * COMPLETION_RATIO) confirmAndSubmit();
        event.preventDefault();
      } else if (event.key === "ArrowLeft" || event.key === "Home") {
        showOffset(event.key === "Home" ? 0 : currentOffset - maximumOffset() * KEYBOARD_STEP_RATIO, true);
        event.preventDefault();
      }
    });

    // Sécurité : un envoi du formulaire par un autre moyen (touche Entrée...) est bloqué tant que rien n'a été glissé.
    form.addEventListener("submit", function (event) {
      if (confirmationInput.value !== CONFIRMATION_VALUE) event.preventDefault();
    });

    window.addEventListener("resize", function () {
      if (!isConfirmed) showOffset(0, false);
    });
    showOffset(0, false);
  }

  document.querySelectorAll("form[data-slide-to-confirm]").forEach(setUpSlideToConfirm);
})();
