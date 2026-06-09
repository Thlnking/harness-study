const fs = require("node:fs");
const path = require("node:path");
const { app, BrowserWindow, ipcMain } = require("electron");

const DATA_FOLDER_NAME = "knowledge-base-data";
const DOCUMENTS_FILE = "documents.json";
const HISTORY_FILE = "qa-history.json";

function ensureLocalDataDir() {
  const dataDir = path.join(app.getPath("userData"), DATA_FOLDER_NAME);
  fs.mkdirSync(dataDir, { recursive: true });

  const documentsPath = path.join(dataDir, DOCUMENTS_FILE);
  const historyPath = path.join(dataDir, HISTORY_FILE);

  if (!fs.existsSync(documentsPath)) {
    const seedDocuments = [
      {
        id: "doc-getting-started",
        title: "知识库使用说明",
        content:
          "这是一个本地知识库应用。左侧用于管理文档，右侧用于提问和查看回答。所有文档和问答历史都会保存在本地数据目录中。",
        createdAt: new Date().toISOString(),
      },
      {
        id: "doc-electron",
        title: "Electron 应用特性",
        content:
          "应用使用 Electron 构建，窗口左侧展示文档列表，右侧提供问答面板。问答逻辑会在本地文档中检索最相关的片段并生成回答。",
        createdAt: new Date().toISOString(),
      },
    ];
    fs.writeFileSync(documentsPath, JSON.stringify(seedDocuments, null, 2), "utf8");
  }

  if (!fs.existsSync(historyPath)) {
    fs.writeFileSync(historyPath, "[]", "utf8");
  }

  return { dataDir, documentsPath, historyPath };
}

function readJson(filePath, fallback) {
  try {
    return JSON.parse(fs.readFileSync(filePath, "utf8"));
  } catch {
    return fallback;
  }
}

function writeJson(filePath, payload) {
  fs.writeFileSync(filePath, JSON.stringify(payload, null, 2), "utf8");
}

function tokenize(text) {
  return text
    .toLowerCase()
    .split(/[^a-z0-9\u4e00-\u9fa5]+/u)
    .filter(Boolean);
}

function scoreDocument(question, document) {
  const questionTerms = tokenize(question);
  const contentTerms = tokenize(`${document.title} ${document.content}`);
  const termSet = new Set(contentTerms);
  return questionTerms.reduce((score, term) => score + (termSet.has(term) ? 1 : 0), 0);
}

function buildAnswer(question, matchedDocuments) {
  if (!matchedDocuments.length) {
    return "本地知识库里没有找到足够相关的内容。可以先在左侧新增文档，再重新提问。";
  }

  const summary = matchedDocuments
    .map((document) => {
      const snippet = document.content.replace(/\s+/g, " ").slice(0, 120);
      return `《${document.title}》提到：${snippet}`;
    })
    .join("\n\n");

  return `基于当前本地文档，我整理到这些相关信息：\n\n${summary}\n\n问题：${question}`;
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1320,
    height: 860,
    minWidth: 980,
    minHeight: 640,
    title: "本地知识库",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  win.loadFile(path.join(__dirname, "renderer", "index.html"));
}

ipcMain.handle("app:init", () => {
  const { dataDir, documentsPath, historyPath } = ensureLocalDataDir();
  return {
    dataDir,
    documents: readJson(documentsPath, []),
    history: readJson(historyPath, []),
  };
});

ipcMain.handle("documents:add", (_event, payload) => {
  const { documentsPath } = ensureLocalDataDir();
  const documents = readJson(documentsPath, []);
  const nextDocument = {
    id: `doc-${Date.now()}`,
    title: payload.title.trim(),
    content: payload.content.trim(),
    createdAt: new Date().toISOString(),
  };
  documents.unshift(nextDocument);
  writeJson(documentsPath, documents);
  return documents;
});

ipcMain.handle("qa:ask", (_event, payload) => {
  const { documentsPath, historyPath } = ensureLocalDataDir();
  const documents = readJson(documentsPath, []);
  const history = readJson(historyPath, []);

  const scopedDocuments = payload.documentId
    ? documents.filter((document) => document.id === payload.documentId)
    : documents;

  const matchedDocuments = [...scopedDocuments]
    .map((document) => ({
      ...document,
      relevance: scoreDocument(payload.question, document),
    }))
    .sort((a, b) => b.relevance - a.relevance)
    .filter((document) => document.relevance > 0)
    .slice(0, 3);

  const answer = buildAnswer(payload.question, matchedDocuments);
  const entry = {
    id: `qa-${Date.now()}`,
    question: payload.question.trim(),
    answer,
    documentId: payload.documentId || null,
    createdAt: new Date().toISOString(),
  };

  history.unshift(entry);
  writeJson(historyPath, history);

  return {
    answer,
    history,
    references: matchedDocuments.map(({ id, title }) => ({ id, title })),
  };
});

app.whenReady().then(() => {
  ensureLocalDataDir();
  createWindow();

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
