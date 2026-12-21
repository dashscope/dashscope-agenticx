# -*- coding: utf-8 -*-
"""T05 controlled-code SandboxBackend control kernel (M3-B).

A BackendExecutionProfile pins the per-backend execution/recovery contract:
isolated_sandbox requires verified isolation (a backend that cannot deliver
it rejects execution, never downgrades to host); generated code gets a
READ-ONLY gateway by default, only reviewed fixed programs may use a bounded
pre-authorized StepManifest. Inner calls bind parent_action_id + stable
step_key/invocation_id + argument digest with a per-step result ledger;
recovery reuses confirmed results and the original operation, never
re-executes confirmed steps under a new Run/random invocation id.

Dynamic inner approval is NOT the host RunSuspendRequest: v1.1 returns
CONTROL_UNSUPPORTED BEFORE inner dispatch, records the denial, keeps existing
success facts and fails/holds the outer action explicitly. Recovery
capabilities are separated (workspace_restore / live_reattach / step_replay);
any claimed support requires verification evidence.

The backend runs FIXED registered programs against a confined resource root;
arbitrary model-generated code is never accepted, and host/metadata/other
tenant reads are denied. Real OS isolation / network attack tests are T10b
(deferred to infra); this is the policy/control kernel over in-memory doubles.
"""

from __future__ import annotations

from ..contracts.errors import ContractError, ControlUnsupported
from ..repositories.base import _scope_key

_MODES = (
    "trusted_connector_service",
    "isolated_sandbox",
    "reference_environment",
    "host_domain_port",
)
_GATEWAYS = ("read_only", "bounded_preauthorized_steps")
_METADATA_HOSTS = ("169.254.169.254", "metadata.google.internal")


class IsolationUnverified(ContractError):
    code = "isolation_unverified"


class SandboxCapabilityDenied(ContractError):
    code = "sandbox_capability_denied"


class StepIdentityMismatch(ContractError):
    code = "step_identity_mismatch"


class BackendExecutionProfile:
    """Validated per-backend execution/recovery contract (M0-D)."""

    @staticmethod
    def build(
        *,
        profile_id: str,
        scope: dict,
        execution_mode: str,
        isolation_verified: bool,
        generated_code_gateway: str = "read_only",
        step_manifest_ref: str | None = None,
        step_review_ref: str | None = None,
        workspace_restore_supported: bool = False,
        live_reattach_supported: bool = False,
        step_replay_supported: bool = False,
        recovery_verification_ref: str | None = None,
        gateway_grant_required: bool = False,
        revision: int = 0,
    ) -> dict:
        if execution_mode not in _MODES:
            raise SandboxCapabilityDenied(
                f"unknown execution_mode {execution_mode}",
            )
        if generated_code_gateway not in _GATEWAYS:
            raise SandboxCapabilityDenied(
                f"unknown generated_code_gateway {generated_code_gateway}",
            )
        if execution_mode == "isolated_sandbox" and not isolation_verified:
            raise IsolationUnverified(
                "isolated_sandbox requires verified isolation; no host "
                "downgrade",
            )
        if generated_code_gateway == "bounded_preauthorized_steps":
            if not step_manifest_ref or not step_review_ref:
                raise SandboxCapabilityDenied(
                    "bounded steps need a reviewed StepManifest + review",
                )
        if execution_mode in ("isolated_sandbox", "reference_environment"):
            if not gateway_grant_required:
                raise SandboxCapabilityDenied(
                    "untrusted code holds only a short-lived gateway grant",
                )
        any_recovery = (
            workspace_restore_supported
            or live_reattach_supported
            or step_replay_supported
        )
        if any_recovery and not recovery_verification_ref:
            raise SandboxCapabilityDenied(
                "claimed recovery capability needs verification evidence",
            )
        return {
            "schema_version": 1,
            "contract_id": "BackendExecutionProfile",
            "profile_id": profile_id,
            "scope": dict(scope),
            "revision": revision,
            "execution_mode": execution_mode,
            "isolation_verified": isolation_verified,
            "generated_code_gateway": generated_code_gateway,
            "step_manifest_ref": step_manifest_ref,
            "step_review_ref": step_review_ref,
            "stable_step_keys_required": True,
            "parent_action_binding_required": True,
            "confirmed_step_result_reuse": True,
            "dynamic_inner_approval_policy": "CONTROL_UNSUPPORTED",
            "workspace_restore_supported": workspace_restore_supported,
            "live_reattach_supported": live_reattach_supported,
            "step_replay_supported": step_replay_supported,
            "recovery_verification_ref": recovery_verification_ref,
            "gateway_grant_required": gateway_grant_required,
        }


class StepManifest:
    """Bounded pre-authorized fixed steps + per-step result ledger."""

    def __init__(
        self,
        *,
        manifest_id: str,
        parent_action_id: str,
        steps: list[dict],
    ) -> None:
        self.manifest_id = manifest_id
        self.parent_action_id = parent_action_id
        self._steps = {step["step_key"]: dict(step) for step in steps}
        self._order = [step["step_key"] for step in steps]
        self._results: dict[str, str] = {}
        self._cursor = 0

    def admit_inner_call(
        self,
        *,
        parent_action_id: str,
        step_key: str,
        invocation_id: str,
        arguments_digest: str,
        target_ref: str,
    ) -> dict:
        if parent_action_id != self.parent_action_id:
            raise StepIdentityMismatch("inner call binds a different parent")
        step = self._steps.get(step_key)
        if step is None:
            raise StepIdentityMismatch("step not in the reviewed manifest")
        if step["invocation_id"] != invocation_id:
            raise StepIdentityMismatch(
                "randomized invocation id cannot re-execute a fixed step",
            )
        if step["arguments_digest"] != arguments_digest:
            raise StepIdentityMismatch("argument digest changed")
        if step["operation_ref"] != target_ref:
            raise StepIdentityMismatch("inner call target not allowlisted")
        if self._order[self._cursor] != step_key:
            raise StepIdentityMismatch("inner call out of reviewed order")
        return dict(step)

    def record_step_result(self, step_key: str, result_ref: str) -> None:
        if step_key not in self._steps:
            raise StepIdentityMismatch("unknown step")
        self._results[step_key] = result_ref
        self._cursor += 1

    def confirmed_result(self, step_key: str) -> str | None:
        return self._results.get(step_key)

    def recover(self, *, run_id: str) -> dict:
        # Recovery reuses confirmed results and the original operation; a new
        # Run never re-executes a confirmed step. Only unconfirmed steps remain
        # replayable from the ledger with their original stable identity.
        confirmed = {
            key: self._results[key]
            for key in self._order
            if key in self._results
        }
        pending = [key for key in self._order if key not in self._results]
        return {
            "run_id": run_id,
            "parent_action_id": self.parent_action_id,
            "confirmed_results": confirmed,
            "pending_steps": pending,
            "reexecutes_confirmed": False,
        }


class SandboxBackend:
    """Fixed-program execution against a confined resource root."""

    def __init__(
        self,
        *,
        profile: dict,
        resource_root: str,
        registered_programs: dict,
        scope: dict,
    ) -> None:
        if (
            profile["execution_mode"] == "isolated_sandbox"
            and not profile["isolation_verified"]
        ):
            raise IsolationUnverified(
                "backend cannot deliver declared isolation; refuse to run",
            )
        self._profile = profile
        self._root = resource_root.rstrip("/")
        self._programs = dict(registered_programs)
        self._scope = dict(scope)
        self._cancelled = False
        self._denials: list[dict] = []
        self._success_facts: list[dict] = []

    @property
    def profile(self) -> dict:
        return dict(self._profile)

    def read_resource(self, path: str) -> str:
        if path.startswith("/") or ".." in path or "//" in path:
            raise SandboxCapabilityDenied(
                "resource path must stay inside the confined root",
            )
        if any(host in path for host in _METADATA_HOSTS):
            raise SandboxCapabilityDenied("metadata endpoint is denied")
        if not path.startswith(self._root + "/") and path != self._root:
            raise SandboxCapabilityDenied(
                "path escapes the authorized resource root",
            )
        return f"resource:{path}"

    def run(self, *, program_name: str, arguments: dict) -> dict:
        if self._cancelled:
            raise SandboxCapabilityDenied("backend cancelled; no new run")
        program = self._programs.get(program_name)
        if program is None:
            raise SandboxCapabilityDenied(
                "only FIXED registered programs run; arbitrary code denied",
            )
        result = program(arguments)
        self._success_facts.append(
            {"program": program_name, "result": result},
        )
        return {"program": program_name, "result": result}

    def request_inner_approval(self, *, step_key: str) -> dict:
        # Dynamic inner approval is unsupported in v1.1: reject BEFORE inner
        # dispatch, record the denial, keep existing success facts. The outer
        # action is explicitly failed/held — never claimed safely suspended.
        denial = {
            "code": "CONTROL_UNSUPPORTED",
            "step_key": step_key,
            "inner_dispatched": False,
            "success_facts_retained": len(self._success_facts),
        }
        self._denials.append(denial)
        raise ControlUnsupported(
            "dynamic inner approval unsupported; rejected before dispatch",
        )

    def inner_call(self, manifest: StepManifest, **identity) -> dict:
        if self._cancelled:
            raise SandboxCapabilityDenied("backend cancelled; no inner call")
        if self._profile["generated_code_gateway"] == "read_only":
            raise SandboxCapabilityDenied(
                "read_only gateway; no bounded inner write steps",
            )
        return manifest.admit_inner_call(**identity)

    def cancel(self) -> None:
        self._cancelled = True

    def cleanup(self) -> dict:
        self._cancelled = True
        return {
            "released": True,
            "denials": list(self._denials),
            "success_facts": list(self._success_facts),
        }

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cross_tenant_denied(self, other_scope: dict) -> bool:
        return _scope_key(other_scope) != _scope_key(self._scope)
