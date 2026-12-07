// Ordinary visits stay static. The GPU job starts after the visitor confirms a model.
const query = new URLSearchParams(window.location.search);
if (["run", "sample", "view", "mode", "token", "layer", "head", "neuron", "track", "metric"].some(key => query.has(key))) {
  window.location.replace(new URL(`./explorer${window.location.search}${window.location.hash}`, window.location.href));
}

const root = new URL("./", window.location.href);
const statusBox = document.getElementById("launch-status");
const title = document.getElementById("launch-title");
const message = document.getElementById("launch-message");
const cancel = document.getElementById("launch-cancel");
const links = [...document.querySelectorAll('a[href="./try"]')];
const form = document.getElementById("launch-model-form");
const modelSelect = document.getElementById("launch-model");
let pending;
let destination;
const labels = {
  checking: "正在检查可用的后端服务…",
  submitting: "正在向九鼎平台提交后端任务…",
  starting: "正在启动 GPU 后端并建立连接…",
  waiting: "正在等待 GPU 资源、镜像和后端服务…",
  stopping: "旧后端正在释放，稍后会准备新的服务…",
  idle: "正在准备按需启动后端…",
  offline: "正在恢复后端连接…",
};

function setBusy(busy) {
  statusBox.classList.toggle("is-loading", busy);
  for (const link of links) {
    link.setAttribute("aria-busy", String(busy));
    if (busy) link.setAttribute("aria-disabled", "true");
    else link.removeAttribute("aria-disabled");
  }
  cancel.hidden = !busy;
  for (const control of form.elements) control.disabled = busy;
}

async function request(path, signal, method = "GET", body) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal.addEventListener("abort", abort, { once: true });
  if (signal.aborted) controller.abort();
  const timer = setTimeout(abort, 20_000);
  try {
    const response = await fetch(new URL(`api/${path}`, root), {
      method, signal: controller.signal, cache: "no-store", credentials: "same-origin",
      ...(body && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => null);
      throw new Error(typeof error?.detail === "string" ? error.detail : `请求失败（HTTP ${response.status}）`);
    }
    if (!response.headers.get("content-type")?.includes("application/json")) {
      throw new Error("部署接口不可用，请确认已更新前端网关。");
    }
    return await response.json();
  } finally {
    clearTimeout(timer);
    signal.removeEventListener("abort", abort);
  }
}

function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    const abort = () => { clearTimeout(timer); reject(new DOMException("Cancelled", "AbortError")); };
    const timer = setTimeout(() => { signal.removeEventListener("abort", abort); resolve(); }, ms);
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) abort();
  });
}

async function launch(model) {
  if (pending) { statusBox.scrollIntoView({ block: "nearest", behavior: "smooth" }); return; }
  const controller = new AbortController();
  pending = controller;
  const signal = controller.signal;
  statusBox.hidden = false;
  statusBox.classList.remove("has-error");
  title.textContent = "正在准备 Explorer";
  message.textContent = "正在检查并启动后端，请稍候…";
  setBusy(true);
  statusBox.scrollIntoView({ block: "nearest", behavior: "smooth" });
  try {
    let status = await request("deployment/start", signal, "POST");
    const deadline = Date.now() + 35 * 60_000;
    let nextStart = Date.now() + 10_000;
    while (!status.backendHealthy) {
      if (signal.aborted) return;
      if (status.phase === "error") throw new Error(status.message || "后端启动失败，请稍后重试。");
      if (Date.now() >= deadline) throw new Error("后端仍未就绪，请检查平台排队情况后再次尝试。");
      message.textContent = labels[status.phase] || "正在等待后端就绪…";
      await wait(2000, signal);
      try { status = await request("deployment", signal); }
      catch (error) {
        if (signal.aborted) throw error;
        message.textContent = "连接暂时中断，正在继续检查同一个后端任务…";
        continue; // Never repeat a submit because a polling request was lost.
      }
      if (["idle", "offline"].includes(status.phase) && !status.backendHealthy && Date.now() >= nextStart) {
        status = await request("deployment/start", signal, "POST");
        nextStart = Date.now() + 10_000;
      }
    }
    if (signal.aborted) return;
    title.textContent = "正在加载模型";
    message.textContent = `${model} 正在载入 GPU。加载完成后将自动进入对话。`;
    const { id } = await request("model-warmup", signal, "POST", { model });
    const modelDeadline = Date.now() + 15 * 60_000;
    while (true) {
      const loaded = await request(`model-warmup/${encodeURIComponent(id)}`, signal);
      if (loaded.phase === "ready" && loaded.model === model) break;
      if (loaded.phase === "error") throw new Error(loaded.message || "模型加载失败。");
      if (Date.now() >= modelDeadline) throw new Error("模型加载超时，请查看后端状态。");
      await wait(2000, signal);
    }
    if (signal.aborted) return;
    title.textContent = "模型已就绪";
    message.textContent = "正在进入对话…";
    const url = new URL(destination);
    url.searchParams.set("model", model);
    window.location.assign(url);
  } catch (error) {
    if (signal.aborted) return;
    statusBox.classList.add("has-error");
    title.textContent = "暂时无法进入 Explorer";
    message.textContent = `${error.message || "连接失败"} 可以重新选择模型或重试。`;
  } finally {
    if (pending === controller) { pending = undefined; setBusy(false); }
  }
}

async function chooseModel(link) {
  statusBox.hidden = false;
  statusBox.scrollIntoView({ block: "nearest", behavior: "smooth" });
  if (pending) return;
  const controller = new AbortController();
  pending = controller;
  destination = link.href;
  statusBox.classList.remove("has-error");
  title.textContent = "选择对话模型";
  message.textContent = "正在获取可用模型…";
  form.hidden = true;
  setBusy(true);
  try {
    const { models } = await request("prompt/options", controller.signal);
    if (!Array.isArray(models) || !models.length || models.some(model => typeof model !== "string")) {
      throw new Error("当前没有可用模型。");
    }
    modelSelect.replaceChildren(...models.map(model => new Option(model, model)));
    form.hidden = false;
    message.textContent = "选择模型后开始加载。进入对话后也可以更换模型。";
  } catch (error) {
    if (!controller.signal.aborted) {
      statusBox.classList.add("has-error");
      message.textContent = `${error.message} 点击“立即试用”可重试。`;
    }
  } finally {
    pending = undefined;
    setBusy(false);
    if (!form.hidden) modelSelect.focus();
  }
}

for (const link of links) link.addEventListener("click", (event) => {
  event.preventDefault();
  void chooseModel(link);
});
form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (modelSelect.value) void launch(modelSelect.value);
});
cancel.addEventListener("click", () => {
  pending?.abort();
  title.textContent = "已取消等待";
  message.textContent = "不会跳转页面；已提交的后端任务不会被取消，将按空闲策略自动释放。";
  setBusy(false);
});
window.addEventListener("pagehide", () => pending?.abort());
