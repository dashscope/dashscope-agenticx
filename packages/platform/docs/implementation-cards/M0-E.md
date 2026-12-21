# M0-E Implementation Card — Asset / Learning / Verification / Inspector Contracts + B07 Baseline

Batch: M0-E · Status: DRAFT (FROZEN gated on delivery-decision.md / F1) · Date: 2026-12-15
Authority: `packages/platform/contracts/` single source of truth. Plan §4.5/§4.5.1/§4.7/§21; m0 spec §9.
Depends on: M0-A, M0-B, M0-D (InspectorBinding composes signed-out M0-D types). No Runtime source modified.

## Scope

11 asset/learning/verification/inspector contracts (schema + valid/invalid fixtures),
the M0-E learning/candidate/verification state machine extension, the generator/Oracle/
retriever/inspector interface catalog, and the B07 performance/evaluation baseline protocol.

### Contracts by domain

| Group | Contracts |
|---|---|
| Assets (E1) | ExpertDefinition, SkillDefinition, SkillBinding |
| Memory / learning (E2) | MemoryRecord, MemoryPolicy, Candidate, LearningTrigger, LearningPolicy |
| Verification / inspector (E3) | VerificationResult, InspectorBinding, AnalysisRecord |

Fixtures: 70 valid + 56 invalid. Generic harness invariants enforced (`test_schemas.py`):
draft 2020-12; `$id`/`contract_id`/`schema_version` consts; `additionalProperties:false`;
≥1 valid + ≥1 invalid; every top-level enum value covered; no top-level secret-named
property; all URN refs resolve via Registry. Independently re-verified per contract.

### Cross-module composition (no duplicate same-name types)

- **ExpertDefinition** `execution_ref` whole-object `$ref` → M0-B `ExpertExecutionRef`;
  `compatibility` reuses `ExpertExecutionRef#/properties/compatibility`; `connection_requirements`
  may embed M0-D `ConnectionBinding`. `seed=true ⇒ status≠PUBLISHED` (schema if/then).
- **InspectorBinding** whole-object `$ref` → M0-D `ModelBinding` + `DataEnvelope` +
  `Reservation` + `ProducerManifest`; `purpose` const `security_analysis`; nested reservation
  purpose forced to `security_analysis`; model/data `allowed_purposes` must contain it (allOf).
- **LearningTrigger / LearningPolicy** `source_task_kind` / `allowed_task_kinds` items `$ref`
  → M0-B `TaskKind#/properties/kind` — the frozen enum is the SINGLE source of auto-learning
  admission; no second hand-written category list anywhere.

### Key invariants (schema-enforced where expressible)

- **LearningTrigger**: `AUTO_ALLOWED` only when `kind=business ∧ is_root_task ∧ ¬is_child_run`;
  every non-business kind and every child run (incl. business child runs) ⇒ `EXCLUDED`/
  `REQUIRES_AUTHORIZATION`; `EXCLUDED ⇒ exclusion_reason`; unknown kind / forged origin rejected.
  Manual other-source selection is a separate authorization path, never relaxes auto rules.
- **Candidate**: DRAFT→VALIDATING→REVIEW→APPROVED/REJECTED→PUBLISHED/REVOKED; `REJECTED ⇒
  rejection_reason`; `PUBLISHED ⇒ APPROVED + authenticated reviewer + evaluation_ref`; new
  version never overwrites the production artifact; no auto-promotion by default.
- **VerificationResult**: strict PASS/FAIL/UNVERIFIED; PASS requires a passed check with
  ObjectRef evidence (model prose never proves success); COMMAND_ORACLE requires authorized +
  isolated execution; UNVERIFIED requires a reason.
- **MemoryRecord**: `verified=true` forbids `derived` provenance; permissions/mandatory policy
  are not trimmable memory; source revocation invalidates derived memory.
- **SkillBinding**: `requested_capabilities` = deduped UNION of dependency needs;
  `effective_capabilities` = constrained per-action INTERSECTION; activation/loading vs
  execution/acceptance are two distinct state fields; Skill grants no permissions/credentials.
- **AnalysisRecord**: classification separates RULE_FACT / MODEL_SPECULATION / HUMAN_CONCLUSION;
  proposal `requires_human_review` const true (never directly freezes/unfreezes/compensates);
  `counts_toward_business_completion` and `triggers_learning` const false.

### State machine extension — `state_machines/M0-E.json`

`contract_id: TaskRunStateMachine`, `batch: M0-E`; validates against the M0-B schema.
Entities **LearningJob** (PENDING/RUNNING/COMPLETED/FAILED/REJECTED/CANCELLED/UNKNOWN —
UNKNOWN never auto-replays generation), **Candidate** (states match the Candidate contract
enum exactly — `test_m0e_candidate_states_match_contract_enum`), **Verification**
(PENDING/RUNNING/PASSED/FAILED/UNVERIFIED — UNVERIFIED never auto-promotes to PASS).
6 cross-layer rules (TaskKind single-source exclusion, publish→new skill version, UNVERIFIED
never accepted throughput, revocation→derived invalidation, inspector proposal→human review,
learning UNKNOWN→reservation reconcile) + 5 failure windows.

### Interface catalog — `interfaces/M0-E/core.json`

`contract_id: CoreBackendInterfaces`; validates against the M0-B schema. Five interfaces with
full method descriptors (tx_ownership / local_platform_diff / capability_reject / deadline /
exceptions / idempotency): **LearningGenerator** (extract_deterministic `read_snapshot`,
generate_candidate `outside_tx_side_effect`), **VerificationOracle** (run_deterministic_check,
run_command_oracle isolated+authorized), **HoldoutEvaluator** (anti-contamination, three arms),
**MemoryRetriever** (retrieve / trim_budget, necessary-fact retention), **InspectorAnalyzer**
(analyze_case `outside_tx_side_effect` security_analysis, propose_action `own_tx` human review).

### B07 baseline protocol — `docs/baselines/B07-performance-baseline-protocol.md`

Freezes the two-tier workload/measurement/threshold protocol (engineering small tier +
1,000-online scale tier), the two independent child-run load axes, Memory A/B/C ablation, and
PV01 customer-profile / PV02 non-Agent + TCO protocol. Separate metric axes (online users vs
connections vs Task/Run concurrency vs model/tool/sandbox concurrency) — "1,000 online" never
derived into "1,000 executing". Numbers are verification targets; actual scale-tier evidence is
M9/A06. This protocol does not claim performance.

## Known limitations (recorded per signout)

- Asset `obj://`/`conn://`/`build://`/`policy://` refs are placeholders, not store-resolvable.
- Cross-field digest equality, effective⊆requested subset, numeric/time ordering, dedup-key
  uniqueness, holdout answer-read isolation, evidence ACL freshness, tool-whitelist content and
  prompt-injection resistance are service/SQL-enforced, documented in descriptions.
- `MemoryRecord.kind` is an open string (not an enum).

## Sign-out binding

`signouts.json`: 11 M0-E records (DRAFT, owner=Coding Agent, reviewer=zhansheng.lzs pending,
sha256 schema digests, deps, known_limitations). The M0-E state-machine/interface instances are
bound to the M0-B TaskRunStateMachine/CoreBackendInterfaces records via `instance_m0e` /
`instance_m0e_digest` (verified by `test_signout_digests_match_files`).

## Validation

`PYTHONPATH="$(pwd)/src:$(pwd)/packages/platform/src" .venv/bin/python -m pytest -q packages/platform/tests -p no:cacheprovider --confcutdir="$(pwd)" --rootdir="$(pwd)" -o asyncio_mode=auto`
→ **338 passed, 8 skipped** (M0-B contracts + 26 M0-C spikes + M0-D contracts/extensions + M0-E contracts/extensions).

## Exit gate

11 contracts DRAFT ✅ · learning/candidate/verification state machines ✅ · generator/Oracle/
retriever/inspector catalog ✅ · B07 protocol frozen ✅ · M0-D composition refs resolved ✅ ·
sign-out digests bound ✅. FROZEN still gated on delivery-decision.md (F1). M0-A–E now all
closed → single M0 commit. M6/M7 implement the real queue/generation/verification/rejection/
publication/inspection mechanisms and per-producer evidence later; M0-E delivers contracts +
generator interfaces + minimal algorithm tests + independent task set, not full M6/M7 services.