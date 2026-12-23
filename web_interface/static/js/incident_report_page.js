// Rapport d'incidents : le bouton ouvre la fenêtre d'impression, où « Enregistrer au format PDF » est proposé.
// Sans JavaScript, le bouton reste masqué et Ctrl+P donne le même résultat.
(() => {
  const printButton = document.querySelector("[data-print-report]");
  if (!printButton) return;
  printButton.hidden = false;
  printButton.addEventListener("click", () => window.print());
})();
