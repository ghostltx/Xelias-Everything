import {getDocument, GlobalWorkerOptions} from "/pdf.mjs";
GlobalWorkerOptions.workerSrc = "/pdf.worker.mjs";
const $ = id => document.getElementById(id);
const params = new URLSearchParams(location.search);
const file = params.get("file");
let pdf, scale = 1, fit = true, generation = 0, observer;
const pageDimensions = new Map();

function updateControls() {
  $("pages").textContent = `共 ${pdf.numPages} 页`;
  $("zoom").textContent = `${Math.round(scale * 100)}%`;
  $("out").disabled = scale <= .02;
  $("in").disabled = scale >= 4;
  $("fit").disabled = false;
}

async function draw(container, version) {
  if (container.dataset.loading || container.dataset.rendered === String(version)) return;
  container.dataset.loading = String(version);
  try {
    const number = Number(container.dataset.page);
    const page = await pdf.getPage(number);
    if (version !== generation || !container.isConnected) return;
    const base = page.getViewport({scale:1});
    pageDimensions.set(number, {width:base.width, height:base.height});
    const viewport = page.getViewport({scale});
    container.style.width = `${viewport.width}px`;
    container.style.height = `${viewport.height}px`;
    const ratio = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(12000000 / (viewport.width * viewport.height)));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.floor(viewport.width * ratio));
    canvas.height = Math.max(1, Math.floor(viewport.height * ratio));
    canvas.style.width = `${viewport.width}px`;
    canvas.style.height = `${viewport.height}px`;
    canvas.setAttribute("aria-label", `第 ${number} 页，共 ${pdf.numPages} 页`);
    await page.render({canvasContext:canvas.getContext("2d"), viewport, transform:ratio === 1 ? null : [ratio,0,0,ratio,0,0]}).promise;
    if (version !== generation || !container.isConnected) return;
    container.querySelector("canvas")?.remove();
    container.prepend(canvas);
    container.dataset.rendered = String(version);
  } catch (error) {
    if (version === generation) {
      container.querySelector(".number").textContent = `第 ${container.dataset.page} 页读取失败`;
    }
  } finally {
    delete container.dataset.loading;
    if (container.isConnected && version !== generation) draw(container, generation);
  }
}

async function layout() {
  if (!pdf) return;
  const version = ++generation;
  const page = await pdf.getPage(1);
  if (version !== generation) return;
  const base = page.getViewport({scale:1});
  pageDimensions.set(1, {width:base.width, height:base.height});
  if (fit) scale = Math.min(4, Math.max(.01, ($("viewport").clientWidth - 38) / base.width));
  observer?.disconnect();
  const fragment = document.createDocumentFragment();
  for (let i = 1; i <= pdf.numPages; i++) {
    const size = pageDimensions.get(i) || base;
    const container = document.createElement("section");
    container.className = "page";
    container.dataset.page = i;
    container.style.width = `${size.width * scale}px`;
    container.style.height = `${size.height * scale}px`;
    const number = document.createElement("span");
    number.className = "number";
    number.textContent = `${i} / ${pdf.numPages}`;
    container.append(number);
    fragment.append(container);
  }
  $("pages-list").replaceChildren(fragment);
  observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (entry.isIntersecting) draw(entry.target, version);
      else {
        entry.target.querySelector("canvas")?.remove();
        delete entry.target.dataset.rendered;
      }
    }
  }, {root:$("viewport"), rootMargin:"800px 0px"});
  for (const element of $("pages-list").children) observer.observe(element);
  $("status").hidden = true;
  updateControls();
}
$("in").onclick = () => { fit = false; scale = Math.min(4, scale * 1.25); layout(); };
$("out").onclick = () => { fit = false; scale = Math.max(.02, scale / 1.25); layout(); };
$("fit").onclick = () => { fit = true; layout(); };
let resize;
window.addEventListener("resize", () => { clearTimeout(resize); resize = setTimeout(() => { if (fit) layout(); }, 150); });
window.lucide?.createIcons();
try {
  if (!/^[a-f0-9]{32}$/.test(file || "")) throw new Error("文件标识无效");
  document.title = params.get("name") || "PDF 阅读器";
  pdf = await getDocument({url:`/api/content/${file}`, isEvalSupported:false, useSystemFonts:true}).promise;
  await layout();
} catch (error) {
  $("status").textContent = `无法读取 PDF：${error.message}。请检查磁盘连接，或刷新文件列表。`;
}
