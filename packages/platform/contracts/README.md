# Platform Contracts Registry

Versioned contract artifacts for AgenticX v1.1.0 (plan §4.0). This
directory is the single contract authority (review F1): SDK previews,
host adapters and the reference Web all reference these schemas instead
of defining parallel ToolAction/approval semantics.

## Rules

- Every contract has an entry in `manifest.json` with id, batch, status,
  consumers and artifact paths.
- Status lifecycle: `PLANNED → DRAFT → FROZEN → VERIFIED`. A contract is
  only consumable by downstream nodes at `FROZEN` with validated fixtures;
  `VERIFIED` additionally means round-trip/negative tests pass.
- Schemas live under `schemas/<batch>/`, positive/negative fixtures under
  `fixtures/<batch>/`. Unresolved forward references block sign-out.
- `tests/contracts/test_manifest.py` enforces registry integrity on every
  CI run.

## Batches (plan §8.1)

- `M0-B` core execution/identity/environment/security contracts
- `M0-D` integration: tools/auth/reservation/T09/API/backend contracts
- `M0-E` assets: expert/skill/memory/learning/verification/inspector