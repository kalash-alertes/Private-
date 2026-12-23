// Onglet « Traités » : nombre d'incidents cochés, « tout cocher », bouton du rapport actif seulement s'il y a un choix.
// Sans JavaScript, les cases et le bouton fonctionnent ; une sélection vide est refusée par le serveur.
(() => {
  const selectionBar = document.querySelector("[data-report-selection]");
  if (!selectionBar) return;
  const selectAllCheckbox = document.querySelector("[data-report-select-all]");
  const incidentCheckboxes = [...document.querySelectorAll("[data-report-incident]")];
  const countText = selectionBar.querySelector("[data-report-count]");
  const reportButton = selectionBar.querySelector("button");

  function refreshSelection() {
    const selectedCount = incidentCheckboxes.filter((checkbox) => checkbox.checked).length;
    countText.textContent = selectedCount === 0
      ? "Cochez les incidents à mettre dans le rapport."
      : `${selectedCount} incident${selectedCount > 1 ? "s" : ""} sélectionné${selectedCount > 1 ? "s" : ""}`;
    reportButton.disabled = selectedCount === 0;
    selectionBar.classList.toggle("has-selection", selectedCount > 0);
    selectAllCheckbox.checked = selectedCount === incidentCheckboxes.length;
    selectAllCheckbox.indeterminate = selectedCount > 0 && selectedCount < incidentCheckboxes.length;
    incidentCheckboxes.forEach((checkbox) => checkbox.closest("tr").classList.toggle("is-selected", checkbox.checked));
  }

  selectAllCheckbox.hidden = false;
  selectAllCheckbox.addEventListener("change", () => {
    incidentCheckboxes.forEach((checkbox) => { checkbox.checked = selectAllCheckbox.checked; });
    refreshSelection();
  });
  incidentCheckboxes.forEach((checkbox) => checkbox.addEventListener("change", refreshSelection));
  // Retour arrière depuis le rapport : le navigateur recoche les cases, l'affichage doit suivre.
  window.addEventListener("pageshow", refreshSelection);
  refreshSelection();
})();
