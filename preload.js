const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("knowledgeBaseApi", {
  init: () => ipcRenderer.invoke("app:init"),
  addDocument: (payload) => ipcRenderer.invoke("documents:add", payload),
  askQuestion: (payload) => ipcRenderer.invoke("qa:ask", payload),
});
