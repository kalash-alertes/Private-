/*
  Bouton « œil » à droite de chaque champ mot de passe (connexion, Paramètres > Utilisateurs) : affiche ou masque
  le texte saisi pour vérifier une frappe. Amélioration progressive : sans JavaScript, le champ reste un champ
  mot de passe ordinaire. Aucune donnée n'est lue ni envoyée par ce script.
*/
(function () {
  "use strict";

  var SVG_NAMESPACE = "http://www.w3.org/2000/svg";
  // Tracés des icônes lucide « eye » et « eye-off » (même jeu d'icônes que le reste de l'interface).
  var EYE_SHAPES = [
    ["path", { d: "M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0" }],
    ["circle", { cx: "12", cy: "12", r: "3" }],
  ];
  var EYE_OFF_SHAPES = [
    ["path", { d: "M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49" }],
    ["path", { d: "M14.084 14.158a3 3 0 0 1-4.242-4.242" }],
    ["path", { d: "M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143" }],
    ["path", { d: "m2 2 20 20" }],
  ];

  function buildIcon(shapes) {
    var icon = document.createElementNS(SVG_NAMESPACE, "svg");
    var attributes = { width: "18", height: "18", viewBox: "0 0 24 24", fill: "none", stroke: "currentColor",
      "stroke-width": "2", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" };
    Object.keys(attributes).forEach(function (name) { icon.setAttribute(name, attributes[name]); });
    shapes.forEach(function (shape) {
      var element = document.createElementNS(SVG_NAMESPACE, shape[0]);
      Object.keys(shape[1]).forEach(function (name) { element.setAttribute(name, shape[1][name]); });
      icon.appendChild(element);
    });
    return icon;
  }

  function showState(button, field, isVisible) {
    field.type = isVisible ? "text" : "password";
    button.setAttribute("aria-pressed", isVisible ? "true" : "false");
    button.setAttribute("aria-label", isVisible ? "Masquer le mot de passe" : "Afficher le mot de passe");
    button.title = button.getAttribute("aria-label");
    button.replaceChildren(buildIcon(isVisible ? EYE_OFF_SHAPES : EYE_SHAPES));
  }

  function addVisibilityButton(field) {
    if (field.dataset.visibilityToggle === "ready") return;
    field.dataset.visibilityToggle = "ready";
    var wrapper = document.createElement("span");
    wrapper.className = "password-field";
    field.parentNode.insertBefore(wrapper, field);
    wrapper.appendChild(field);
    var button = document.createElement("button");
    button.type = "button";  // jamais « submit » : un clic ne doit pas envoyer le formulaire
    button.className = "password-visibility-button";
    wrapper.appendChild(button);
    showState(button, field, false);
    button.addEventListener("click", function () {
      showState(button, field, field.type === "password");
      field.focus();
    });
    // Le mot de passe repasse masqué à l'envoi : le navigateur ne le propose pas comme simple texte à mémoriser.
    if (field.form) field.form.addEventListener("submit", function () { showState(button, field, false); });
  }

  document.querySelectorAll('input[type="password"]').forEach(addVisibilityButton);
})();
