/*
  Onglet Assistant IA : envoi des questions, affichage de la réponse au fil de l'eau (Server-Sent Events),
  mise en forme sûre des réponses et panneau latéral des logs cités.

  Règle de sécurité : le texte de Claude n'est JAMAIS inséré comme HTML. La mise en forme (titres, listes, tableaux,
  gras, code) construit des éléments avec textContent. Aucun lien ni image n'est créé : une réponse influencée par un
  log malveillant ne peut pas faire charger une adresse externe (fuite de données). Les identifiants [log:…] deviennent
  des boutons qui ouvrent le log dans le panneau latéral de l'application.
*/
(function () {
  "use strict";

  const chat = document.getElementById("ai-chat");
  if (!chat) {
    return;
  }
  const messagesContainer = document.getElementById("ai-messages");
  const composer = document.getElementById("ai-composer");
  const questionInput = document.getElementById("ai-question");
  const sendButton = document.getElementById("ai-send-button");
  const composerError = document.getElementById("ai-composer-error");
  const LOG_REFERENCE_PATTERN = /\[log:([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\]/;
  // Source seulement : chaque appel crée sa propre expression. Une expression « g » partagée garderait sa position
  // (lastIndex) entre l'appel pour le gras et l'appel qui l'englobe, et ce dernier bouclerait sans fin.
  const INLINE_TOKEN_PATTERN_SOURCE =
    "(`[^`\\n]+`)|(\\*\\*[^*\\n]+\\*\\*)|" + LOG_REFERENCE_PATTERN.source + "|(\\*[^*\\s\\n][^*\\n]*\\*)|(_[^_\\s\\n][^_\\n]*_)";
  const PROGRESS_POLL_INTERVAL_MILLISECONDS = 1000;
  let isAnswerInProgress = false;

  /* ---------- Mise en forme sûre (sous-ensemble de Markdown) ---------- */

  function appendInlineText(parent, text, unverifiedLogIds) {
    const inlineTokenPattern = new RegExp(INLINE_TOKEN_PATTERN_SOURCE, "g");
    let lastIndex = 0;
    let match;
    while ((match = inlineTokenPattern.exec(text)) !== null) {
      if (match.index > lastIndex) {
        parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
      }
      if (match[1]) {
        const code = document.createElement("code");
        code.textContent = match[1].slice(1, -1);
        parent.appendChild(code);
      } else if (match[2]) {
        const strong = document.createElement("strong");
        appendInlineText(strong, match[2].slice(2, -2), unverifiedLogIds);
        parent.appendChild(strong);
      } else if (match[3]) {
        parent.appendChild(buildLogReferenceButton(match[3].toLowerCase(), unverifiedLogIds));
      } else if (match[4] || match[5]) {
        const emphasis = document.createElement("em");
        emphasis.textContent = (match[4] || match[5]).slice(1, -1);
        parent.appendChild(emphasis);
      }
      lastIndex = match.index + match[0].length;
    }
    if (lastIndex < text.length) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex)));
    }
  }

  function buildLogReferenceButton(logId, unverifiedLogIds) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "ai-log-reference";
    button.dataset.logId = logId;
    const isUnverified = unverifiedLogIds && unverifiedLogIds.has(logId);
    if (isUnverified) {
      button.classList.add("is-unverified");
      button.title = "Référence NON vérifiée : ce log n'a été renvoyé par aucune recherche de cette réponse.";
    } else {
      button.title = "Ouvrir le log " + logId;
    }
    button.textContent = "log " + logId.slice(0, 8);
    return button;
  }

  function splitTableRow(line) {
    let row = line.trim();
    if (row.startsWith("|")) row = row.slice(1);
    if (row.endsWith("|")) row = row.slice(0, -1);
    return row.split("|").map(function (cell) { return cell.trim(); });
  }

  function isTableSeparator(line) {
    return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line);
  }

  function renderMarkdown(container, text, unverifiedLogIds) {
    const fragment = document.createDocumentFragment();
    const lines = text.replace(/\r\n/g, "\n").split("\n");
    let paragraphLines = [];
    let currentList = null;

    function flushParagraph() {
      if (paragraphLines.length === 0) return;
      const paragraph = document.createElement("p");
      paragraphLines.forEach(function (line, index) {
        if (index > 0) paragraph.appendChild(document.createElement("br"));
        appendInlineText(paragraph, line, unverifiedLogIds);
      });
      fragment.appendChild(paragraph);
      paragraphLines = [];
    }
    function closeList() { currentList = null; }

    for (let index = 0; index < lines.length; index++) {
      const line = lines[index];
      if (/^\s*```/.test(line)) {
        flushParagraph(); closeList();
        const codeLines = [];
        index++;
        while (index < lines.length && !/^\s*```/.test(lines[index])) {
          codeLines.push(lines[index]);
          index++;
        }
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        code.textContent = codeLines.join("\n");
        pre.appendChild(code);
        fragment.appendChild(pre);
        continue;
      }
      const headingMatch = /^\s*(#{1,6})\s+(.*)$/.exec(line);
      if (headingMatch) {
        flushParagraph(); closeList();
        const heading = document.createElement(headingMatch[1].length <= 2 ? "h3" : "h4");
        appendInlineText(heading, headingMatch[2], unverifiedLogIds);
        fragment.appendChild(heading);
        continue;
      }
      if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
        flushParagraph(); closeList();
        fragment.appendChild(document.createElement("hr"));
        continue;
      }
      if (/^\s*\|/.test(line) && index + 1 < lines.length && isTableSeparator(lines[index + 1])) {
        flushParagraph(); closeList();
        const tableWrapper = document.createElement("div");
        tableWrapper.className = "ai-table-scroll";
        const table = document.createElement("table");
        const headerRow = document.createElement("tr");
        splitTableRow(line).forEach(function (cellText) {
          const cell = document.createElement("th");
          appendInlineText(cell, cellText, unverifiedLogIds);
          headerRow.appendChild(cell);
        });
        const tableHead = document.createElement("thead");
        tableHead.appendChild(headerRow);
        table.appendChild(tableHead);
        const tableBody = document.createElement("tbody");
        index += 2;
        while (index < lines.length && /^\s*\|/.test(lines[index])) {
          const row = document.createElement("tr");
          splitTableRow(lines[index]).forEach(function (cellText) {
            const cell = document.createElement("td");
            appendInlineText(cell, cellText, unverifiedLogIds);
            row.appendChild(cell);
          });
          tableBody.appendChild(row);
          index++;
        }
        index--;
        table.appendChild(tableBody);
        tableWrapper.appendChild(table);
        fragment.appendChild(tableWrapper);
        continue;
      }
      const listMatch = /^\s*([-*+•]|\d+[.)])\s+(.*)$/.exec(line);
      if (listMatch) {
        flushParagraph();
        const listTag = /\d/.test(listMatch[1]) ? "ol" : "ul";
        if (!currentList || currentList.tagName.toLowerCase() !== listTag) {
          currentList = document.createElement(listTag);
          fragment.appendChild(currentList);
        }
        const item = document.createElement("li");
        appendInlineText(item, listMatch[2], unverifiedLogIds);
        currentList.appendChild(item);
        continue;
      }
      if (line.trim() === "") {
        flushParagraph(); closeList();
        continue;
      }
      closeList();
      paragraphLines.push(line.trim());
    }
    flushParagraph();
    container.replaceChildren(fragment);
    container.classList.add("is-rendered");
  }

  /* ---------- Éléments de la conversation ---------- */

  function buildIcon(pathData) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("width", "15"); svg.setAttribute("height", "15"); svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none"); svg.setAttribute("stroke", "currentColor"); svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round"); svg.setAttribute("stroke-linejoin", "round"); svg.setAttribute("aria-hidden", "true");
    pathData.forEach(function (data) {
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("d", data);
      svg.appendChild(path);
    });
    return svg;
  }
  const SPARKLES_ICON = [
    "M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z",
    "M20 3v4", "M22 5h-4", "M4 17v2", "M5 18H3",
  ];

  function appendAnalystMessage(questionText) {
    const article = document.createElement("article");
    article.className = "ai-message ai-message-analyst";
    const body = document.createElement("div");
    body.className = "ai-message-body ai-plain-text";
    body.textContent = questionText;
    article.appendChild(body);
    messagesContainer.appendChild(article);
  }

  function appendAssistantMessage(answerMessageId) {
    const article = document.createElement("article");
    article.className = "ai-message ai-message-assistant ai-status-en_attente";
    article.dataset.pendingAnswerId = answerMessageId;
    const avatar = document.createElement("div");
    avatar.className = "ai-message-avatar";
    avatar.appendChild(buildIcon(SPARKLES_ICON));
    const content = document.createElement("div");
    content.className = "ai-message-content";
    const body = document.createElement("div");
    body.className = "ai-message-body";
    body.dataset.markdown = "";
    const footer = document.createElement("div");
    footer.className = "ai-answer-footer";
    content.append(body, footer);
    article.append(avatar, content);
    messagesContainer.appendChild(article);
    return article;
  }

  function scrollToBottomIfFollowing(isFollowing) {
    if (isFollowing) {
      messagesContainer.scrollTop = messagesContainer.scrollHeight;
    }
  }

  function isScrolledNearBottom() {
    return messagesContainer.scrollHeight - messagesContainer.scrollTop - messagesContainer.clientHeight < 120;
  }

  function buildLiveStatus(article) {
    let liveStatus = article.querySelector(".ai-live-status");
    if (!liveStatus) {
      liveStatus = document.createElement("div");
      liveStatus.className = "ai-live-status";
      const thinking = document.createElement("span");
      thinking.className = "ai-thinking";
      const dots = document.createElement("span");
      dots.className = "ai-thinking-dots";
      dots.append(document.createElement("span"), document.createElement("span"), document.createElement("span"));
      const label = document.createElement("span");
      label.className = "ai-thinking-label";
      label.textContent = "Claude analyse la question…";
      thinking.append(dots, label);
      liveStatus.appendChild(thinking);
      article.querySelector(".ai-message-content").insertBefore(liveStatus, article.querySelector(".ai-answer-footer"));
    }
    return liveStatus;
  }

  function renderAnswerFooter(footer, finalMessage) {
    footer.replaceChildren();
    const searches = finalMessage.recherches || [];
    if (searches.length > 0) {
      const details = document.createElement("details");
      details.className = "ai-searches";
      const summary = document.createElement("summary");
      summary.textContent = searches.length + (searches.length > 1 ? " recherches dans la base" : " recherche dans la base");
      details.appendChild(summary);
      const list = document.createElement("ul");
      searches.forEach(function (search) {
        const item = document.createElement("li");
        if (search.message_erreur) item.className = "is-error";
        const label = document.createElement("span");
        label.textContent = search.libelle;
        const detail = document.createElement("small");
        detail.textContent = search.nombre_resultats + (search.nombre_resultats > 1 ? " résultats" : " résultat")
          + " · " + search.duree_millisecondes + " ms" + (search.message_erreur ? " · " + search.message_erreur : "");
        item.append(label, detail);
        list.appendChild(item);
      });
      details.appendChild(list);
      footer.appendChild(details);
    }
    const verified = finalMessage.references_verifiees || [];
    const unknown = finalMessage.references_inconnues || [];
    if (verified.length + unknown.length > 0) {
      const check = document.createElement("p");
      check.className = "ai-citation-check" + (unknown.length ? " has-unknown" : "");
      let text = verified.length + (verified.length > 1 ? " logs cités et vérifiés" : " log cité et vérifié");
      if (unknown.length) {
        text += " · " + unknown.length + (unknown.length > 1 ? " références non vérifiées" : " référence non vérifiée")
          + " (jamais lue par une recherche : à contrôler)";
      }
      check.textContent = text;
      footer.appendChild(check);
    }
    if (finalMessage.modele) {
      const meta = document.createElement("p");
      meta.className = "ai-answer-meta";
      const tokenCount = (finalMessage.jetons_entree || 0) + (finalMessage.jetons_sortie || 0);
      meta.textContent = finalMessage.modele + " · " + tokenCount.toLocaleString("fr-FR") + " jetons";
      footer.appendChild(meta);
    }
  }

  /* ---------- Réception de la réponse ---------- */

  function followAnswer(article, answerMessageId) {
    const body = article.querySelector(".ai-message-body");
    const footer = article.querySelector(".ai-answer-footer");
    let answerText = "";
    let lastFragmentId = 0;
    let isRenderScheduled = false;
    let isFinished = false;
    let eventSource = null;
    let pollTimer = null;
    setAnswerInProgress(true);
    buildLiveStatus(article);
    body.classList.add("is-streaming");

    function scheduleRender() {
      if (isRenderScheduled) return;
      isRenderScheduled = true;
      window.requestAnimationFrame(function () {
        isRenderScheduled = false;
        const isFollowing = isScrolledNearBottom();
        renderMarkdown(body, answerText, null);
        scrollToBottomIfFollowing(isFollowing);
      });
    }

    function handleFragment(fragment) {
      if (fragment.id <= lastFragmentId) return;
      lastFragmentId = fragment.id;
      const liveStatus = buildLiveStatus(article);
      if (fragment.type === "texte") {
        answerText += fragment.contenu;
        liveStatus.querySelector(".ai-thinking-label").textContent = "Claude rédige…";
        scheduleRender();
      } else if (fragment.type === "recherche") {
        const search = document.createElement("span");
        search.className = "ai-live-search";
        search.textContent = fragment.contenu;
        liveStatus.appendChild(search);
        liveStatus.querySelector(".ai-thinking-label").textContent = "Recherche dans la base…";
        scrollToBottomIfFollowing(isScrolledNearBottom());
      } else if (fragment.type === "etat") {
        liveStatus.querySelector(".ai-thinking-label").textContent = fragment.contenu;
      }
    }

    function handleFinal(finalMessage) {
      if (isFinished) return;
      isFinished = true;
      stopReceiving();
      const isFollowing = isScrolledNearBottom();
      body.classList.remove("is-streaming");
      const liveStatus = article.querySelector(".ai-live-status");
      if (liveStatus) liveStatus.remove();
      article.classList.remove("ai-status-en_attente", "ai-status-en_cours");
      article.classList.add("ai-status-" + finalMessage.statut);
      delete article.dataset.pendingAnswerId;
      renderMarkdown(body, finalMessage.contenu || answerText, new Set(finalMessage.references_inconnues || []));
      if (finalMessage.statut === "erreur") {
        const error = document.createElement("p");
        error.className = "ai-answer-error";
        error.textContent = finalMessage.message_erreur || "La réponse n'a pas pu être rédigée.";
        article.querySelector(".ai-message-content").insertBefore(error, footer);
      }
      renderAnswerFooter(footer, finalMessage);
      scrollToBottomIfFollowing(isFollowing);
      setAnswerInProgress(false);
    }

    function stopReceiving() {
      if (eventSource) { eventSource.close(); eventSource = null; }
      if (pollTimer) { window.clearTimeout(pollTimer); pollTimer = null; }
    }

    function pollProgress() {
      fetch("/ia/reponses/" + answerMessageId + "/progression?apres=" + lastFragmentId, { credentials: "same-origin" })
        .then(function (response) {
          if (!response.ok) throw new Error("HTTP " + response.status);
          return response.json();
        })
        .then(function (progress) {
          progress.fragments.forEach(handleFragment);
          if (progress.message_final) {
            handleFinal(progress.message_final);
          } else if (!isFinished) {
            pollTimer = window.setTimeout(pollProgress, PROGRESS_POLL_INTERVAL_MILLISECONDS);
          }
        })
        .catch(function () {
          if (!isFinished) pollTimer = window.setTimeout(pollProgress, PROGRESS_POLL_INTERVAL_MILLISECONDS * 3);
        });
    }

    function openStream() {
      if (!("EventSource" in window)) {
        pollProgress();
        return;
      }
      eventSource = new EventSource("/ia/reponses/" + answerMessageId + "/flux?apres=" + lastFragmentId);
      eventSource.addEventListener("fragment", function (event) { handleFragment(JSON.parse(event.data)); });
      eventSource.addEventListener("fin", function (event) { handleFinal(JSON.parse(event.data)); });
      eventSource.addEventListener("erreur", function (event) {
        stopReceiving();
        handleFinal({ statut: "erreur", contenu: answerText, message_erreur: JSON.parse(event.data).detail });
      });
      eventSource.onerror = function () {
        // Coupure (proxy, redémarrage) : on bascule sur la lecture périodique, qui reprend au dernier morceau reçu.
        if (isFinished) return;
        if (eventSource) { eventSource.close(); eventSource = null; }
        pollProgress();
      };
    }
    openStream();
  }

  function setAnswerInProgress(isInProgress) {
    isAnswerInProgress = isInProgress;
    sendButton.disabled = isInProgress;
    questionInput.setAttribute("aria-busy", isInProgress ? "true" : "false");
  }

  /* ---------- Envoi d'une question ---------- */

  function showComposerError(message) {
    composerError.textContent = message;
    composerError.hidden = !message;
  }

  function addConversationToList(conversationId, title) {
    const list = document.querySelector(".ai-conversation-list");
    const emptyList = document.querySelector(".ai-empty-list");
    let container = list;
    if (!container) {
      container = document.createElement("nav");
      container.className = "ai-conversation-list";
      if (emptyList) emptyList.replaceWith(container);
      else document.querySelector(".ai-conversations-panel").appendChild(container);
    }
    container.querySelectorAll(".is-active").forEach(function (link) { link.classList.remove("is-active"); });
    const link = document.createElement("a");
    link.href = "/ia?conversation=" + conversationId;
    link.className = "ai-conversation-link is-active";
    const titleElement = document.createElement("span");
    titleElement.textContent = title.length > 80 ? title.slice(0, 79) + "…" : title;
    const date = document.createElement("small");
    date.textContent = "À l'instant";
    link.append(titleElement, date);
    container.prepend(link);
    const chatTitle = chat.querySelector(".ai-chat-title h2");
    if (chatTitle) chatTitle.textContent = titleElement.textContent;
  }

  function submitQuestion(questionText) {
    const question = questionText.trim();
    if (!question || isAnswerInProgress) return;
    showComposerError("");
    setAnswerInProgress(true);
    const conversationId = chat.dataset.conversationId || null;
    const payload = { question: question };
    if (conversationId) payload.conversation_id = conversationId;
    fetch("/ia/questions", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload),
    })
      .then(function (response) {
        return response.json().then(function (data) { return { response: response, data: data }; });
      })
      .then(function (result) {
        if (!result.response.ok) {
          setAnswerInProgress(false);
          showComposerError(result.data.detail || "La question n'a pas pu être envoyée.");
          return;
        }
        const created = result.data;
        if (!conversationId) {
          chat.dataset.conversationId = created.conversation_id;
          window.history.replaceState(null, "", "/ia?conversation=" + created.conversation_id);
          addConversationToList(created.conversation_id, question.replace(/\s+/g, " "));
        }
        const welcome = document.getElementById("ai-welcome");
        if (welcome) welcome.remove();
        questionInput.value = "";
        resizeQuestionInput();
        appendAnalystMessage(question);
        const article = appendAssistantMessage(created.reponse_message_id);
        messagesContainer.scrollTop = messagesContainer.scrollHeight;
        followAnswer(article, created.reponse_message_id);
      })
      .catch(function () {
        setAnswerInProgress(false);
        showComposerError("Impossible de joindre l'application. Vérifiez la connexion puis réessayez.");
      });
  }

  function resizeQuestionInput() {
    questionInput.style.height = "auto";
    questionInput.style.height = Math.min(questionInput.scrollHeight + 2, 220) + "px";
  }

  composer.addEventListener("submit", function (event) {
    event.preventDefault();
    submitQuestion(questionInput.value);
  });
  questionInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      submitQuestion(questionInput.value);
    }
  });
  questionInput.addEventListener("input", resizeQuestionInput);
  document.querySelectorAll("[data-example-question]").forEach(function (button) {
    button.addEventListener("click", function () {
      submitQuestion(button.textContent);
    });
  });

  /* ---------- Panneau latéral des logs cités ---------- */

  const drawer = document.getElementById("ai-log-drawer");
  const drawerContent = document.getElementById("ai-log-drawer-content");
  const drawerTitle = document.getElementById("ai-log-drawer-title");
  const drawerBackdrop = document.querySelector(".side-drawer-backdrop");

  function openDrawer() {
    drawer.hidden = false;
    drawerBackdrop.hidden = false;
    document.body.classList.add("has-side-drawer-open");
    window.requestAnimationFrame(function () {
      drawer.classList.add("is-open");
      drawerBackdrop.classList.add("is-open");
    });
    drawer.querySelector("[data-side-drawer-close]").focus();
  }

  function closeDrawer() {
    if (drawer.hidden) return;
    drawer.classList.remove("is-open");
    drawerBackdrop.classList.remove("is-open");
    document.body.classList.remove("has-side-drawer-open");
    window.setTimeout(function () {
      drawer.hidden = true;
      drawerBackdrop.hidden = true;
    }, 320);
  }

  async function showLogInDrawer(logId) {
    drawerTitle.textContent = "Log " + logId.slice(0, 8);
    drawerContent.textContent = "Chargement du log…";
    openDrawer();
    try {
      const response = await fetch("/alertes/" + encodeURIComponent(logId) + "/apercu", { credentials: "same-origin" });
      if (!response.ok) throw new Error("HTTP " + response.status);
      // Fragment rendu par l'application (Jinja2, texte des logs échappé) : même source que la page Alertes.
      drawerContent.innerHTML = await response.text();
      const summary = drawerContent.querySelector("[data-drawer-title]");
      if (summary) drawerTitle.textContent = summary.dataset.drawerTitle;
    } catch (error) {
      drawerContent.textContent = "Ce log est introuvable dans la base (identifiant cité par erreur ?).";
    }
  }

  messagesContainer.addEventListener("click", function (event) {
    const reference = event.target.closest(".ai-log-reference");
    if (reference) showLogInDrawer(reference.dataset.logId);
  });
  if (drawer && drawerBackdrop) {
    document.addEventListener("click", function (event) {
      if (event.target.closest("[data-side-drawer-close]")) closeDrawer();
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") closeDrawer();
    });
  }

  /* ---------- Au chargement ---------- */

  document.querySelectorAll(".ai-message-assistant").forEach(function (article) {
    const body = article.querySelector("[data-markdown]");
    if (body && !article.dataset.pendingAnswerId) {
      const unknownReferences = new Set((body.dataset.unknownReferences || "").split(",").filter(Boolean));
      renderMarkdown(body, body.textContent, unknownReferences);
    }
  });
  document.querySelectorAll("[data-pending-answer-id]").forEach(function (article) {
    article.querySelector(".ai-message-body").textContent = "";
    followAnswer(article, article.dataset.pendingAnswerId);
  });
  messagesContainer.scrollTop = messagesContainer.scrollHeight;
  resizeQuestionInput();
})();
