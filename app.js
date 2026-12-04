const $ = (id) => document.getElementById(id);
const workspace = document.querySelector(".workspace");
const imageTypes = new Set([".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"]);
const modelTypes = new Set([".3dm", ".stp", ".step"]);
const resultRows = new Map();
let files = [], selected = null, selectionVersion = 0, category = "local", loadVersion = 0;
let modelViewer = null, modelAbort = null, modelJob = null;
let localFolder = "", localQuery = "", localResultsTruncated = false, localSkipped = 0;
function updateModelAppearance() {
  if (!modelViewer) return;
  modelViewer.setSun($("model-sun").getAttribute("aria-pressed") === "true", Number($("sun-strength").value));
  modelViewer.setMaterial($("model-material").value, $("model-color").value);
}
function clearModel() {
  if (modelJob) {
    fetch(`/api/model/cancel?job=${encodeURIComponent(modelJob)}`, {method: "POST", keepalive: true}).catch(() => {});
    modelJob = null;
  }
  modelAbort?.abort();
  modelAbort = null;
  modelViewer?.dispose();
  modelViewer = null;
  $("model-preview").hidden = true;
}
const icons = () => window.lucide?.createIcons();
const tokens = (query) => query.trim().toLocaleLowerCase().split(/\s+/u).filter(Boolean);
const matches = (name, query) => tokens(query).every((part) => name.toLocaleLowerCase().includes(part));
const sizeText = (size) => !Number.isFinite(size) ? "大小未知" : size >= 1073741824 ? `${(size / 1073741824).toFixed(2)} GB` : size >= 1048576 ? `${(size / 1048576).toFixed(1)} MB` : `${Math.ceil(size / 1024)} KB`;
const dateText = (time) => new Date(time * 1000).toLocaleDateString("zh-CN");
function text(tag, content, className) {
  const element = document.createElement(tag);
  element.textContent = content;
  if (className) element.className = className;
  return element;
}
function highlighted(name, query) {
  const fragment = document.createDocumentFragment();
  const parts = tokens(query), lower = name.toLocaleLowerCase();
  const marked = new Set();
  for (const part of parts) {
    let start = lower.indexOf(part);
    while (start >= 0) {
      for (let i = start; i < start + part.length; i++) marked.add(i);
      start = lower.indexOf(part, start + 1);
    }
  }
  let pos = 0;
  while (pos < name.length) {
    const active = marked.has(pos);
    let end = pos + 1;
    while (end < name.length && marked.has(end) === active) end++;
    fragment.append(text(active ? "mark" : "span", name.slice(pos, end)));
    pos = end;
  }
  return fragment;
}
function render() {
  const query = category === "local" ? localQuery : $("query").value;
  const filtered = category === "local" ? [...files] : files.filter((file) => matches(file.name, query));
  const sort = $("sort").value;
  filtered.sort((a, b) => sort === "modified" ? b.modified - a.modified : sort === "size" ? (b.size || 0) - (a.size || 0) : a.name.localeCompare(b.name, "zh-CN", {numeric: true}) || a.folder.localeCompare(b.folder, "zh-CN"));
  $("count").textContent = category === "local" && query.trim()
    ? `本地匹配 ${filtered.length} 条${localResultsTruncated ? "（最多显示 200 条，请缩小范围）" : ""}${localSkipped ? ` · 跳过 ${localSkipped} 项` : ""}`
    : query.trim() ? `找到 ${filtered.length} 个文件 · 共 ${files.length} 个` : category === "local" ? (localFolder ? "输入关键词后搜索" : "请选择要搜索的文件夹") : `全部 ${files.length} 个文件`;
  $("count").title = $("count").textContent;
  $("clear").hidden = !$("query").value;
  updateSource();
  updateEmptyState(filtered.length, query);
  const fragment = document.createDocumentFragment();
  resultRows.clear();
  for (const file of filtered) {
    const row = document.createElement("div");
    row.className = "file-row" + (selected?.id === file.id ? " selected" : "");
    row.dataset.fileId = file.id;
    const preview = document.createElement("button");
    preview.type = "button";
    preview.className = "file-select";
    preview.setAttribute("aria-pressed", String(selected?.id === file.id));
    const extension = file.extension || "";
    const badge = text("span", (extension.replace(/^\./, "") || "文件").slice(0, 5).toUpperCase(), "file-badge");
    if (extension === ".pdf") badge.dataset.kind = "pdf";
    if (imageTypes.has(extension)) badge.dataset.kind = "image";
    if (category === "models" || modelTypes.has(extension)) badge.dataset.kind = "model";
    if (category === "models") {
      const thumbnail = document.createElement("img");
      thumbnail.loading = "lazy";
      thumbnail.alt = "";
      thumbnail.src = `/api/thumbnail/${file.id}`;
      thumbnail.addEventListener("error", () => thumbnail.remove());
      badge.append(thumbnail);
    }
    const body = text("span", "", "file-body");
    const name = text("strong", "", "file-name");
    name.append(highlighted(file.name, query));
    const meta = `${sizeText(file.size)}   ·   ${dateText(file.modified)}`;
    body.append(name, text("span", file.folder === "." ? "根目录" : file.folder, "file-folder"));
    preview.title = [file.name, file.folder, meta].join("\n");
    preview.append(badge, body, text("span", sizeText(file.size), "file-meta"));
    preview.addEventListener("click", () => selectFile(file));
    resultRows.set(file.id, preview);
    const download = document.createElement("a");
    download.className = "icon-button file-download";
    download.href = `/pdf/${file.id}/${encodeURIComponent(file.name)}?download=1`;
    download.download = file.name;
    download.title = "保存副本";
    download.setAttribute("aria-label", `下载 ${file.name}`);
    download.addEventListener("click", async (event) => {
      if (!window.pywebview?.api) return;
      event.preventDefault();
      try {
        const result = await window.pywebview.api.save_file(file.id);
        if (result && !result.ok && !result.cancelled) throw new Error(result.error);
      } catch (error) {
        $("notice").textContent = `保存失败：${error.message}`;
        $("notice").hidden = false;
      }
    });
    const icon = document.createElement("i");
    icon.setAttribute("data-lucide", "download");
    download.append(icon);
    row.append(preview, download);
    fragment.append(row);
  }
  const focusedRow = document.activeElement?.closest(".file-row");
  const focusedId = focusedRow?.dataset.fileId;
  $("results").replaceChildren(fragment);
  if (focusedId) {
    const button = resultRows.get(focusedId);
    (button || $("query")).focus({ preventScroll: true });
  }
  icons();
}
function updateSource() {
  if (category === "local") {
    $("source").textContent = localFolder || "本地 · 未选择文件夹";
  }
  const total = $("total");
  total.hidden = category === "local" || !total.textContent;
  $("source-summary").title = [$("source").textContent, total.hidden ? "" : total.textContent].filter(Boolean).join(" · ");
}
function updateEmptyState(resultCount, query) {
  const empty = $("empty");
  empty.hidden = resultCount > 0;
  if (empty.hidden) return;
  const needsFolder = category === "local" && !localFolder;
  const needsQuery = category === "local" && !query.trim();
  let title = "没有匹配的文件";
  let description = "试试其他文件名关键词";
  if (needsFolder) {
    title = "选择要搜索的文件夹";
    description = "选定范围后，输入文件名关键词进行搜索。";
  } else if (needsQuery) {
    title = "搜索此文件夹";
    description = "输入文件名关键词，按 Enter 搜索。";
  } else if (!query.trim() && category !== "local") {
    title = "暂无文件";
    description = "";
  }
  $("empty-title").textContent = title;
  $("empty-description").textContent = description;
  $("empty-description").hidden = !description;
  const icon = $("empty-icon");
  icon.setAttribute("data-lucide", needsFolder ? "folder-search" : "search");
}
function setRowSelected(file, active) {
  const button = resultRows.get(file?.id);
  if (!button) return;
  button.setAttribute("aria-pressed", String(active));
  button.closest(".file-row").classList.toggle("selected", active);
}
function closePreview() {
  selectionVersion++;
  clearModel();
  setRowSelected(selected, false);
  selected = null;
  workspace.classList.remove("show-preview");
  $("reader-empty").hidden = false;
  $("reader-content").hidden = true;
  $("pdf-frame").src = "about:blank";
  $("preview-image").removeAttribute("src");
}
function dismissPreview() {
  const button = resultRows.get(selected?.id);
  closePreview();
  (button || $("query")).focus({ preventScroll: true });
}
async function selectFile(file) {
  const version = ++selectionVersion;
  clearModel();
  setRowSelected(selected, false);
  selected = file;
  setRowSelected(file, true);
  workspace.classList.add("show-preview");
  $("reader-empty").hidden = true;
  $("reader-content").hidden = false;
  $("selected-name").textContent = file.name;
  $("selected-name").title = file.name;
  $("selected-folder").textContent = file.folder === "." ? "根目录" : file.folder;
  $("selected-folder").title = $("selected-folder").textContent;
  $("selected-meta").textContent = [sizeText(file.size), dateText(file.modified)].join(" · ");
  if (!$("results").getClientRects().length) $("close-pdf").focus({ preventScroll: true });
  $("pdf-error").hidden = true;
  $("model-error").hidden = true;
  $("pdf-frame").src = "about:blank";
  $("pdf-frame").hidden = true;
  $("image-preview").hidden = true;
  $("preview-image").removeAttribute("src");
  $("file-details").hidden = true;
  const extension = file.extension || "";
  const isImage = imageTypes.has(extension);
  if (modelTypes.has(extension)) {
    $("model-preview").hidden = false;
    $("model-loading").hidden = false;
    $("model-message").textContent = "正在读取模型，较大的文件可能需要一些时间…";
    modelAbort = new AbortController();
    modelJob = crypto.randomUUID();
    try {
      const [response, viewer] = await Promise.all([
        fetch(`/api/model/${file.id}?job=${encodeURIComponent(modelJob)}`, { signal: modelAbort.signal }),
        import("/model_viewer.js")
      ]);
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "模型读取失败");
      if (version !== selectionVersion) return;
      modelViewer = viewer.createModelViewer($("model-preview"), data);
      updateModelAppearance();
      $("model-loading").hidden = true;
    } catch (error) {
      if (version !== selectionVersion || error.name === "AbortError") return;
      $("model-loading").hidden = true;
        $("model-error").textContent = `无法预览模型：${error.message}`;
        $("model-error").hidden = false;
    }
    return;
  }
  if (extension !== ".pdf" && !isImage) {
    $("detail-type").textContent = `${extension ? extension.slice(1).toUpperCase() : "未知类型"} 文件`;
    $("detail-size").textContent = sizeText(file.size);
    $("file-details").hidden = false;
    return;
  }
  try {
    const response = await fetch(`/api/content/${file.id}`, {method: "HEAD"});
    if (!response.ok) throw new Error("文件已移动、删除或磁盘暂不可用，请刷新列表。");
    if (version !== selectionVersion) return;
    if (isImage) {
      $("preview-image").alt = file.name;
      $("preview-image").src = `/api/content/${file.id}`;
      $("image-preview").hidden = false;
    } else {
      $("pdf-frame").hidden = false;
      $("pdf-frame").src = `/viewer.html?file=${file.id}&name=${encodeURIComponent(file.name)}`;
    }
  } catch (error) {
    if (version !== selectionVersion) return;
    $("pdf-error").textContent = error.message;
    $("pdf-error").hidden = false;
  }
}
async function load(refresh = false) {
  const version = ++loadVersion;
  const activeCategory = category;
  let scanning = true;
  $("count").textContent = "";
  $("load-message").textContent = "正在读取文件列表…";
  $("load-status").hidden = false;
  $("empty").hidden = true;
  $("refresh").disabled = true;
  $("refresh").classList.add("busy");
  $("notice").hidden = true;
  try {
    if (refresh) {
      const response = await fetch(`/api/refresh?category=${activeCategory}`, {method: "POST"});
      if (!response.ok) throw new Error("刷新失败，请稍后重试。");
    }
    const response = await fetch(`/api/files?category=${activeCategory}`);
    if (!response.ok) throw new Error("无法读取文件列表。");
    const data = await response.json();
    if (version !== loadVersion) return;
    if (data.loading) {
      scanning = true;
      $("source").textContent = data.root;
      $("total").textContent = "";
      updateSource();
      setTimeout(() => { if (version === loadVersion) load(); }, 1200);
      return;
    }
    scanning = false;
    files = data.files;
    $("source").textContent = data.root;
    $("total").textContent = `${files.length} 个文件 · ${sizeText(data.bytes)}`;
    if (selected && !files.some((file) => file.id === selected.id)) closePreview();
    if (!data.available) {
      $("notice").textContent = "源目录暂不可用，显示上次保存的列表。请检查 O: 盘连接后刷新。";
      $("notice").hidden = false;
    } else if (data.errors.length) {
      $("notice").textContent = `已读取 ${files.length} 个文件，另有 ${data.errors.length} 处无法访问。`;
      $("notice").hidden = false;
    }
    render();
    if (data.syncing) {
      setTimeout(() => { if (version === loadVersion) load(); }, 1200);
    }
  } catch (error) {
    if (version !== loadVersion) return;
    scanning = false;
    $("notice").textContent = error.message;
    $("notice").hidden = false;
    render();
  } finally {
    if (version === loadVersion) {
      if (!scanning) $("load-status").hidden = true;
      $("refresh").disabled = false;
      $("refresh").classList.remove("busy");
    }
  }
}
function switchCategory(next) {
  if (category === next) return;
  if (category === "local") {
    resetLocalSearch();
    $("tab-local").classList.remove("active");
    $("tab-local").setAttribute("aria-pressed", "false");
  }
  if (next === "local") {
    category = "local";
    files = [];
    closePreview();
    for (const item of ["local", "files", "models"]) {
      const active = item === "local";
      $("tab-" + item).classList.toggle("active", active);
      $("tab-" + item).setAttribute("aria-pressed", String(active));
    }
    $("local-controls").hidden = false;
    $("total").textContent = "";
    $("load-status").hidden = true;
    $("refresh").disabled = false;
    render();
    return;
  }
  $("local-controls").hidden = true;
  category = next;
  files = [];
  closePreview();
  for (const item of ["files", "models"]) {
    const active = item === category;
    $(`tab-${item}`).classList.toggle("active", active);
    $(`tab-${item}`).setAttribute("aria-pressed", String(active));
  }
  $("source").textContent = category === "files" ? "O:\\AI 文件整理" : "O:\\模型文件整理";
  $("total").textContent = "";
  render();
  load();
}
function resetLocalSearch() {
  ++loadVersion;
  window.pywebview?.api?.cancel_folder_search();
  localQuery = "";
  localResultsTruncated = false;
  localSkipped = 0;
  files = [];
  $("notice").hidden = true;
  $("load-status").hidden = true;
  $("local-search").disabled = false;
  if (selected) closePreview();
  render();
}
async function searchLocalFiles() {
  const query = $("query").value.trim();
  if (!query || !localFolder || category !== "local") return;
  const version = ++loadVersion;
  $("notice").hidden = true;
  $("load-message").textContent = "正在搜索所选文件夹…";
  $("load-status").hidden = false;
  $("local-search").disabled = true;
  try {
    const data = await window.pywebview.api.search_folder(query);
    if (version !== loadVersion || data.cancelled) return;
    if (!data.ok) throw new Error(data.error);
    localQuery = query;
    files = data.files;
    localResultsTruncated = data.truncated;
    localSkipped = data.skipped;
    if (selected && !files.some((file) => file.id === selected.id)) closePreview();
    render();
  } catch (error) {
    if (version !== loadVersion) return;
    $("notice").textContent = error.message;
    $("notice").hidden = false;
  } finally {
    if (version === loadVersion) {
      $("load-status").hidden = true;
      $("local-search").disabled = false;
    }
  }
}
async function updateNas() {
  try {
    const response = await fetch("/api/nas");
    if (!response.ok) throw new Error("unavailable");
    const data = await response.json();
    $("nas").classList.toggle("online", data.connected);
    $("nas").title = `NAS ${data.host}：${data.checked === null ? "正在检测" : data.connected ? "SMB 端口连通" : "SMB 端口未连通"}`;
    $("nas").setAttribute("aria-label", $("nas").title);
  } catch {
    $("nas").classList.remove("online");
    $("nas").title = "NAS 状态不可用";
  }
}
$("tab-files").addEventListener("click", () => switchCategory("files"));
$("tab-local").addEventListener("click", () => switchCategory("local"));
$("tab-models").addEventListener("click", () => switchCategory("models"));
$("open-folder").addEventListener("click", async () => {
  if (!selected || !window.pywebview?.api) return;
  const result = await window.pywebview.api.open_folder(selected.id);
  if (!result.ok) { $("notice").textContent = result.error; $("notice").hidden = false; }
});
$("preview-image").addEventListener("error", () => {
  if (!$("image-preview").hidden) { $("pdf-error").textContent = "无法读取图片，请检查文件或刷新列表。"; $("pdf-error").hidden = false; }
});
$("query").addEventListener("input", () => category === "local" ? resetLocalSearch() : render());
function handleSearchKeys(event) {
  if (event.isComposing || document.body.classList.contains("rename-blocked")) return;
  const query = $("query");
  const fromQuery = event.target === query;
  const fromResult = event.target.classList?.contains("file-select");
  if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "k") {
    event.preventDefault();
    query.focus();
    query.select();
  } else if (event.key === "Escape" && selected) {
    event.preventDefault();
    dismissPreview();
  } else if (event.key === "Enter" && fromQuery) {
    if (category === "local" && !$("local-search").disabled) searchLocalFiles();
    if (category !== "local") resultRows.values().next().value?.click();
  } else if ((fromQuery || fromResult) && !event.altKey && !event.ctrlKey && !event.metaKey &&
             (event.key === "ArrowDown" || event.key === "ArrowUp") && resultRows.size) {
    event.preventDefault();
    if (fromQuery && !$("results").getClientRects().length) closePreview();
    const direction = event.key === "ArrowDown" ? 1 : -1;
    const buttons = Array.from(resultRows.values());
    const index = fromQuery ? (direction > 0 ? -1 : buttons.length) : buttons.indexOf(event.target);
    const next = buttons[index + direction] || (direction < 0 ? query : buttons.at(-1));
    next.focus();
  }
}
document.addEventListener("keydown", handleSearchKeys);
$("pdf-frame").addEventListener("load", () => {
  $("pdf-frame").contentDocument?.addEventListener("keydown", handleSearchKeys);
});
$("sort").addEventListener("change", render);
$("clear").addEventListener("click", () => { $("query").value = ""; category === "local" ? resetLocalSearch() : render(); $("query").focus(); });
$("refresh").addEventListener("click", () => category === "local" ? searchLocalFiles() : load(true));
$("local-search").addEventListener("click", searchLocalFiles);
$("local-folder").addEventListener("click", async () => {
  try {
    const data = await window.pywebview?.api?.choose_search_folder();
    if (data?.cancelled) return;
    if (!data?.ok) throw new Error(data?.error || "请选择在桌面程序中使用本地搜索。");
    localFolder = data.folder;
    $("local-folder").title = localFolder;
    $("local-folder-name").textContent = localFolder.split(/[\\/]/).filter(Boolean).pop() || localFolder;
    if (category === "local") {
      resetLocalSearch();
      $("query").focus();
    }
  } catch (error) {
    $("notice").textContent = error.message;
    $("notice").hidden = false;
  }
});
let updateTimer;
async function refreshUpdateStatus() {
  if (!window.pywebview?.api) return;
  try {
    const status = await window.pywebview.api.update_status();
    const active = ["checking", "downloading", "preparing"].includes(status.state);
    $("install-update").hidden = status.state !== "ready";
    clearTimeout(updateTimer);
    if (active) updateTimer = setTimeout(refreshUpdateStatus, 800);
  } catch { /* The next launch will retry the update check. */ }
}
$("install-update").addEventListener("click", async () => {
  try {
    const result = await window.pywebview.api.install_update();
    if (!result.ok) alert(`更新安装失败：${result.error}`);
  } catch (error) { alert(`更新安装失败：${error.message}`); }
});
function setWindowMaximized(maximized) {
  workspace.classList.toggle("window-maximized", maximized);
  const button = $("window-maximize");
  button.title = maximized ? "还原窗口" : "最大化";
  button.setAttribute("aria-label", button.title);
}
async function showWindowControls() {
  const bridge = window.pywebview?.api;
  if (typeof bridge?.window_action !== "function" || typeof bridge.window_maximized !== "function") return;
  const controls = $("window-controls");
  if (!controls.hidden) return;
  const dragRegion = $("window-drag-region");
  dragRegion.classList.add("pywebview-drag-region");
  controls.hidden = false;
  const updateMaximized = async () => setWindowMaximized(await bridge.window_maximized());
  const invoke = async (action) => {
    try {
      const maximized = await bridge.window_action(action);
      if (typeof maximized === "boolean") setWindowMaximized(maximized);
    } catch (error) {
      if (action === "close") return;
      $("notice").textContent = "窗口操作失败：" + error.message;
      $("notice").hidden = false;
    }
  };
  $("window-minimize").addEventListener("click", () => invoke("minimize"));
  $("window-maximize").addEventListener("click", () => invoke("toggle-maximize"));
  $("window-close").addEventListener("click", () => invoke("close"));
  dragRegion.addEventListener("dblclick", () => invoke("toggle-maximize"));
  let resizeTimer;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => updateMaximized().catch(() => {}), 100);
  });
  await updateMaximized();
}
window.addEventListener("pywebviewready", () => {
  refreshUpdateStatus();
  showWindowControls().catch(() => {});
});
$("close-pdf").addEventListener("click", dismissPreview);
$("model-fit").addEventListener("click", () => modelViewer?.fit());
$("model-sun").addEventListener("click", () => {
  const button = $("model-sun");
  button.setAttribute("aria-pressed", String(button.getAttribute("aria-pressed") !== "true"));
  updateModelAppearance();
});
$("sun-strength").addEventListener("input", updateModelAppearance);
$("model-material").addEventListener("change", updateModelAppearance);
$("model-color").addEventListener("input", updateModelAppearance);
icons();
if (new URLSearchParams(window.location.search).get("rename-warning") === "1") {
  $("rename-warning").hidden = false;
  document.body.classList.add("rename-blocked");
  $("exit-renamed").addEventListener("click", () => window.pywebview?.api?.close_warning());
} else {
  render();
  updateNas();
  setInterval(updateNas, 10000);
}
