const $ = (id) => document.getElementById(id);
let files = [], selected = null, selectionVersion = 0, category = "files", loadVersion = 0;
let modelViewer = null, modelAbort = null, modelJob = null;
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
const sizeText = (size) => size >= 1073741824 ? `${(size / 1073741824).toFixed(2)} GB` : size >= 1048576 ? `${(size / 1048576).toFixed(1)} MB` : `${Math.ceil(size / 1024)} KB`;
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
  const query = $("query").value;
  const filtered = files.filter((file) => matches(file.name, query));
  const sort = $("sort").value;
  filtered.sort((a, b) => sort === "modified" ? b.modified - a.modified : sort === "size" ? b.size - a.size : a.name.localeCompare(b.name, "zh-CN", {numeric: true}) || a.folder.localeCompare(b.folder, "zh-CN"));
  $("count").textContent = query.trim() ? `找到 ${filtered.length} 个文件 · 共 ${files.length} 个` : `全部 ${files.length} 个文件`;
  $("clear").hidden = !query;
  $("empty").hidden = filtered.length > 0 || !files.length;
  const fragment = document.createDocumentFragment();
  for (const file of filtered) {
    const row = document.createElement("div");
    row.className = "file-row" + (selected?.id === file.id ? " selected" : "");
    const preview = document.createElement("button");
    preview.type = "button";
    preview.className = "file-select";
    preview.setAttribute("aria-pressed", String(selected?.id === file.id));
    const badge = text("span", (file.extension || "文件").replace(/^\./, "").slice(0, 5).toUpperCase(), "pdf-badge");
    if (category === "models") {
      badge.classList.add("model-badge");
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
    body.append(name, text("span", file.folder === "." ? "根目录" : file.folder, "file-folder"), text("span", `${sizeText(file.size)}   ·   ${dateText(file.modified)}`, "file-meta"));
    preview.title = file.name + "\n" + file.folder;
    preview.append(badge, body);
    preview.addEventListener("click", () => selectFile(file));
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
  $("results").replaceChildren(fragment);
  icons();
}
function closePreview() {
  selectionVersion++;
  clearModel();
  selected = null;
  $("reader-empty").hidden = false;
  $("reader-content").hidden = true;
  $("pdf-frame").src = "about:blank";
  $("preview-image").removeAttribute("src");
  render();
}
async function selectFile(file) {
  const version = ++selectionVersion;
  clearModel();
  selected = file;
  $("reader-empty").hidden = true;
  $("reader-content").hidden = false;
  $("selected-name").textContent = file.name;
  $("selected-folder").textContent = file.folder === "." ? "根目录" : file.folder;
  $("pdf-error").hidden = true;
  $("model-error").hidden = true;
  $("pdf-frame").src = "about:blank";
  $("pdf-frame").hidden = true;
  $("image-preview").hidden = true;
  $("preview-image").removeAttribute("src");
  $("file-details").hidden = true;
  render();
  const extension = file.extension || "";
  const isImage = [".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"].includes(extension);
  if ([".3dm", ".stp", ".step"].includes(extension)) {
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
  $("load-status").hidden = false;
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
  $("count").textContent = "正在读取文件列表…";
  load();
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
$("tab-models").addEventListener("click", () => switchCategory("models"));
$("open-folder").addEventListener("click", async () => {
  if (!selected || !window.pywebview?.api) return;
  const result = await window.pywebview.api.open_folder(selected.id);
  if (!result.ok) { $("notice").textContent = result.error; $("notice").hidden = false; }
});
$("preview-image").addEventListener("error", () => {
  if (!$("image-preview").hidden) { $("pdf-error").textContent = "无法读取图片，请检查文件或刷新列表。"; $("pdf-error").hidden = false; }
});
$("query").addEventListener("input", render);
$("sort").addEventListener("change", render);
$("clear").addEventListener("click", () => { $("query").value = ""; render(); $("query").focus(); });
$("refresh").addEventListener("click", () => load(true));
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
window.addEventListener("pywebviewready", () => refreshUpdateStatus());
$("close-pdf").addEventListener("click", closePreview);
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
load();
updateNas();
setInterval(updateNas, 10000);
