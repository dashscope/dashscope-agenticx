# -*- coding: utf-8 -*-
"""Production ASGI entrypoint for the admin API (``python -m ...api``).

Wires the REAL infrastructure adapters — asyncpg pool, PG tenancy/identity/
membership stores, AdminAuthorizer and OidcVerifier — into
:func:`dashscope_agenticx_platform.api.admin.create_admin_app`. Every required
setting comes from the environment and a missing one is fatal: there is no
development fallback, no implicit public binding and no authentication bypass.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

_REQUIRED = (
    "AGENTICX_DATABASE_URL",
    "AGENTICX_OIDC_ISSUER",
    "AGENTICX_OIDC_AUDIENCE",
)
# asyncpg parses these; the SQLAlchemy ``postgresql+asyncpg://`` form belongs
# to the migration identity and is rejected here rather than failing later
# inside the driver.
_APP_SCHEMES = ("postgresql://", "postgres://")


def _missing() -> list[str]:
    return [name for name in _REQUIRED if not os.environ.get(name)]


def _rejected_dsn() -> str | None:
    """Why ``AGENTICX_DATABASE_URL`` is unusable, or ``None`` when usable."""
    dsn = os.environ["AGENTICX_DATABASE_URL"]
    if not dsn.startswith(_APP_SCHEMES):
        return (
            "AGENTICX_DATABASE_URL must be an asyncpg DSN (postgresql:// or "
            "postgres://); postgresql+asyncpg:// is the migration URL"
        )
    if dsn == os.environ.get("ALEMBIC_DATABASE_URL"):
        return (
            "AGENTICX_DATABASE_URL must not reuse ALEMBIC_DATABASE_URL: the "
            "application pool needs the low-privilege identity, migrations "
            "the separate owner identity"
        )
    return None


async def _serve(host: str, port: int) -> None:
    """Serve until shutdown, owning the pool for the whole run.

    The pool is created, used by the stores and closed on the SAME event loop
    that serves the app: an asyncpg pool is bound to the loop it was created
    on, so it must never outlive or precede :func:`asyncio.run`.
    """
    import uvicorn

    from ..db.pg import create_pool
    from ..identity.admin_authz import AdminAuthorizer
    from ..identity.oidc import OidcVerifier
    from ..identity.pg_stores import (
        PgIdentityStore,
        PgMembershipStore,
        PgTenancyStore,
    )
    from .admin import create_admin_app

    pool = await create_pool(os.environ["AGENTICX_DATABASE_URL"])
    try:
        membership = PgMembershipStore(pool)
        app = create_admin_app(
            verifier=OidcVerifier(
                os.environ["AGENTICX_OIDC_ISSUER"],
                os.environ["AGENTICX_OIDC_AUDIENCE"],
            ),
            authorizer=AdminAuthorizer(membership),
            tenancy=PgTenancyStore(pool),
            identity=PgIdentityStore(pool),
            membership=membership,
        )
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
        await server.serve()
    finally:
        await pool.close()


def main() -> int:
    """Validate the environment, then serve; return a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--host",
        default=os.environ.get("AGENTICX_API_HOST", "127.0.0.1"),
    )
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    missing = _missing()
    if missing:
        print(
            "missing required environment: " + ", ".join(missing),
            file=sys.stderr,
        )
        return 2
    rejected = _rejected_dsn()
    if rejected:
        print(rejected, file=sys.stderr)
        return 2
    asyncio.run(_serve(args.host, args.port))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
