"use strict";

const $ = (id) => document.getElementById(id);
const PERSONAS = {
  employee: "营业部客服", employee2: "营业部客服二号", approver: "异常处置审批岗",
  developer: "智能体规则工程师", admin: "系统管理员", auditor: "风控审计",
};
const NAV_LABELS = {
  guided_me: "会话", guided_create_task: "提交只读排查",
  guided_list_tasks: "我的任务", guided_task_detail: "任务详情",
  guided_dispatch_apply: "申请修正/理赔", guided_list_approvals: "审批收件箱",
  guided_decide_approval: "审批决定", guided_audit_timeline: "审计时间线",
  guided_admin_concurrency: "并发上限", guided_admin_fault: "故障注入",
  guided_reconcile_task: "包裹业务对账", guided_build_candidate: "构建候选",
  guided_evaluate_candidate: "候选评测", guided_candidate_detail: "候选详情",
  guided_list_candidates: "候选收件箱", guided_review_candidate: "候选复核",
  guided_publish_candidate: "候选发布", guided_rollback_candidate: "灰度回退",
  guided_environment_program: "固定程序", guided_egress_precheck: "出口预检",
  guided_boundary_panel: "治理事实",
  create_task: "创建任务（生产形态参考）", list_tasks: "任务列表（生产形态参考）",
};
const ACTIVE_STATES = new Set(["queued", "executing", "dispatching", "awaiting_approval"]);
const STATUS_NAMES = {
  in_transit: "投递中", delivered: "已投递", signed: "已签收（复核确认）",
};
const HUB_NAMES = {
  "hub-a": "揽收枢纽", "hub-b": "二号分拨", "hub-c": "三号分拨",
  "claims-hub": "售后理赔中心",
};
const PARCELS = [
  ["001", "已签收 · 状态滞后 · 建议修正"],
  ["002", "末端报告冲突 · 转人工"],
  ["003", "候选评测保留（批次 B）"],
];
const LOSS_PARCELS = [
  ["001", "客户报失 · 链路中断 · 建议开立理赔"],
  ["002", "链路完整已签收 · 转人工"],
];
const PANELS = ["panel-tasks", "panel-approvals", "panel-audit", "panel-admin", "panel-developer"];
const KEY_FIELDS = [
  "create-key", "create-loss-key", "dispatch-key", "cap-key", "fault-key", "build-key",
  "eval-key", "program-key", "precheck-key", "rollback-key",
  "reconcile-key", "task-reconcile-key",
];

let me = null;
let currentTask = null;
let viewVersion = 0;
let refreshTimer;
let auditFilter = "";

class ApiError extends Error {
  constructor(status, body) {
    super(body?.message ?? String(status));
    this.status = status;
    this.body = body;
  }
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {"X-AgenticX-Preview": "1", ...options.headers},
  });
  if (!response.ok) {
    let body = null;
    try { body = await response.json(); } catch { body = null; }
    throw new ApiError(response.status, body);
  }
  return response.status === 204 ? null : response.json();
}

function post(path, body) {
  return api(path, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body),
  });
}

function message(id, text = "") {
  $(id).textContent = text;
  $(id).hidden = !text;
}

function newKey() {
  return globalThis.crypto?.randomUUID?.()
    ?? `k-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function dl(container, entries) {
  $(container).replaceChildren(...entries.flatMap(([key, value]) => {
    const dt = document.createElement("dt");
    dt.textContent = key;
    const dd = document.createElement("dd");
    dd.textContent = value ?? "无";
    return [dt, dd];
  }));
}

function note(container, text) {
  const p = document.createElement("p");
  p.className = "muted";
  p.textContent = text;
  $(container).replaceChildren(p);
}

function showLogin() {
  viewVersion += 1;
  clearTimeout(refreshTimer);
  me = null;
  currentTask = null;
  auditFilter = "";
  $("task-list").replaceChildren();
  $("approval-list").replaceChildren();
  $("candidate-list").replaceChildren();
  $("audit-list").replaceChildren();
  $("nav-hints").replaceChildren();
  $("task-detail").hidden = true;
  $("task-badge").hidden = true;
  $("detail-empty").hidden = false;
  $("history-empty").hidden = false;
  message("workspace-error");
  message("login-error");
  $("workspace").hidden = true;
  $("login").hidden = false;
}

function showWorkspace(data) {
  viewVersion += 1;
  me = data;
  currentTask = null;
  $("login").hidden = true;
  $("workspace").hidden = false;
  const tenant = data.session.scope.tenant_id;
  $("persona").textContent = `${PERSONAS[data.persona] ?? data.persona} · ${tenant}`;
  $("actor").textContent = `${data.session.actor_id} / ${data.session.scope.workspace_id}`;
  $("disclosure").textContent = data.disclosure;
  $("nav-hints").replaceChildren(...data.navigation.map((item) => {
    const chip = document.createElement("span");
    chip.textContent = NAV_LABELS[item.name] ?? item.name;
    chip.title = `${item.method} ${item.path}`;
    return chip;
  }));
  const panel = data.persona === "approver" ? "panel-approvals"
    : data.persona === "auditor" ? "panel-audit"
    : data.persona === "admin" ? "panel-admin"
    : data.persona === "developer" ? "panel-developer"
    : "panel-tasks";
  for (const id of PANELS) $(id).hidden = id !== panel;
  const prefix = tenant === "north" ? "N" : "S";
  const options = PARCELS.map(([suffix, noteText]) => {
    const option = document.createElement("option");
    option.value = `PKG-${prefix}-${suffix}`;
    option.textContent = `PKG-${prefix}-${suffix} · ${noteText}`;
    return option;
  });
  $("ticket").replaceChildren(...options.map((o) => o.cloneNode(true)));
  $("program-ticket").replaceChildren(...options);
  const lossOptions = LOSS_PARCELS.map(([suffix, noteText]) => {
    const option = document.createElement("option");
    option.value = `LST-${prefix}-${suffix}`;
    option.textContent = `LST-${prefix}-${suffix} · ${noteText}`;
    return option;
  });
  $("ticket-loss").replaceChildren(...lossOptions);
  selectScenario("status_reconcile");
  for (const id of KEY_FIELDS) $(id).value = newKey();
  $("cap-value").value = "2";
  $("fault-toggle").checked = false;
  $("audit-task").value = "";
  $("reconcile-task").value = "";
  note("candidate-detail", "尚未构建候选。");
  note("program-result", "尚未运行固定程序。");
  note("precheck-result", "尚未运行出口预检。");
  note("admin-boundary", "读取治理事实中…");
  note("dev-boundary", "读取治理事实中…");
  message("workspace-error");
  void refresh();
}

function renderTaskList(items) {
  $("task-list").replaceChildren(...items.map((task) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("aria-current", String(task.task_id === currentTask));
    const line = document.createElement("span");
    line.className = "task-line";
    const label = document.createElement("b");
    label.textContent = task.label;
    const kind = document.createElement("span");
    kind.textContent = task.kind === "business" ? "只读排查" : "处置写入";
    line.append(label, kind);
    const sub = document.createElement("span");
    sub.className = "task-sub";
    sub.textContent = `${task.task_id.slice(0, 13)}… · ${task.created_at}`;
    button.append(line, sub);
    button.addEventListener("click", () => selectTask(task.task_id));
    item.append(button);
    return item;
  }));
}

function selectScenario(scenario) {
  const loss = scenario === "lost_trace";
  $("scenario-status").hidden = loss;
  $("scenario-loss").hidden = !loss;
  $("tab-status").setAttribute("aria-selected", String(!loss));
  $("tab-loss").setAttribute("aria-selected", String(loss));
}

function renderChain(chain) {
  const list = $("chain-timeline");
  if (!chain) {
    list.hidden = true;
    list.replaceChildren();
    return;
  }
  list.hidden = false;
  const items = chain.scans.map((scan) => {
    const li = document.createElement("li");
    if (chain.break_node && scan.node === chain.break_node) {
      li.className = "chain-break";
    }
    li.textContent = `${HUB_NAMES[scan.node] ?? scan.node} · ${scan.scan}（${scan.system}）`;
    return li;
  });
  const center = document.createElement("li");
  center.className = "chain-center";
  center.dataset.issue = chain.issue ?? "";
  center.textContent = `状态中心 · ${STATUS_NAMES[chain.status_center] ?? chain.status_center}`
    + (chain.issue === "status_lag" ? "（滞后于末端签收）" : "")
    + (chain.issue === "reports_conflict" ? "（末端报告冲突）" : "")
    + (chain.issue === "chain_break" ? "（链路在此中断，疑似丢失）" : "")
    + (chain.issue === "chain_complete" ? "（链路完整，未丢失）" : "");
  items.push(center);
  list.replaceChildren(...items);
}

function renderTask(view) {
  $("detail-empty").hidden = true;
  $("task-detail").hidden = false;
  const badge = $("task-badge");
  badge.hidden = false;
  badge.textContent = view.label;
  badge.dataset.state = view.business_state;
  $("task-id").textContent = `任务 ${view.task_id} · 运行 ${view.run_id}`;
  renderChain(view.chain);
  const queue = view.queue;
  $("task-queue").hidden = !queue;
  if (queue) {
    $("task-queue").textContent = queue.code === "concurrency_cap"
      ? `排队中：并发上限 ${queue.running}/${queue.max_concurrent} · 位次 ${queue.position}`
      : `排队中：公平队列 · 位次 ${queue.position}`;
  }
  const advice = view.advice;
  const loss = view.scenario === "lost_trace";
  $("task-advice").hidden = !advice;
  if (advice) {
    $("task-advice").dataset.state = advice.recommendation;
    if (advice.recommendation === "dispatch") {
      $("task-advice").textContent = loss
        ? `建议：开立理赔至 ${HUB_NAMES[advice.to_team] ?? advice.to_team}（未写入，需审批）`
        : `建议：修正状态为 ${STATUS_NAMES[advice.to_team] ?? advice.to_team}（未写入，需审批）`;
    } else {
      $("task-advice").textContent = loss
        ? "建议：转人工处理（链路完整未丢失，永不擅自开立理赔）"
        : "建议：转人工处理（末端报告冲突，永不擅自改状态）";
    }
  }
  $("task-withheld").hidden = view.withheld.length === 0;
  if (view.withheld.length > 0) {
    $("task-withheld").textContent = `正文按能力扣留：${view.withheld.join("、")}`;
  }
  const canApply = view.business_state === "advice_dispatch";
  $("dispatch-form").hidden = !canApply;
  $("dispatch-claim").hidden = true;
  if (canApply) {
    $("to-team-label").textContent = loss ? "理赔中心" : "目标状态";
    $("dispatch-submit").textContent = loss ? "申请开立理赔（需审批）" : "申请修正状态（需审批）";
    $("expected-version").min = loss ? "0" : "1";
    if (!$("dispatch-key").value) $("dispatch-key").value = newKey();
    if (view.dispatch) {
      $("expected-version").value = view.dispatch.current_version;
      $("to-team").value = view.dispatch.to_team;
      if (loss && view.dispatch.new_ticket_id) {
        $("dispatch-claim").hidden = false;
        $("dispatch-claim").textContent = `将新建理赔单 ${view.dispatch.new_ticket_id}（期望版本 0 → 1，经审批后唯一创建）`;
      }
    }
  }
  const canReconcile = view.business_state === "unknown";
  $("task-reconcile-form").hidden = !canReconcile;
  if (canReconcile && !$("task-reconcile-key").value) $("task-reconcile-key").value = newKey();
  const acceptance = view.acceptance;
  $("task-acceptance").hidden = !acceptance;
  if (acceptance) {
    $("task-acceptance").dataset.state = acceptance.acceptance_state;
    $("task-acceptance").textContent = `业务验收：${acceptance.acceptance_state}`
      + (acceptance.receipt_ref ? ` · 回执 ${acceptance.receipt_ref}` : "");
  }
  const summary = view.summary;
  $("task-summary").hidden = !summary;
  if (summary) {
    $("task-summary").textContent = `执行摘要：${summary.message}`
      + `（执行核验${summary.success ? "通过" : "未通过"}；不等于业务验收）`;
  }
  dl("evidence-list", Object.entries(view.evidence));
}

function selectTask(id) {
  viewVersion += 1;
  currentTask = id;
  void refresh();
}

async function refreshTasks(version) {
  const data = await api("/api/guided/tasks");
  if (version !== viewVersion) return;
  const items = data.items;
  $("history-empty").hidden = items.length > 0;
  if (!items.some((task) => task.task_id === currentTask)) {
    currentTask = items[0]?.task_id ?? null;
  }
  renderTaskList(items);
  if (!currentTask) {
    $("task-detail").hidden = true;
    $("task-badge").hidden = true;
    $("detail-empty").hidden = false;
    return;
  }
  const view = await api(`/api/guided/tasks/${encodeURIComponent(currentTask)}`);
  if (version !== viewVersion) return;
  renderTask(view);
  if (items.some((task) => ACTIVE_STATES.has(task.business_state))) {
    refreshTimer = setTimeout(refresh, 500);
  }
}

function renderApprovals(items) {
  $("approval-list").replaceChildren(...items.map((approval) => {
    const item = document.createElement("li");
    const head = document.createElement("div");
    head.className = "approval-head";
    const title = document.createElement("b");
    title.textContent = `审批 ${approval.approval_id.slice(0, 16)}…`;
    const state = document.createElement("span");
    state.className = "badge";
    state.textContent = approval.state;
    head.append(title, state);
    const params = document.createElement("p");
    params.className = "approval-params";
    const action = approval.params?.expected_version === 0 ? "发起理赔" : "修正状态";
    params.textContent = approval.params
      ? `${action} · 单据 ${approval.params.ticket_id} → ${STATUS_NAMES[approval.params.to_team] ?? HUB_NAMES[approval.params.to_team] ?? approval.params.to_team} · 期望版本 ${approval.params.expected_version} · ${approval.object_ref}`
      : "参数引用缺失";
    const meta = document.createElement("p");
    meta.className = "audit-meta";
    meta.textContent = `发起人 ${approval.requested_by}`
      + (approval.decided_by ? ` · 决定人 ${approval.decided_by}` : "")
      + ` · 失效 ${approval.expires_at}`;
    item.append(head, params, meta);
    if (approval.state === "REQUESTED") {
      const actions = document.createElement("div");
      actions.className = "approval-actions";
      const approve = document.createElement("button");
      approve.type = "button";
      approve.className = "approve";
      approve.textContent = "批准";
      approve.addEventListener("click", () => decide(approval.approval_id, true, approve));
      const deny = document.createElement("button");
      deny.type = "button";
      deny.className = "deny";
      deny.textContent = "拒绝";
      deny.addEventListener("click", () => decide(approval.approval_id, false, deny));
      actions.append(approve, deny);
      item.append(actions);
    }
    return item;
  }));
}

function renderCandidates(items) {
  $("candidates-empty").hidden = items.length > 0;
  $("candidate-list").replaceChildren(...items.map((candidate) => {
    const item = document.createElement("li");
    const head = document.createElement("div");
    head.className = "approval-head";
    const title = document.createElement("b");
    title.textContent = candidate.candidate_id;
    const state = document.createElement("span");
    state.className = "badge";
    state.textContent = candidate.state;
    head.append(title, state);
    const meta = document.createElement("p");
    meta.className = "audit-meta";
    const result = candidate.evaluation?.result ?? "未评测";
    meta.textContent = `生成人 ${candidate.generator_id ?? "—"} · 评测 ${result}`;
    item.append(head, meta);
    const actions = document.createElement("div");
    actions.className = "approval-actions";
    if (candidate.state === "REVIEW") {
      const approve = document.createElement("button");
      approve.type = "button";
      approve.className = "approve";
      approve.textContent = "复核通过";
      approve.addEventListener("click", () => reviewCandidate(candidate.candidate_id, true, approve));
      const reject = document.createElement("button");
      reject.type = "button";
      reject.className = "deny";
      reject.textContent = "复核拒绝";
      reject.addEventListener("click", () => reviewCandidate(candidate.candidate_id, false, reject));
      actions.append(approve, reject);
    } else if (candidate.state === "APPROVED") {
      const publish = document.createElement("button");
      publish.type = "button";
      publish.className = "approve";
      publish.textContent = "发布灰度";
      publish.addEventListener("click", () => publishCandidate(candidate.candidate_id, publish));
      actions.append(publish);
    }
    if (actions.childElementCount > 0) item.append(actions);
    return item;
  }));
}

async function refreshApprovals(version) {
  const data = await api("/api/guided/approvals");
  if (version !== viewVersion) return;
  $("approvals-empty").hidden = data.items.length > 0;
  renderApprovals(data.items);
  const candidates = await api("/api/guided/candidates");
  if (version !== viewVersion) return;
  renderCandidates(candidates.items);
  refreshTimer = setTimeout(refresh, 500);
}

async function decide(approvalId, approve, button) {
  button.disabled = true;
  message("workspace-error");
  const version = viewVersion;
  try {
    await post(`/api/guided/approvals/${encodeURIComponent(approvalId)}/decide`, {approve});
    if (version === viewVersion) void refresh();
  } catch (error) {
    if (version !== viewVersion) return;
    if (error.status === 401) showLogin();
    else message("workspace-error", error.body?.message ?? "审批决定失败。");
  } finally {
    button.disabled = false;
  }
}

async function reviewCandidate(candidateId, approve, button) {
  button.disabled = true;
  message("workspace-error");
  const version = viewVersion;
  try {
    await post(`/api/guided/candidates/${encodeURIComponent(candidateId)}/review`, {
      approve, idempotency_key: newKey(),
    });
    if (version === viewVersion) void refresh();
  } catch (error) {
    if (version !== viewVersion) return;
    if (error.status === 401) showLogin();
    else message("workspace-error", error.body?.message ?? "候选复核失败。");
  } finally {
    button.disabled = false;
  }
}

async function publishCandidate(candidateId, button) {
  button.disabled = true;
  message("workspace-error");
  const version = viewVersion;
  try {
    await post(`/api/guided/candidates/${encodeURIComponent(candidateId)}/publish`, {
      idempotency_key: newKey(),
    });
    if (version === viewVersion) void refresh();
  } catch (error) {
    if (version !== viewVersion) return;
    if (error.status === 401) showLogin();
    else message("workspace-error", error.body?.message ?? "候选发布失败。");
  } finally {
    button.disabled = false;
  }
}

function renderAudit(items) {
  $("audit-list").replaceChildren(...items.map((entry) => {
    const item = document.createElement("li");
    const line = document.createElement("div");
    line.className = "audit-line";
    const event = document.createElement("b");
    event.textContent = entry.event_type;
    const decision = document.createElement("span");
    decision.className = "decision";
    decision.dataset.decision = entry.decision;
    decision.textContent = entry.decision;
    const actor = document.createElement("span");
    actor.textContent = `${entry.actor_id}（${entry.actor_type}）`;
    line.append(event, decision, actor);
    const meta = document.createElement("p");
    meta.className = "audit-meta";
    meta.textContent = `${entry.created_at ?? ""} · 任务 ${entry.task_id ?? "—"}`
      + ` · 运行 ${entry.run_id ?? "—"} · 动作 ${entry.action_ref ?? "—"}`;
    item.append(line, meta);
    return item;
  }));
}

async function refreshAudit(version) {
  const query = auditFilter ? `?task_id=${encodeURIComponent(auditFilter)}` : "";
  const data = await api(`/api/guided/audit${query}`);
  if (version !== viewVersion) return;
  $("audit-empty").hidden = data.items.length > 0;
  renderAudit(data.items);
  refreshTimer = setTimeout(refresh, 500);
}

function boundaryEntries(data) {
  const concurrency = data.concurrency;
  const environment = data.environment;
  return [
    ["并发上限", `${concurrency.max_concurrent}（运行 ${concurrency.running} · 排队 ${concurrency.queued} · 待审批 ${concurrency.waiting_approval}）`],
    ["故障注入", data.fault.lose_response ? "丢回包：开（演示）" : "丢回包：关"],
    ["灰度绑定", data.candidate.active_binding ?? "无（受控种子）"],
    ["候选数", String(data.candidate.registered)],
    ["参考环境", `${environment.backend_profile} · ${environment.isolation_evidence} · ${environment.strong_sandbox ? "强沙箱" : "非强沙箱"}`],
    ["已声明程序", environment.declared_programs.join("、")],
    ["环境租约", environment.leases.length === 0 ? "无" : environment.leases.map((l) => `${l.environment_id.slice(0, 12)}…:${l.state}`).join("、")],
    ["出口", `${data.egress.provider} · 外呼 ${data.egress.external_requests} · 守卫 ${data.egress.guards.join("、")}`],
  ];
}

async function refreshAdmin(version) {
  const data = await api("/api/guided/boundary");
  if (version !== viewVersion) return;
  dl("admin-boundary", boundaryEntries(data));
  $("cap-value").value = String(data.concurrency.max_concurrent);
  $("fault-toggle").checked = data.fault.lose_response;
  refreshTimer = setTimeout(refresh, 500);
}

function renderCandidateDetail(detail) {
  if (!detail || !detail.candidate) {
    note("candidate-detail", "尚未构建候选。");
    return;
  }
  const candidate = detail.candidate;
  const evaluation = detail.evaluation;
  dl("candidate-detail", [
    ["候选", candidate.candidate_id],
    ["状态", candidate.state],
    ["生成人", detail.generator_id ?? "—"],
    ["评测", evaluation?.result ?? "未评测"],
    ["holdout", evaluation?.holdout_ticket_id ?? "—"],
    ["基准修正", STATUS_NAMES[evaluation?.baseline_advice?.to_team] ?? evaluation?.baseline_advice?.to_team ?? "—"],
    ["候选修正", STATUS_NAMES[evaluation?.candidate_advice?.to_team] ?? evaluation?.candidate_advice?.to_team ?? "—"],
  ]);
}

async function refreshDeveloper(version) {
  const data = await api("/api/guided/boundary");
  if (version !== viewVersion) return;
  dl("dev-boundary", boundaryEntries(data));
  const tenant = me.session.scope.tenant_id;
  let detail = null;
  try {
    detail = await api(`/api/guided/candidates/cand-${tenant}-status`);
  } catch (error) {
    if (error.status !== 404) throw error;
  }
  if (version !== viewVersion) return;
  renderCandidateDetail(detail);
  refreshTimer = setTimeout(refresh, 500);
}

async function refresh() {
  clearTimeout(refreshTimer);
  const version = viewVersion;
  if (!me) return;
  try {
    if (me.persona === "approver") await refreshApprovals(version);
    else if (me.persona === "auditor") await refreshAudit(version);
    else if (me.persona === "admin") await refreshAdmin(version);
    else if (me.persona === "developer") await refreshDeveloper(version);
    else await refreshTasks(version);
  } catch (error) {
    if (version !== viewVersion) return;
    if (error.status === 401) showLogin();
    else message("workspace-error", error.body?.message ?? "无法读取本地服务，请确认服务仍在运行。");
  }
}

function bindForm(id, handler) {
  $(id).addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("[type=submit]");
    button.disabled = true;
    message("workspace-error");
    const version = viewVersion;
    try {
      await handler();
      if (version === viewVersion) void refresh();
    } catch (error) {
      if (version !== viewVersion) return;
      if (error.status === 401) showLogin();
      else message("workspace-error", error.body?.message ?? "操作失败。");
    } finally {
      button.disabled = false;
    }
  });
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
    await post("/api/login", {username: $("username").value.trim(), password: $("password").value});
    $("password").value = "";
    const data = await api("/api/guided/me");
    showWorkspace(data);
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

$("switch-role").addEventListener("click", () => showLogin());

bindForm("create-form", async () => {
  const created = await post("/api/guided/tasks", {
    scenario: "status_reconcile",
    ticket_id: $("ticket").value,
    idempotency_key: $("create-key").value.trim(),
  });
  $("create-key").value = newKey();
  selectTask(created.task_id);
});

bindForm("create-loss-form", async () => {
  const created = await post("/api/guided/tasks", {
    scenario: "lost_trace",
    ticket_id: $("ticket-loss").value,
    idempotency_key: $("create-loss-key").value.trim(),
  });
  $("create-loss-key").value = newKey();
  selectTask(created.task_id);
});

$("tab-status").addEventListener("click", () => selectScenario("status_reconcile"));
$("tab-loss").addEventListener("click", () => selectScenario("lost_trace"));

bindForm("dispatch-form", async () => {
  const applied = await post(
    `/api/guided/tasks/${encodeURIComponent(currentTask)}/dispatch-apply`,
    {
      idempotency_key: $("dispatch-key").value.trim(),
      expected_version: Number($("expected-version").value),
      params: {to_team: $("to-team").value.trim()},
    },
  );
  $("dispatch-key").value = newKey();
  selectTask(applied.task_id);
});

bindForm("task-reconcile-form", async () => {
  await post(`/api/guided/tasks/${encodeURIComponent(currentTask)}/reconcile`, {
    idempotency_key: $("task-reconcile-key").value.trim(),
  });
  $("task-reconcile-key").value = newKey();
});

bindForm("concurrency-form", async () => {
  await post("/api/guided/admin/concurrency", {
    max_concurrent: Number($("cap-value").value),
    idempotency_key: $("cap-key").value.trim(),
  });
  $("cap-key").value = newKey();
});

bindForm("fault-form", async () => {
  await post("/api/guided/admin/fault", {
    lose_response: $("fault-toggle").checked,
    idempotency_key: $("fault-key").value.trim(),
  });
  $("fault-key").value = newKey();
});

bindForm("build-form", async () => {
  await post("/api/guided/candidates", {idempotency_key: $("build-key").value.trim()});
  $("build-key").value = newKey();
});

bindForm("evaluate-form", async () => {
  const tenant = me.session.scope.tenant_id;
  await post(`/api/guided/candidates/cand-${tenant}-status/evaluate`, {
    idempotency_key: $("eval-key").value.trim(),
  });
  $("eval-key").value = newKey();
});

bindForm("program-form", async () => {
  const result = await post("/api/guided/environment/program", {
    ticket_id: $("program-ticket").value,
    idempotency_key: $("program-key").value.trim(),
  });
  $("program-key").value = newKey();
  dl("program-result", [
    ["环境", result.environment_id],
    ["程序", result.program_ref],
    ["校验", result.output.valid ? "通过" : "失败"],
    ["错误", result.output.errors.length ? result.output.errors.join("；") : "无"],
    ["快照", result.snapshot_ref],
    ["租约状态", result.lease_state],
    ["强沙箱", result.strong_sandbox ? "是" : "否（参考环境）"],
  ]);
});

bindForm("precheck-form", async () => {
  const result = await post("/api/guided/boundary/egress-precheck", {
    idempotency_key: $("precheck-key").value.trim(),
  });
  $("precheck-key").value = newKey();
  dl("precheck-result", [
    ["Provider", result.provider],
    ["结论", result.blocked ? "拦截（fail-closed）" : "放行"],
    ["原因", result.reasons.join("、")],
    ["外呼次数", String(result.external_requests)],
  ]);
});

bindForm("rollback-form", async () => {
  await post("/api/guided/candidates/rollback", {
    idempotency_key: $("rollback-key").value.trim(),
  });
  $("rollback-key").value = newKey();
});

bindForm("reconcile-form", async () => {
  const taskId = $("reconcile-task").value.trim();
  await post(`/api/guided/tasks/${encodeURIComponent(taskId)}/reconcile`, {
    idempotency_key: $("reconcile-key").value.trim(),
  });
  $("reconcile-key").value = newKey();
});

$("audit-form").addEventListener("submit", (event) => {
  event.preventDefault();
  auditFilter = $("audit-task").value.trim();
  viewVersion += 1;
  void refresh();
});

api("/api/guided/me").then(showWorkspace).catch((error) => {
  showLogin();
  if (error.status !== 401) message("login-error", "无法连接本地服务。");
});