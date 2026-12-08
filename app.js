const $ = (id) => document.getElementById(id);
const workspace = document.querySelector(".workspace");
const imageTypes = new Set([".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"]);
const modelTypes = new Set([".3dm", ".stp", ".step"]);
const filters = document.querySelectorAll(".scope-filters button");
const activeFilters = new Set();
const resultRows = new Map();
const materialSwatches = document.querySelectorAll(".model-swatch");
let files = [], selected = null, selectionVersion = 0, category = "local", loadVersion = 0;
let modelViewer = null, modelAbort = null, modelJob = null;
let localFolder = "", localQuery = "", localResultsTruncated = false, localSkipped = 0, folderListing = false;
let nasQuery = "";
let nasEnabled = false, nasModeVersion = 0;
let nasRequest = Promise.resolve();
function updateModelAppearance() {
  if (!modelViewer) return;
  modelViewer.setSun($("model-sun").getAttribute("aria-pressed") === "true", Number($("sun-strength").value));
  modelViewer.setMaterial($("model-material").value, $("model-color").value);
  modelViewer.setRotation($("model-rotate").getAttribute("aria-pressed") === "true");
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
function filePath(file) {
  const root = category === "local" ? localFolder : $("source").textContent;
  const folder = file.folder === "." ? "" : file.folder;
  if (folder.startsWith("\\") || /^[a-z]:[\\/]/i.test(folder)) return `${folder}\\${file.name}`;
  return [root.replace(/[\\/]+$/, ""), folder, file.name].filter(Boolean).join("\\");
}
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
  const liveFolder = category === "local" && folderListing;
  const query = liveFolder ? $("query").value : category === "local" ? localQuery : nasQuery;
  const matched = category === "local" && !liveFolder ? files : files.filter((file) => matches(file.name, query));
  const filtered = activeFilters.size ? matched.filter((file) => file.is_directory ||
    activeFilters.has(file.extension) || (activeFilters.has("image") && imageTypes.has(file.extension))
  ) : [...matched];
  const sort = $("sort").value;
  filtered.sort((a, b) => sort === "modified" ? b.modified - a.modified : sort === "size" ? (b.size || 0) - (a.size || 0) : a.name.localeCompare(b.name, "zh-CN", {numeric: true}) || a.folder.localeCompare(b.folder, "zh-CN"));
  $("count").textContent = category === "local" && (query.trim() || liveFolder)
    ? `${filtered.length} 项${localResultsTruncated ? (liveFolder ? " · 仅显示前 5000 项" : " · 仅筛选前 200 个匹配项") : ""}${localSkipped ? ` · 跳过 ${localSkipped} 项` : ""}`
    : `${filtered.length} 项`;
  $("count").title = $("count").textContent;
  $("clear").hidden = !$("query").value;
  updateSource();
  if (selected && !filtered.some((file) => file.id === selected.id)) closePreview();
  updateEmptyState(filtered.length, query, matched.length);
  const fragment = document.createDocumentFragment();
  resultRows.clear();
  for (const file of filtered) {
    const row = document.createElement("div");
    if (file.is_directory) {
      row.className = "file-row directory-row";
      row.dataset.fileId = file.id;
      const open = document.createElement("button");
      open.type = "button";
      open.className = "file-select";
      open.title = "搜索文件夹 " + file.path;
      const icon = text("i", "", "directory-icon");
      icon.setAttribute("data-lucide", "folder");
      icon.setAttribute("aria-hidden", "true");
      const body = text("span", "", "file-body");
      body.append(text("strong", file.name, "file-name"),
        text("span", file.path + " · 文件夹", "file-folder"));
      open.append(icon, body);
      open.addEventListener("click", () => openSearchFolder(file.path));
      resultRows.set(file.id, open);
      row.append(open);
      fragment.append(row);
      continue;
    }
    row.className = "file-row" + (selected?.id === file.id ? " selected" : "");
    row.dataset.fileId = file.id;
    const preview = document.createElement("button");
    preview.type = "button";
    preview.className = "file-select";
    preview.setAttribute("aria-pressed", String(selected?.id === file.id));
    const extension = file.extension || "";
    const badge = text("span", "", "file-badge");
    if (extension === ".pdf") badge.dataset.kind = "pdf";
    if (imageTypes.has(extension)) badge.dataset.kind = "image";
    if (category === "models" || modelTypes.has(extension) || extension === ".blend") badge.dataset.kind = "model";
    if (file.video) badge.dataset.kind = "video";
    const fileIcon = text("i", "");
    fileIcon.setAttribute("data-lucide", { pdf: "file-text", image: "image", model: "box", video: "film" }[badge.dataset.kind] || "file");
    fileIcon.setAttribute("aria-hidden", "true");
    badge.append(fileIcon);
    if (file.thumbnail) {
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
    const path = filePath(file);
    const origin = text("span", category === "local" ? "本地" : "NAS", "file-origin");
    origin.dataset.origin = category === "local" ? "local" : "nas";
    body.append(name, text("span", path, "file-folder"));
    preview.title = [file.name, path, meta].join("\n");
    preview.append(badge, body, origin);
    preview.addEventListener("click", () => selectFile(file));
    resultRows.set(file.id, preview);
    const download = document.createElement("a");
    download.className = "icon-button file-download";
    download.href = `/pdf/${file.id}/${encodeURIComponent(file.name)}?download=1`;
    download.download = file.name;
    download.title = "保存副本 (D)";
    download.setAttribute("aria-label", `下载 ${file.name}`);
    download.setAttribute("aria-keyshortcuts", "D");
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
    $("source").textContent = localFolder || "本地全盘";
  }
  const total = $("total");
  const scope = $("scope-path");
  scope.textContent = $("source").textContent || "NAS";
  scope.title = scope.textContent;
  $("clear-scope").hidden = category !== "local" || !localFolder;
  total.hidden = category === "local" || !total.textContent;
  $("source-summary").title = [$("source").textContent, total.hidden ? "" : total.textContent].filter(Boolean).join(" · ");
}
function updateEmptyState(resultCount, query, matchedCount) {
  const empty = $("empty");
  empty.hidden = resultCount > 0;
  if (empty.hidden) return;
  const needsQuery = category === "local" && !folderListing && !query.trim();
  let title = category === "local" ? "没有匹配的文件或文件夹" : "没有匹配的文件";
  let description = "试试其他文件名关键词";
  if (needsQuery) {
    title = localFolder ? "搜索此文件夹" : "搜索本地全盘";
    description = "输入文件名关键词，按 Enter 搜索。";
  } else if (category === "local" && folderListing && !query.trim()) {
    title = "此文件夹为空";
    description = "";
  } else if (matchedCount && activeFilters.size) {
    title = "没有符合筛选条件的文件";
    description = "取消文件类型筛选可查看其他结果。";
  } else if (!query.trim() && category !== "local") {
    title = "暂无文件";
    description = "";
  }
  $("empty-title").textContent = title;
  $("empty-description").textContent = description;
  $("empty-description").hidden = !description;
}
function setRowSelected(file, active) {
  const button = resultRows.get(file?.id);
  if (!button) return;
  button.setAttribute("aria-pressed", String(active));
  button.closest(".file-row").classList.toggle("selected", active);
}
function clearVideo() {
  const video = $("video-preview");
  if (!video.hasAttribute("src")) return;
  video.pause();
  video.removeAttribute("src");
  video.removeAttribute("poster");
  video.hidden = true;
  video.load();
}
function closePreview() {
  selectionVersion++;
  clearModel();
  clearVideo();
  setRowSelected(selected, false);
  selected = null;
  workspace.classList.remove("show-preview");
  $("reader-empty").hidden = false;
  $("reader-content").hidden = true;
  $("preview-actions").hidden = true;
  $("preview-title").textContent = "实时预览";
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
  clearVideo();
  setRowSelected(selected, false);
  selected = file;
  setRowSelected(file, true);
  workspace.classList.add("show-preview");
  $("reader-empty").hidden = true;
  $("reader-content").hidden = false;
  $("preview-actions").hidden = false;
  $("selected-name").textContent = file.name;
  $("selected-name").title = file.name;
  $("selected-folder").textContent = filePath(file);
  $("selected-folder").title = $("selected-folder").textContent;
  $("meta-size").textContent = sizeText(file.size);
  $("meta-source").textContent = category === "local" ? "本地磁盘" : "NAS";
  $("meta-date").textContent = Number.isFinite(file.modified) ? dateText(file.modified) : "未知";
  if (!$("results").getClientRects().length) $("close-pdf").focus({ preventScroll: true });
  $("pdf-error").hidden = true;
  $("model-error").hidden = true;
  $("pdf-frame").src = "about:blank";
  $("pdf-frame").hidden = true;
  $("image-preview").hidden = true;
  $("preview-image").removeAttribute("src");
  $("file-details").hidden = true;
  const extension = file.extension || "";
  const format = extension.slice(1).toUpperCase() || "未知类型";
  $("preview-format").textContent = format;
  $("meta-format").textContent = format;
  $("meta-format-label").textContent = "文件类型";
  $("preview-format").hidden = extension === ".pdf";
  const isImage = imageTypes.has(extension);
  $("preview-title").textContent = modelTypes.has(extension) ? "3D 预览" : "实时预览";
  if (file.video) {
    const video = $("video-preview");
    $("preview-title").textContent = "视频预览";
    video.setAttribute("aria-label", file.name);
    video.poster = `/api/thumbnail/${file.id}`;
    video.src = `/api/content/${file.id}`;
    video.hidden = false;
    return;
  }
  if (modelTypes.has(extension)) {
    $("model-preview").hidden = false;
    $("model-loading").hidden = false;
    $("model-message").textContent = "正在读取模型，较大的文件可能需要一些时间…";
    modelAbort = new AbortController();
    modelJob = crypto.randomUUID();
    try {
      const [response, viewer] = await Promise.all([
        fetch(`/api/model/${file.id}?job=${encodeURIComponent(modelJob)}`, { signal: modelAbort.signal }),
        import("/model_viewer.js?v=0.4.1")
      ]);
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "模型读取失败");
      if (version !== selectionVersion) return;
      modelViewer = viewer.createModelViewer($("model-preview"), data);
      $("meta-format-label").textContent = "预览三角面";
      $("meta-format").textContent = (data.indices.length / 3).toLocaleString("zh-CN");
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
    $("file-details").hidden = false;
    if (file.thumbnail) {
      const image = $("preview-image");
      image.alt = `${file.name} 的缩略图`;
      image.src = `/api/thumbnail/${file.id}`;
      try {
        await image.decode();
        if (version !== selectionVersion) return;
        $("preview-title").textContent = "缩略图";
        $("file-details").hidden = true;
        $("image-preview").hidden = false;
      } catch {
        if (version === selectionVersion) image.removeAttribute("src");
      }
    }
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
      $("pdf-frame").src = `/viewer.html?v=stitch&file=${file.id}&name=${encodeURIComponent(file.name)}`;
    }
  } catch (error) {
    if (version !== selectionVersion) return;
    $("pdf-error").textContent = error.message;
    $("pdf-error").hidden = false;
  }
}
async function load() {
  const version = ++loadVersion;
  const activeCategory = category;
  let scanning = true;
  $("count").textContent = "";
  $("load-message").textContent = "正在读取文件列表…";
  $("load-status").hidden = false;
  $("empty").hidden = true;
  $("notice").hidden = true;
  try {
    await nasRequest;
    if (version !== loadVersion || !nasEnabled) return;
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
    }
  }
}
function switchCategory(next) {
  if (category === next) return;
  if (category === "local") window.pywebview?.api?.cancel_folder_search();
  ++loadVersion;
  category = next;
  const local = next === "local";
  closePreview();
  files = [];
  localQuery = "";
  localResultsTruncated = false;
  localSkipped = 0;
  folderListing = false;
  if (!local) nasQuery = $("query").value.trim();
  for (const tab of ["local", "files", "models"]) {
    $("tab-" + tab).setAttribute("aria-pressed", String(tab === next));
  }
  document.querySelector(".categories").dataset.category = next;
  $("local-folder").hidden = !local;
  $("total").textContent = "";
  $("notice").hidden = true;
  $("load-status").hidden = true;
  $("local-search").disabled = false;
  if (!local) $("source").textContent = "";
  render();
  if (local && localFolder) loadFolderListing();
  if (!local) load();
}
function resetLocalSearch() {
  ++loadVersion;
  window.pywebview?.api?.cancel_folder_search();
  localQuery = "";
  localResultsTruncated = false;
  localSkipped = 0;
  $("notice").hidden = true;
  $("load-status").hidden = true;
  $("local-search").disabled = false;
  if (localFolder) {
    loadFolderListing();
    return;
  }
  files = [];
  folderListing = false;
  if (selected) closePreview();
  render();
}
async function loadFolderListing() {
  const version = ++loadVersion;
  $("notice").hidden = true;
  $("load-message").textContent = "正在读取文件夹…";
  $("load-status").hidden = false;
  try {
    const data = await window.pywebview.api.list_search_folder();
    if (version !== loadVersion || data.cancelled) return;
    if (!data.ok) throw new Error(data.error);
    files = data.files;
    folderListing = true;
    localQuery = "";
    localResultsTruncated = data.truncated;
    localSkipped = data.skipped;
    render();
  } catch (error) {
    if (version !== loadVersion) return;
    files = [];
    folderListing = false;
    render();
    $("notice").textContent = "无法读取文件夹：" + error.message;
    $("notice").hidden = false;
  } finally {
    if (version === loadVersion) $("load-status").hidden = true;
  }
}
function applyNasQuery() {
  const query = $("query").value.trim();
  if (query === nasQuery) resultRows.values().next().value?.click();
  else {
    nasQuery = query;
    render();
  }
}
async function searchLocalFiles() {
  const query = $("query").value.trim();
  if (!query || category !== "local" || $("local-search").disabled) return;
  const version = ++loadVersion;
  $("notice").hidden = true;
  $("load-message").textContent = localFolder ? "正在搜索所选文件夹及子目录…" : "正在搜索本地全盘…";
  $("load-status").hidden = false;
  $("local-search").disabled = true;
  try {
    const data = await window.pywebview.api.search_folder(query);
    if (version !== loadVersion || data.cancelled) return;
    if (!data.ok) throw new Error(data.error);
    localQuery = query;
    files = data.files;
    folderListing = false;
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
function setNasStatus(label, state = "unknown", detail = label) {
  $("nas").dataset.state = state;
  $("nas-label").textContent = label;
  $("nas").title = detail;
  const nasConnected = state === "online" || state === "partial";
  document.querySelector(".categories").dataset.nas = String(nasConnected);
  $("tab-files").hidden = !nasConnected;
  $("tab-models").hidden = !nasConnected;
  if (!nasConnected && category !== "local") setNasMode("local");
}
async function updateNas() {
  let nextPoll = 10000;
  try {
    const response = await fetch("/api/nas");
    if (!response.ok) throw new Error("unavailable");
    const status = await response.json();
    if (status.state === "config_error") {
      setNasStatus("NAS 配置有误", "offline", status.error);
      return;
    }
    if (status.checking) nextPoll = 1000;
    if (status.checked === null) {
      setNasStatus("NAS 检测中");
      return;
    }
    const labels = {
      online: "NAS 已连接",
      partial: "NAS 部分目录可用",
      inaccessible: "NAS 目录不可访问",
      offline: "NAS 未连接",
    };
    const directoryLabels = {
      readable: "可读取",
      denied: "权限不足",
      missing: "目录不存在",
      unavailable: "无法读取",
    };
    const directoryDetails = Object.values(status.directories).map(
      ({ path, state }) => `${path}：${directoryLabels[state]}`
    );
    const smb = status.smb_reachable ? "SMB 主机可达" : "SMB 主机不可达";
    const label = labels[status.state];
    setNasStatus(label, status.state, [label, smb, ...directoryDetails].join("\n"));
  } catch {
    setNasStatus("NAS 状态不可用");
  } finally {
    setTimeout(updateNas, nextPoll);
  }
}
function setNasMode(next) {
  const enabled = next !== "local";
  nasEnabled = enabled;
  const version = ++nasModeVersion;
  nasRequest = nasRequest.catch(() => {}).then(async () => {
    if (version !== nasModeVersion) return;
    const response = await fetch("/api/nas?enabled=" + Number(enabled), {method: "POST"});
    if (!response.ok) {
      const status = await response.json().catch(() => ({}));
      throw new Error(status.error || "NAS 开关暂不可用，请重试。");
    }
  });
  switchCategory(next);
  nasRequest.catch((error) => {
    if (version !== nasModeVersion) return;
    $("notice").textContent = error.message;
    $("notice").hidden = false;
  });
}
for (const tab of ["local", "files", "models"]) {
  $("tab-" + tab).addEventListener("click", () => {
    if (category === tab) return;
    if (category === "local" || tab === "local") setNasMode(tab);
    else switchCategory(tab);
  });
}
for (const filter of filters) {
  filter.addEventListener("click", () => {
    const extension = filter.dataset.extensions;
    const enabled = !activeFilters.delete(extension);
    if (enabled) activeFilters.add(extension);
    filter.setAttribute("aria-pressed", String(enabled));
    render();
  });
}
async function openContainingFolder(fileId) {
  if (!fileId || !window.pywebview?.api) return;
  try {
    const result = await window.pywebview.api.open_folder(fileId);
    if (!result.ok) throw new Error(result.error);
  } catch (error) {
    $("notice").textContent = `无法打开所在目录：${error.message}`;
    $("notice").hidden = false;
  }
}
async function openSearchFolder(path) {
  try {
    const result = await window.pywebview.api.open_search_folder(path);
    if (!result.ok) throw new Error(result.error);
    localFolder = result.folder;
    $("local-folder").title = localFolder;
    $("query").value = "";
    if (category !== "local") setNasMode("local");
    else resetLocalSearch();
    $("query").focus();
  } catch (error) {
    $("notice").textContent = "无法打开文件夹：" + error.message;
    $("notice").hidden = false;
  }
}
$("open-folder").addEventListener("click", () => openContainingFolder(selected?.id));
$("preview-image").addEventListener("error", () => {
  if (!$("image-preview").hidden) { $("pdf-error").textContent = "无法读取图片，请检查文件或刷新列表。"; $("pdf-error").hidden = false; }
});
$("video-preview").addEventListener("error", () => {
  const video = $("video-preview");
  if (video.hidden || !video.error) return;
  $("pdf-error").textContent = "无法播放此视频。请检查文件，或用本机播放器打开。";
  $("pdf-error").hidden = false;
});
$("query").addEventListener("input", () => {
  if (category !== "local") $("clear").hidden = !$("query").value;
  else if (localFolder && folderListing) render();
  else resetLocalSearch();
});
function handleSearchKeys(event) {
  if (event.isComposing || document.body.classList.contains("rename-blocked")) return;
  const query = $("query");
  const fromQuery = event.target === query;
  const fromResult = event.target.classList?.contains("file-select");
  const key = event.key.toLowerCase();
  const row = event.target.closest?.("#results .file-row");
  if ((event.ctrlKey || event.metaKey) && !event.altKey && key === "k") {
    event.preventDefault();
    query.focus();
    query.select();
  } else if (event.key === "Escape" && selected && !document.fullscreenElement) {
    event.preventDefault();
    dismissPreview();
  } else if (event.key === "Enter" && fromQuery) {
    if (category === "local" && !$("local-search").disabled) searchLocalFiles();
    if (category !== "local") applyNasQuery();
  } else if (row && !row.classList.contains("directory-row") && !event.repeat && !event.altKey && !event.ctrlKey && !event.metaKey && (key === "d" || key === "i")) {
    event.preventDefault();
    if (key === "d") row.querySelector(".file-download").click();
    else openContainingFolder(row.dataset.fileId);
  } else if ((fromQuery || fromResult) && !event.altKey && !event.ctrlKey && !event.metaKey && resultRows.size) {
    const vertical = event.key === "ArrowDown" || event.key === "ArrowUp";
    const grid = workspace.classList.contains("results-grid");
    const horizontal = grid && fromResult && (event.key === "ArrowRight" || event.key === "ArrowLeft");
    if (!vertical && !horizontal) return;
    event.preventDefault();
    if (fromQuery && !$("results").getClientRects().length) closePreview();
    const forward = event.key === "ArrowDown" || event.key === "ArrowRight";
    const buttons = Array.from(resultRows.values());
    if (fromQuery) {
      (forward ? buttons[0] : buttons.at(-1)).focus();
      return;
    }
    const columns = grid && vertical ? getComputedStyle($("results")).gridTemplateColumns.split(" ").length : 1;
    const target = buttons[buttons.indexOf(event.target) + (forward ? columns : -columns)];
    (target || (forward ? buttons.at(-1) : query)).focus();
  }
}
document.addEventListener("keydown", handleSearchKeys);
$("pdf-frame").addEventListener("load", () => {
  $("pdf-frame").contentDocument?.addEventListener("keydown", handleSearchKeys);
});
$("sort").addEventListener("change", render);
for (const view of ["list", "grid"]) {
  $("view-" + view).addEventListener("click", () => {
    workspace.classList.toggle("results-grid", view === "grid");
    $("view-list").setAttribute("aria-pressed", String(view === "list"));
    $("view-grid").setAttribute("aria-pressed", String(view === "grid"));
  });
}
$("clear").addEventListener("click", () => {
  $("query").value = "";
  if (category !== "local") {
    nasQuery = "";
    render();
  } else if (localFolder && folderListing) render();
  else resetLocalSearch();
  $("query").focus();
});
$("local-search").addEventListener("click", () => {
  if (category !== "local") applyNasQuery();
  else if (!$("query").value.trim()) $("query").focus();
  else searchLocalFiles();
});
$("local-folder").addEventListener("click", async () => {
  try {
    const data = await window.pywebview?.api?.choose_search_folder();
    if (data?.cancelled) return;
    if (!data?.ok) throw new Error(data?.error || "请选择在桌面程序中使用本地搜索。");
    localFolder = data.folder;
    $("local-folder").title = localFolder;
    if (category === "local") {
      resetLocalSearch();
      $("query").focus();
    }
  } catch (error) {
    $("notice").textContent = error.message;
    $("notice").hidden = false;
  }
});
$("clear-scope").addEventListener("click", async () => {
  try {
    await window.pywebview.api.clear_search_folder();
    localFolder = "";
    $("local-folder").title = "选择文件夹";
    if (category === "local") {
      resetLocalSearch();
      $("query").focus();
    }
  } catch (error) {
    $("notice").textContent = error.message;
    $("notice").hidden = false;
  }
});
const updateButton = $("install-update");
const updateFeedback = $("update-feedback");
const busyUpdateStates = new Set(["idle", "checking", "downloading", "preparing", "installing"]);
let updateTimer;
let updateStatus = {state: "idle"};
let updateActionPending = false;

function renderUpdateStatus(status) {
  updateStatus = status;
  updateButton.dataset.state = status.state;
  const progress = status.state === "downloading" ? status.progress : null;
  $("update-arc").setAttribute("stroke-dasharray", progress === null ? "0 100" : `${progress} ${100 - progress}`);
  const percentage = progress === null ? "" : `${progress}%`;
  $("update-percent").textContent = percentage;
  const message = [status.message, percentage].filter(Boolean).join(" ");
  const action = status.state === "ready" ? "" :
    status.state === "error" ? "点击重试" : busyUpdateStates.has(status.state) ? "" : "点击检查更新";
  const description = [`当前版本 ${status.version || "—"}`, `目标版本 ${status.latest || "—"}`, message,
    status.install_error || action].filter(Boolean).join("\n");
  updateButton.title = description;
  updateButton.setAttribute("aria-label", description.replaceAll("\n", "，"));
  updateButton.setAttribute("aria-disabled", String(updateActionPending || busyUpdateStates.has(status.state)));
  const feedback = [
    status.install_error && `安装失败，已恢复旧版。原因：${status.install_error}`,
    (status.state === "error" || status.state === "available") && status.message,
    (status.state === "error" || (status.install_error && status.state === "ready")) && "点击顶部更新按钮重试。",
  ].filter(Boolean).join(" ");
  updateFeedback.dataset.state = status.state;
  updateFeedback.hidden = !feedback;
  if (updateFeedback.textContent !== feedback) updateFeedback.textContent = feedback;
}

async function refreshUpdateStatus() {
  clearTimeout(updateTimer);
  try {
    const response = await fetch("/api/update", {cache: "no-store"});
    if (!response.ok) throw new Error("无法获取更新状态");
    renderUpdateStatus(await response.json());
    if (busyUpdateStates.has(updateStatus.state)) {
      updateTimer = setTimeout(refreshUpdateStatus, 300);
    }
  } catch (error) {
    renderUpdateStatus({...updateStatus, state: "error", message: error.message});
  }
}

updateButton.addEventListener("click", async () => {
  if (updateActionPending || busyUpdateStates.has(updateStatus.state)) return;
  updateActionPending = true;
  const installing = updateStatus.state === "ready";
  if (installing) renderUpdateStatus({...updateStatus, state: "installing", message: "正在重启并安装…"});
  try {
    if (installing) {
      const install = window.pywebview?.api?.install_update;
      if (!install) throw new Error("请在桌面软件中安装更新。");
      const result = await install();
      if (!result.ok) throw new Error(result.error);
    } else {
      const response = await fetch("/api/update/check", {method: "POST"});
      if (!response.ok) throw new Error("无法重新检查更新");
      await refreshUpdateStatus();
    }
  } catch (error) {
    renderUpdateStatus({...updateStatus, state: "error", message: error.message});
  } finally {
    updateActionPending = false;
    renderUpdateStatus(updateStatus);
  }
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
  if (typeof bridge.window_begin_move === "function") {
    let start = null;
    const dragAllowed = (event) => {
      const target = event.target;
      if (target.closest("button, a, input, select, textarea, .file-row, .model-preview, iframe, video")) return false;
      if (target.closest(".model-tools, .model-controls")) return false;
      const scroll = target.closest(".result-scroll");
      if (scroll && event.clientX >= scroll.getBoundingClientRect().left + scroll.clientWidth) return false;
      return Boolean(target.closest(".workspace"));
    };
    document.addEventListener("dblclick", (event) => {
      if (dragAllowed(event)) invoke("toggle-maximize");
    });
    document.addEventListener("pointerdown", (event) => {
      if (event.button === 0 && event.isPrimary && dragAllowed(event)) {
        start = { id: event.pointerId, x: event.screenX, y: event.screenY };
      }
    });
    window.addEventListener("pointermove", (event) => {
      if (start?.id !== event.pointerId) return;
      if (!(event.buttons & 1)) {
        start = null;
        return;
      }
      if (Math.hypot(event.screenX - start.x, event.screenY - start.y) < 4) return;
      start = null;
      bridge.window_begin_move().catch(() => {});
    });
    window.addEventListener("pointerup", () => { start = null; });
    window.addEventListener("pointercancel", () => { start = null; });
  }
  let resizeTimer;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => updateMaximized().catch(() => {}), 100);
  });
  await updateMaximized();
}
document.addEventListener("dragover", (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = event.target.closest(".library") ? "copy" : "none";
});
document.addEventListener("drop", (event) => event.preventDefault());
window.handleFolderDrop = (paths) => {
  if (paths.length === 1 && paths[0]) {
    openSearchFolder(paths[0]);
  } else {
    $("notice").textContent = "请从资源管理器一次拖入一个文件夹。";
    $("notice").hidden = false;
  }
};
window.addEventListener("pywebviewready", () => {
  window.pywebview?.api?.interface_ready?.();
  showWindowControls().catch(() => {});
});
$("close-pdf").addEventListener("click", dismissPreview);
$("model-fit").addEventListener("click", () => modelViewer?.fit());
$("model-rotate").addEventListener("click", () => {
  const button = $("model-rotate");
  button.setAttribute("aria-pressed", String(button.getAttribute("aria-pressed") !== "true"));
  updateModelAppearance();
});
$("model-sun").addEventListener("click", () => {
  const button = $("model-sun");
  button.setAttribute("aria-pressed", String(button.getAttribute("aria-pressed") !== "true"));
  updateModelAppearance();
});
$("sun-strength").addEventListener("input", updateModelAppearance);
$("model-material").addEventListener("change", (event) => {
  $("model-color").value = event.target.selectedOptions[0].dataset.color;
  updateMaterialColor();
});
function updateMaterialColor() {
  for (const swatch of materialSwatches) {
    swatch.setAttribute("aria-pressed", String(swatch.dataset.color === $("model-color").value));
  }
  updateModelAppearance();
}
$("model-color").addEventListener("input", updateMaterialColor);
for (const swatch of materialSwatches) {
  swatch.addEventListener("click", () => {
    $("model-color").value = swatch.dataset.color;
    updateMaterialColor();
  });
}
icons();
if (new URLSearchParams(window.location.search).get("rename-warning") === "1") {
  $("rename-warning").hidden = false;
  document.body.classList.add("rename-blocked");
  $("exit-renamed").addEventListener("click", () => window.pywebview?.api?.close_warning());
} else {
  render();
  setNasMode("local");
  updateNas();
  refreshUpdateStatus();
}
