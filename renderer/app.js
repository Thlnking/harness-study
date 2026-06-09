const state = {
  documents: [],
  history: [],
  selectedDocumentId: null,
};

const elements = {
  docCount: document.querySelector("#doc-count"),
  dataDir: document.querySelector("#data-dir"),
  documentForm: document.querySelector("#document-form"),
  documentTitle: document.querySelector("#document-title"),
  documentContent: document.querySelector("#document-content"),
  documentList: document.querySelector("#document-list"),
  selectedDoc: document.querySelector("#selected-doc"),
  questionForm: document.querySelector("#question-form"),
  questionInput: document.querySelector("#question-input"),
  answerOutput: document.querySelector("#answer-output"),
  answerReferences: document.querySelector("#answer-references"),
  historyList: document.querySelector("#history-list"),
};

function escapeHtml(text) {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function renderDocuments() {
  elements.docCount.textContent = `${state.documents.length} 篇文档`;
  elements.selectedDoc.textContent = state.selectedDocumentId
    ? `当前范围：${state.documents.find((document) => document.id === state.selectedDocumentId)?.title || "单篇文档"}`
    : "当前范围：全部文档";

  if (!state.documents.length) {
    elements.documentList.innerHTML = '<div class="empty-state">还没有文档，先在上方新增一篇。</div>';
    return;
  }

  elements.documentList.innerHTML = state.documents
    .map((document) => {
      const isActive = document.id === state.selectedDocumentId;
      return `
        <button class="document-item ${isActive ? "active" : ""}" data-id="${document.id}">
          <span class="document-title">${escapeHtml(document.title)}</span>
          <span class="document-meta">${new Date(document.createdAt).toLocaleString()}</span>
          <span class="document-content">${escapeHtml(document.content.slice(0, 88))}</span>
        </button>
      `;
    })
    .join("");

  elements.documentList.querySelectorAll(".document-item").forEach((button) => {
    button.addEventListener("click", () => {
      const clickedId = button.dataset.id;
      state.selectedDocumentId = state.selectedDocumentId === clickedId ? null : clickedId;
      renderDocuments();
    });
  });
}

function renderHistory() {
  if (!state.history.length) {
    elements.historyList.innerHTML = '<div class="empty-state">还没有问答记录。</div>';
    return;
  }

  elements.historyList.innerHTML = state.history
    .map(
      (entry) => `
        <article class="history-item">
          <p class="history-question">${escapeHtml(entry.question)}</p>
          <p class="history-answer">${escapeHtml(entry.answer)}</p>
        </article>
      `,
    )
    .join("");
}

function renderReferences(references) {
  if (!references.length) {
    elements.answerReferences.innerHTML = '<span class="reference-tag muted">无命中文档</span>';
    return;
  }

  elements.answerReferences.innerHTML = references
    .map((reference) => `<span class="reference-tag">${escapeHtml(reference.title)}</span>`)
    .join("");
}

async function loadApp() {
  const payload = await window.knowledgeBaseApi.init();
  state.documents = payload.documents;
  state.history = payload.history;
  elements.dataDir.textContent = payload.dataDir;
  renderDocuments();
  renderHistory();
}

elements.documentForm.addEventListener("submit", async (event) => {
  event.preventDefault();

  const title = elements.documentTitle.value.trim();
  const content = elements.documentContent.value.trim();
  if (!title || !content) {
    return;
  }

  state.documents = await window.knowledgeBaseApi.addDocument({ title, content });
  elements.documentForm.reset();
  renderDocuments();
});

elements.questionForm.addEventListener("submit", async (event) => {
  event.preventDefault();

  const question = elements.questionInput.value.trim();
  if (!question) {
    return;
  }

  elements.answerOutput.textContent = "正在检索本地文档...";
  const result = await window.knowledgeBaseApi.askQuestion({
    question,
    documentId: state.selectedDocumentId,
  });

  state.history = result.history;
  elements.answerOutput.textContent = result.answer;
  renderReferences(result.references);
  renderHistory();
});

loadApp();
