"use strict";

const $ = (id) => document.getElementById(id);
const states = {QUEUED: "排队中", RUNNING: "运行中", SUCCEEDED: "执行完成", FAILED: "执行失败"};
const labels = {north: "北区租户", south: "南区租户"};
const tools = {demo_read_orders: "读取本租户订单", demo_read_payments: "读取本租户收款"};
const currency = new Intl.NumberFormat("zh-CN", {style: "currency", currency: "CNY"});
let currentRun = null;
let viewVersion = 0;
let refreshTimer;

class ApiError extends Error {
  constructor(status) {
    super(String(status));
    this.status = status;
  }
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {"X-AgenticX-Preview": "1", ...options.headers},
  });
  if (!response.ok) throw new ApiError(response.status);
  return response.status === 204 ? null : response.json();
}

function message(id, text = "") {
  $(id).textContent = text;
  $(id).hidden = !text;
}

function showLogin() {
  viewVersion += 1;
  clearTimeout(refreshTimer);
  currentRun = null;
  $("run-list").replaceChildren();
  $("events").replaceChildren();
  $("detail").hidden = true;
  $("run-status").hidden = true;
  $("detail-empty").hidden = false;
  $("history-empty").hidden = false;
  for (const id of ["tenant", "actor", "run-id", "ordered", "paid", "variance"]) {
    $(id).textContent = "";
  }
  for (const id of ["acceptance", "usage", "exceptions", "workspace-error"]) message(id);
  $("workspace").hidden = true;
  $("login").hidden = false;
}

function showWorkspace(session) {
  viewVersion += 1;
  $("login").hidden = true;
  $("workspace").hidden = false;
  $("tenant").textContent = labels[session.scope.tenant_id];
  $("actor").textContent = `${session.actor_id} / ${session.scope.workspace_id}`;
  void refresh();
}

function showRuns(runs) {
  $("history-empty").hidden = runs.length > 0;
  $("run-list").replaceChildren(...runs.map((run) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = `${run.id.slice(0, 8)} · ${states[run.status]}`;
    button.setAttribute("aria-current", String(run.id === currentRun));
    button.addEventListener("click", () => selectRun(run.id));
    item.append(button);
    return item;
  }));
}

function showRun(run) {
  $("detail-empty").hidden = true;
  $("detail").hidden = false;
  message("run-status", states[run.status]);
  $("run-id").textContent = `运行 ID：${run.id}`;
  $("events").replaceChildren(...run.events.map((event) => {
    const item = document.createElement("li");
    item.textContent = `${tools[event.tool] ?? event.tool} · ${event.ok ? "成功" : "失败"}`;
    return item;
  }));
  const report = run.result?.report;
  $("metrics").hidden = !report;
  if (report) {
    $("ordered").textContent = currency.format(report.orders_total_cents / 100);
    $("paid").textContent = currency.format(report.payments_total_cents / 100);
    $("variance").textContent = currency.format(report.variance_cents / 100);
  }
  message("exceptions", report ? `核对 ${report.order_count} 笔订单 · 差异订单：${report.exception_ids.join("、") || "无"}` : "");
  const acceptance = run.result?.acceptance;
  $("acceptance").dataset.state = acceptance ?? "";
  message("acceptance", acceptance ? (acceptance === "VERIFIED" ? "演示验收通过：与预设对账结果一致。" : "未验收：结果和预设对账证据不一致。") : "");
  message("usage", run.result ? `离线模型调用 ${run.result.model_calls} 次 · 无云端用量` : "");
  message("workspace-error", run.error ? "运行失败，请重试或查看本机服务日志。" : "");
}

function selectRun(id) {
  viewVersion += 1;
  currentRun = id;
  $("detail").hidden = true;
  $("run-status").hidden = true;
  $("detail-empty").hidden = false;
  void refresh();
}

async function refresh() {
  clearTimeout(refreshTimer);
  const version = viewVersion;
  try {
    const data = await api("/api/runs");
    if (version !== viewVersion) return;
    $("scenario-text").textContent = data.scenario;
    if (!data.runs.some((run) => run.id === currentRun)) {
      currentRun = data.runs[0]?.id ?? null;
    }
    showRuns(data.runs);
    if (!currentRun) return;
    const run = await api(`/api/runs/${encodeURIComponent(currentRun)}`);
    if (version !== viewVersion) return;
    showRun(run);
    if (data.runs.some((item) => ["QUEUED", "RUNNING"].includes(item.status))) {
      refreshTimer = setTimeout(refresh, 500);
    }
  } catch (error) {
    if (version !== viewVersion) return;
    if (error.status === 401) showLogin();
    else message("workspace-error", "无法读取任务，请确认本地服务仍在运行。");
  }
}

for (const button of document.querySelectorAll("[data-account]")) {
  button.addEventListener("click", () => {
    $("username").value = button.dataset.account;
    $("password").value = "demo-only";
    $("login-form").querySelector("[type=submit]").focus();
  });
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("[type=submit]");
  button.disabled = true;
  message("login-error");
  try {
    const session = await api("/api/login", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({username: $("username").value.trim(), password: $("password").value}),
    });
    $("password").value = "";
    showWorkspace(session);
  } catch (error) {
    message("login-error", error.status === 401 ? "演示账号或密码不正确。" : "无法登录本地服务。");
  } finally {
    button.disabled = false;
  }
});

$("logout").addEventListener("click", async () => {
  try {
    await api("/api/logout", {method: "POST"});
    showLogin();
  } catch {
    message("workspace-error", "退出失败，请确认本地服务仍在运行。");
  }
});

$("submit-run").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const version = viewVersion;
  button.disabled = true;
  message("workspace-error");
  try {
    const run = await api("/api/runs", {method: "POST"});
    if (version === viewVersion) selectRun(run.id);
  } catch (error) {
    if (version !== viewVersion) return;
    if (error.status === 401) showLogin();
    else message("workspace-error", error.status === 429 ? "队列已满，请稍后再试。" : "提交任务失败。");
  } finally {
    button.disabled = false;
  }
});

api("/api/me").then(showWorkspace).catch((error) => {
  showLogin();
  if (error.status !== 401) message("login-error", "无法连接本地服务。");
});
