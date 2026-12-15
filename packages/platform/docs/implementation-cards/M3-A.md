# M3-A Implementation Card — Infrastructure-Independent Parts (PARTIAL)

Batch: M3-A · Status: **PARTIAL — infra-independent gateway control points +
T09 reference business targets + T01/T02/T03 tool registries complete; real
HTTP server / DB / IdP / mTLS / network-isolation integration DEFERRED to user
provisioning** · Date: 2026-12-15
Owner: Coding Agent · Reviewer: zhansheng.lzs (pending)
Authority: Plan M3-A (T01/T02/T03/T06/T08/T09/T10a + SEC02/SEC03/SEC04 first
control points); frozen M0-B `GatewayInvocationGrant`, M0-D `DataEnvelope` /
`ModelBinding` / `EgressBinding` / `ConnectionBinding` / `ConnectionAuthProfile` /
`ToolDefinition` / `T09BusinessOperationAPI` / `DomainOperationPort` /
`NoSendProof` contracts; security spec §6/§7 (current-epoch re-verification,
fail-closed audit, output_blocked never rewrites committed business success).
Depends on M0 (52b6901) + M1 (dbb7742) + partial-M2 (04a6ec2) + partial-M4-A
(7b48ae5) + partial-M5-A (50c5e53, shared MemoryStore/ScopedRepository,
Reservation/Audit/Outbox repositories).

> Scope honored: the user asked to do the M3-A parts that do NOT depend on
> infrastructure now — the HTTP authorization control points, external identity
> mapping, action-intent admission, the T09 contract test targets and the
> tool/plugin/connection registries — and to defer real DB/IdP/HTTP-server/network
> integration until ready. **No dependency was installed; no `pyproject.toml` /
> `package.json` was modified; Core was not touched.** M3-A adds **no new
> contract schema**: every control point reuses the frozen M0-B/M0-D contracts
> (the same reuse pattern as M4-A state tables and M5-A U04 Reservation). The
> full M3-A/M3-B exit gate (real HTTP gateway, mTLS/workload-identity sender
> proof, production sandbox network isolation T10b, real source-ACL/IdP
> enforcement) is NOT met by this partial delivery.

## Delivered

### 1. Shared revocation epoch authority (`gateway/epoch.py`)
`RevocationAuthority` is the single per-scope monotonic epoch + hard-deny switch
read by SEC02/SEC03/SEC04 and the T10a Grant verifier. A revocation bumps the
epoch so every envelope/binding/grant pinned to an older epoch fails closed at
its next use; a hard deny stops the scope outright. A pinned platform epoch alone
never proves current authorization — `is_current` re-checks at every action.

### 2. SEC02/SEC03/SEC04 first control points (fail-closed)
- **SEC02 `DataBoundaryGuard` (`data_boundary.py`)** runs BEFORE restricted
  content enters a model or any processing path. Unknown classification is
  rejected (never default-public); purpose/processing must be in the envelope
  allowlists; source-ACL evidence must be fresh; the pinned `revocation_epoch`
  must equal the CURRENT authority epoch; model-derived content that lost
  provenance is rejected; a failed security audit rejects the action. `derive`
  conservatively inherits the strictest parent classification and the
  intersection of allowed purposes/processing — rewriting/summarization never
  lowers the label.
- **SEC03 `ModelGateway` (`model_gateway.py`)** is the only model dispatch path.
  It runs SEC02 on the input envelope first, then enforces the ModelBinding
  classification/purpose matrix (content outside it is denied BEFORE it enters,
  never sent-then-filtered), a committed reservation + producer attribution,
  declared capabilities (missing ⇒ `capability_reject`, no silent downgrade),
  the current binding epoch and a fail-closed audit.
- **SEC04 `EgressGuard` (`egress_guard.py`)** is the only output send path.
  Workers/untrusted code never send directly (`direct_send_allowed` false);
  destination must be allowlisted, classification releasable, the envelope must
  permit the binding, content must be verified before release
  (verify-then-release, never stream-first-DLP-last), the current epoch is
  re-verified and a failed audit blocks release. `output_blocked` never rewrites
  a committed business success (security spec §7).

### 3. T10a gateway-side Grant (`gateway/grant.py`)
`GrantAuthority` issues/verifies the frozen M0-B `GatewayInvocationGrant`
(tool-gateway audience only). The issued record validates against the
single-authority M0-B schema. Verification re-checks sender_binding (string ref,
metadata only — no wire token/bearer field), current revocation epoch, recovery
generation, environment generation, expiry, cross-scope, cross-audience, the
tool/binding allowlists and replay (a `jti` is consumed once). Request-body
tenant/actor/tool claims are never trusted — only the pinned grant values are.
This is the gateway-side grant/sender/revocation contract, NOT a production
sandbox network-isolation proof (M3-B/T10b).

### 4. T06 ToolGateway + T08 external identity (`tool_gateway.py`,
`external_identity.py`)
- **T06 `ToolGateway`**: the final monotonic Guard — a DENY can never be loosened
  by AUTO/auto_approve/a plugin hook/user phrasing; missing identity/scope or a
  failed audit fails closed (including sensitive reads); an unknown-effect tool
  is never treated as read (⇒ REQUIRE_APPROVAL unless a valid approval exists);
  REQUIRE_APPROVAL ⇒ ALLOW only with a valid approval. Per-key rate limits and
  output budgets are enforced (`RateLimited` / `OutputBudgetExceeded`).
- **T08 `ExternalIdentityEnforcer`**: a shared service credential never widens a
  low-privilege employee's read — `admin_fallback` is structurally forbidden,
  unknown source ACL / unverifiable delegation / unprovable proxy filtering is
  rejected, the action must be whitelisted, the requested resource scope cannot
  widen beyond the allowed scope, purpose must be allowed, and authorization
  evidence freshness is re-checked at every dispatch.

### 5. T09 reference business targets + OperationLedger (`business/`)
Three real test business systems, not a returns-200 demo:
- `ReadOnlyQueryTarget` — internal read-only ticket lookup (no ledger effect).
- `IdempotentWriteTarget` — approval-required idempotent create; the version
  check runs INSIDE the effect closure so a safe same-key/same-payload replay
  returns the existing receipt before any version check (no spurious conflict).
- `UncertainWriteTarget` — a write that commits but may lose its response
  (UNKNOWN ⇒ reconcile, never auto-replay).
`OperationLedger`: business state + receipt commit in the SAME business
transaction (a separate domain from the platform tx — never claimed atomic
across). Same operation_id + same payload is idempotent; same key + different
payload ⇒ `idempotency_conflict`. A compensation is a NEW operation_id linked to
the original, re-validating after_versions/current state so it never overwrites a
later legitimate change (`compensation_conflict`); irreversible ⇒
`irreversible_side_effect`. **F4**: a receipt past its trusted window
(`receipt_expired`) or a late callback (`late_callback_rejected`) never
re-effects; a lookup miss is NOT proof of non-commit (`operation_unknown`).

### 6. T01/T02/T03 tool registries (`tools/registry.py`)
- **T01 `PluginRegistry`**: immutable content pinned by digest; declared-digest
  mismatch or same-version-new-content ⇒ `tamper_detected`; unknown version ⇒
  `unknown_version`; same-name assets isolated per tenant/workspace scope.
- **T02 `OpenApiImporter`**: GET/readOnlyHint are hints, NOT authorization or
  proof of no side effect (POST is still write); arbitrary URL never open (fixed
  path only); model parameters can never override scheme/host/port or inject
  Authorization.
- **T03 `ConnectionRegistry`**: credential REFERENCES only (a credential value
  or secret field ⇒ `connection_rejected`); cross-scope binding rejected; an
  endpoint change bumps the binding revision and forces re-approval;
  suspend/revoke are status transitions.

## Tests (in-memory, NO database, NO real IdP, NO HTTP server)
`tests/gateway/`, `tests/business/`, `tests/tools/` — 111 tests:
- `test_epoch.py` (5): default epoch, revoke bump, hard-deny, scope isolation,
  stale-after-second-revoke.
- `test_data_boundary.py` (11): SEC02 positive + unknown classification / stale
  epoch / stale evidence / purpose / processing / lost provenance / egress /
  audit fail-closed + conservative derive.
- `test_model_gateway.py` (9): SEC03 positive + stale epoch / classification
  matrix / endpoint purpose / uncommitted reservation / missing producer /
  missing capability / audit fail-closed + boundary-runs-first.
- `test_egress_guard.py` (9): SEC04 positive + direct send / binding direct-send
  / stale epoch / destination / classification / envelope-permit / unverified /
  audit fail-closed.
- `test_grant.py` (12): T10a issued-record matches frozen M0-B schema + positive
  / cross-scope / cross-audience / expired / sender mismatch / revoked epoch /
  old recovery generation / environment generation change / tool / binding /
  replay.
- `test_tool_gateway.py` (11): T06 allow / deny-not-overrideable / unknown-effect
  / require-approval ± approval / identity / audit / stale epoch fail-closed /
  rate limit / output budget.
- `test_external_identity.py` (11): T08 positive + admin fallback / inactive
  profile / inactive connection / stale evidence / unverified delegation /
  service-scoped unknown ACL / proxy unknown ACL / action whitelist / scope
  widening / purpose.
- `test_ledger.py` (7): T09 commit / idempotent no-duplicate-effect / different
  payload conflict / compensation links new op / irreversible / unknown original
  / state-changed conflict.
- `test_targets.py` (14): T09 read hit/miss / approval required / version bump /
  idempotent replay / payload conflict / version conflict / uncertain commit /
  lost-response UNKNOWN-but-committed / receipt within window / past window /
  miss-not-proof / reconcile miss / callback within delay / late callback (F4).
- `test_plugin_registry.py` (6): T01 draft / digest mismatch / same-version
  tamper / unknown version / tenant isolation / advance.
- `test_openapi_importer.py` (9): T02 read / write / hint-not-authorization /
  arbitrary URL / forbidden params (authorization/host/port/scheme) / valid.
- `test_connection_registry.py` (7): T03 ref-only / credential value / secret /
  cross-tenant / resolve ref / endpoint re-approval / suspend+revoke.

## Deferred (recorded, not silently dropped) — full M3 needs user infra
- Real HTTP gateway server + basic authorization transport; real mTLS/workload
  identity sender_binding verification; production sandbox network isolation
  (T10b / M3-B).
- Real distributed revocation-epoch authority + recovery-generation source;
  real Connector source-ACL enforcement and online IdP re-verification.
- Real remote business DB / shared-UoW protocol for T09 (in-memory doubles now);
  real credential vault / network policy for T03; real rate-limit storage.
- Persistence of PREPARED ToolAction + Audit/Reservation/Outbox and the
  TrustedSender PREPARED→DispatchClaim CAS reuse the M4-A repositories at
  integration time (no second approval fact, no in-process bypass).
- B06 final freeze before ANY install.

## Validation
- Platform: `PYTHONPATH=src:packages/platform/src .venv/bin/python -m pytest -q
  packages/platform/tests -o asyncio_mode=auto` → **632 passed, 8 skipped**
  (521 partial-M5-A baseline + 111 new M3-A tests). Contract harness still green
  (347 passed, 8 skipped) — M3-A adds no schema and reuses frozen M0 contracts.
- Main UT: Core untouched (`src/dashscope_agenticx/**` not modified) — no
  regression; full UT re-run at the end of all milestones.
- black 23.3.0 + add-trailing-comma + flake8 6.1.0 + pylint v3.0.2 clean on all
  new source/test files. (The repo git hook is the Aliyun AK-scan hook; the user
  runs the full pre-commit gate + security review once after all milestones.)

## Files
New: `gateway/{__init__,errors,epoch,data_boundary,model_gateway,egress_guard,
grant,external_identity,tool_gateway}.py`,
`business/{__init__,ledger,targets}.py`, `tools/{__init__,registry}.py`,
`tests/gateway/{conftest,test_epoch,test_data_boundary,test_model_gateway,
test_egress_guard,test_grant,test_tool_gateway,test_external_identity}.py`,
`tests/business/{conftest,test_ledger,test_targets}.py`,
`tests/tools/{conftest,test_plugin_registry,test_openapi_importer,
test_connection_registry}.py`, this card.
Modified: none outside the new directories (M3-A reuses frozen M0-B/M0-D
contracts; an initial duplicate `GatewayInvocationGrant` M3-A registration was
removed in favor of the existing frozen M0-B contract).
NOT modified: Core (`src/dashscope_agenticx/**`), any `pyproject.toml` /
`package.json`, frozen M0 state tables, `contracts/manifest.json`,
`contracts/signouts.json`. No dependency installed.