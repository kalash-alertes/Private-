/*
  Paramètres > Accès à Claude : lance un test (question par défaut ou message tapé) ou la copie de la clé, puis relit
  la demande jusqu'à son résultat. Le worker IA fait le travail ; la réponse de Claude est insérée en texte, jamais en HTML.
*/
(function () {
  "use strict";

  const section = document.getElementById("claude-access");
  if (!section) {
    return;
  }
  const testButton = document.getElementById("claude-test-button");
  const customToggle = document.getElementById("claude-custom-toggle");
  const customForm = document.getElementById("claude-custom-form");
  const customInput = document.getElementById("claude-custom-message");
  const customSendButton = document.getElementById("claude-custom-send");
  const synchronizeButton = document.getElementById("claude-synchronize-button");
  const synchronizeStatus = document.getElementById("claude-synchronize-status");
  const tokenExpiration = document.getElementById("claude-token-expiration");
  const testResult = document.getElementById("claude-test-result");
  const isSynchronizationAvailable = !synchronizeButton.disabled;
  const POLL_INTERVAL_MILLISECONDS = 700;
  const MAXIMUM_WAIT_MILLISECONDS = 180000;

  function setBusy(isBusy) {
    testButton.disabled = isBusy;
    customSendButton.disabled = isBusy;
    synchronizeButton.disabled = isBusy || !isSynchronizationAvailable;
  }

  async function requestJson(url, options) {
    let response;
    try {
      response = await fetch(url, { headers: { "Content-Type": "application/json", Accept: "application/json" }, ...options });
    } catch (networkError) {
      throw new Error("L'application ne répond pas.");
    }
    const content = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(typeof content.detail === "string" ? content.detail : "Demande refusée par l'application.");
    }
    return content;
  }

  /** Dépose la demande puis attend son résultat (statut « termine » ou « erreur »). */
  async function runRequest(url, body) {
    let request = await requestJson(url, { method: "POST", body: JSON.stringify(body) });
    const deadline = Date.now() + MAXIMUM_WAIT_MILLISECONDS;
    while (request.statut !== "termine" && request.statut !== "erreur") {
      if (Date.now() > deadline) {
        throw new Error("Aucune réponse du service de l'assistant IA.");
      }
      await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MILLISECONDS));
      request = await requestJson("/parametres/acces-claude/demandes/" + request.id);
    }
    return request;
  }

  /** state = running | success | failure ; facts = [[libellé, valeur], ...]. */
  function showTestResult(state, title, subtitle, facts) {
    testResult.hidden = false;
    testResult.dataset.state = state;
    testResult.querySelector(".claude-test-symbol").textContent = { running: "", success: "✓", failure: "✕" }[state];
    testResult.querySelector(".claude-test-title").textContent = title;
    testResult.querySelector(".claude-test-subtitle").textContent = subtitle;
    const factList = testResult.querySelector(".claude-test-facts");
    factList.replaceChildren();
    for (const [label, value] of facts || []) {
      const term = document.createElement("dt");
      const description = document.createElement("dd");
      term.textContent = label;
      description.textContent = value;
      factList.append(term, description);
    }
  }

  /** Sans message : le serveur pose sa petite question par défaut. */
  async function runConnectionTest(customMessage) {
    setBusy(true);
    testButton.textContent = "Test en cours…";
    showTestResult("running", "Test en cours…", "Question envoyée à Claude. Cela prend quelques secondes.");
    try {
      const request = await runRequest("/parametres/acces-claude/test", customMessage ? { message: customMessage } : {});
      const facts = [["Question", "« " + request.message + " »"]];
      if (request.statut === "termine") {
        facts.push(["Réponse de Claude", "« " + request.reponse + " »"]);
        facts.push(["Temps de réponse", (request.duree_millisecondes / 1000).toFixed(1).replace(".", ",") + " s"]);
        showTestResult("success", "Connexion réussie : Claude répond", "L'assistant IA peut répondre aux analystes.", facts);
      } else {
        facts.push(["Cause", request.message_erreur]);
        showTestResult("failure", "Échec : Claude ne répond pas", "L'assistant IA ne peut pas répondre pour le moment.", facts);
      }
    } catch (error) {
      showTestResult("failure", "Échec : test impossible", "Le test n'a pas pu aller jusqu'au bout.", [["Cause", error.message]]);
    } finally {
      testButton.textContent = "Relancer le test";
      setBusy(false);
    }
  }

  testButton.addEventListener("click", () => runConnectionTest());

  customToggle.addEventListener("click", () => {
    customForm.hidden = !customForm.hidden;
    customToggle.setAttribute("aria-expanded", String(!customForm.hidden));
    if (!customForm.hidden) {
      customInput.focus();
    }
  });

  customForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const message = customInput.value.trim();
    if (message && !customSendButton.disabled) {
      runConnectionTest(message);
    }
  });

  function showSynchronizeStatus(text, isError) {
    synchronizeStatus.textContent = text;
    synchronizeStatus.classList.toggle("is-error", isError);
    synchronizeStatus.hidden = !text;
  }

  synchronizeButton.addEventListener("click", async () => {
    setBusy(true);
    showSynchronizeStatus("", false);
    synchronizeButton.textContent = "Synchronisation…";
    try {
      const request = await runRequest("/parametres/acces-claude/synchronisation", {});
      if (request.expiration_cle_affichee) {
        tokenExpiration.textContent = "Expire le " + request.expiration_cle_affichee;
      }
      if (request.statut === "termine") {
        showSynchronizeStatus("Clé synchronisée.", false);
      } else {
        showSynchronizeStatus("Clé non synchronisée. " + request.message_erreur, true);
      }
    } catch (error) {
      showSynchronizeStatus("Clé non synchronisée. " + error.message, true);
    } finally {
      synchronizeButton.textContent = "Synchroniser la clé";
      setBusy(false);
    }
  });
})();
