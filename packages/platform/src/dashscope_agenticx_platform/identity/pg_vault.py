# -*- coding: utf-8 -*-
"""Real PostgreSQL credential vault (asyncpg) implementing CredentialResolver.

I05: secrets are envelope-encrypted (see :mod:`..security.envelope`) and
persisted to the RLS-scoped ``credentials`` table (0003). PostgreSQL row-level
security is the cross-tenant isolation authority: ``resolve`` runs under the
acting principal's ``app.*`` scope, so a reference owned by another tenant (or
workspace) is invisible and fails closed with :class:`CredentialNotFound` --
never a plaintext leak. ``store``/``describe``/``revoke`` return METADATA only
(refs, purpose, key version, status); the plaintext secret is returned solely
by ``resolve`` to the trusted sender, never an API response or log field.
Exceptions carry references only, never key material or ciphertext.

Infra-dependent: importing this module requires ``asyncpg``. The envelope
cipher in :mod:`..security.envelope` stays driver-free for CI tests.
"""

from __future__ import annotations

import asyncpg

from ..db.pg import scoped_transaction
from ..security.envelope import EnvelopeCipher, VaultError
from .stores import _require_workspace_scope

# Metadata only: never includes wrapped_dek/ciphertext/nonces or the secret.
_META = (
    "deployment_id, tenant_id, workspace_id, credential_ref, purpose, "
    "kek_id, status, created_at, updated_at"
)


class CredentialNotFound(VaultError):
    """No ACTIVE credential for this ref/purpose in the acting scope."""

    code = "credential_not_found"


class PgCredentialVault:
    """Envelope-encrypted credential persistence guarded by real RLS."""

    def __init__(self, pool: asyncpg.Pool, cipher: EnvelopeCipher) -> None:
        self._pool = pool
        self._cipher = cipher

    async def store(
        self,
        scope: dict,
        credential_ref: str,
        purpose: str,
        secret: str,
    ) -> dict:
        """Encrypt + upsert; returns metadata only (never the secret)."""
        record = {
            "deployment_id": scope["deployment_id"],
            "tenant_id": scope["tenant_id"],
            "workspace_id": scope.get("workspace_id"),
            "credential_ref": credential_ref,
            "purpose": purpose,
        }
        _require_workspace_scope(scope, record)
        sealed = self._cipher.seal(secret)
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "INSERT INTO credentials "
                "(deployment_id, tenant_id, workspace_id, credential_ref, "
                "purpose, kek_id, wrapped_dek, dek_nonce, ciphertext, nonce, "
                "status) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, 'ACTIVE') "
                "ON CONFLICT "
                "(deployment_id, tenant_id, workspace_id, credential_ref) "
                "DO UPDATE SET purpose = EXCLUDED.purpose, "
                "kek_id = EXCLUDED.kek_id, "
                "wrapped_dek = EXCLUDED.wrapped_dek, "
                "dek_nonce = EXCLUDED.dek_nonce, "
                "ciphertext = EXCLUDED.ciphertext, "
                "nonce = EXCLUDED.nonce, "
                "status = 'ACTIVE', updated_at = now() "
                f"RETURNING {_META}",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
                credential_ref,
                purpose,
                sealed["kek_id"],
                sealed["wrapped_dek"],
                sealed["dek_nonce"],
                sealed["ciphertext"],
                sealed["nonce"],
            )
        return dict(row)

    async def describe(self, scope: dict, credential_ref: str) -> dict | None:
        """Metadata only; ciphertext/secret never leave the database layer."""
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                f"SELECT {_META} FROM credentials "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 AND credential_ref = $4",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
                credential_ref,
            )
        return dict(row) if row is not None else None

    async def resolve(
        self,
        scope: dict,
        credential_ref: str,
        purpose: str,
    ) -> dict:
        """Trusted sender path: return material, or fail closed (no leak)."""
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "SELECT kek_id, wrapped_dek, dek_nonce, ciphertext, nonce "
                "FROM credentials "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 AND credential_ref = $4 "
                "AND purpose = $5 AND status = 'ACTIVE'",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
                credential_ref,
                purpose,
            )
        if row is None:
            raise CredentialNotFound(
                f"no active credential for ref={credential_ref} "
                f"purpose={purpose} in acting scope",
            )
        material = self._cipher.open(dict(row))
        return {
            "credential_ref": credential_ref,
            "purpose": purpose,
            "secret": material,
        }

    async def revoke(self, scope: dict, credential_ref: str) -> dict | None:
        """Status transition (ACTIVE -> REVOKED), never a delete."""
        async with scoped_transaction(self._pool, scope) as conn:
            row = await conn.fetchrow(
                "UPDATE credentials SET status = 'REVOKED', "
                "updated_at = now() "
                "WHERE deployment_id = $1 AND tenant_id = $2 "
                "AND workspace_id = $3 AND credential_ref = $4 "
                f"RETURNING {_META}",
                scope["deployment_id"],
                scope["tenant_id"],
                scope["workspace_id"],
                credential_ref,
            )
        return dict(row) if row is not None else None
