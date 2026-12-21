# -*- coding: utf-8 -*-
"""Admin API entrypoint (``python -m ...api``).

Wires the REAL infrastructure adapters — asyncpg pool, PG tenancy/identity/
membership stores, AdminAuthorizer and OidcVerifier — into
:func:`dashscope_agenticx_platform.api.admin.create_admin_app`. Every required
setting comes from the environment and a missing one is fatal: there is no
implicit fallback, no implicit public binding and no authentication bypass.
Once the pool exists the connected role is verified — a superuser, a
BYPASSRLS role or the owner of the business tables never serves. An explicit
``--sqlite FILE`` selects the local identity adapter instead of PG; OIDC is
still required and the server must bind to loopback.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from ..identity.stores import IdentityStore, MembershipStore, TenancyStore

_REQUIRED = (
    "AGENTICX_DATABASE_URL",
    "AGENTICX_OIDC_ISSUER",
    "AGENTICX_OIDC_AUDIENCE",
)
# asyncpg parses these; the SQLAlchemy ``postgresql+asyncpg://`` form belongs
# to the migration identity and is rejected here rather than failing later
# inside the driver.
_APP_SCHEMES = ("postgresql://", "postgres://")

# The DSN string cannot prove which role the pool actually connects as, so the
# connected role is inspected: RLS only isolates tenants when it is neither a
# superuser nor BYPASSRLS and owns none of the business tables.
_ROLE_QUERY = """
SELECT r.rolsuper AS superuser,
       r.rolbypassrls AS bypassrls,
       (SELECT count(*) FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
         WHERE c.relkind IN ('r', 'p')
           AND c.relowner = r.oid
           AND n.nspname NOT IN ('pg_catalog', 'information_schema')
           AND n.nspname NOT LIKE 'pg_toast%') AS owned_tables
  FROM pg_roles r
 WHERE r.rolname = current_user
"""


class PrivilegeRejected(RuntimeError):
    """The connected role is not the low-privilege application identity."""


async def _assert_low_privilege(pool) -> None:
    """Refuse a role that could bypass RLS or own the business tables."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(_ROLE_QUERY)
    if row is None:
        raise PrivilegeRejected("cannot resolve the connected database role")
    if row["superuser"] or row["bypassrls"]:
        raise PrivilegeRejected(
            "the application role must not be a superuser or hold "
            "BYPASSRLS; row-level security would not isolate tenants",
        )
    if row["owned_tables"]:
        raise PrivilegeRejected(
            "the application role owns business tables; connect with the "
            "low-privilege identity (migrations own the schema)",
        )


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


async def _serve_stores(
    host: str,
    port: int,
    *,
    tenancy: TenancyStore,
    identity: IdentityStore,
    membership: MembershipStore,
) -> None:
    import uvicorn

    from ..identity.admin_authz import AdminAuthorizer
    from ..identity.oidc import OidcVerifier
    from .admin import create_admin_app

    app = create_admin_app(
        verifier=OidcVerifier(
            os.environ["AGENTICX_OIDC_ISSUER"],
            os.environ["AGENTICX_OIDC_AUDIENCE"],
        ),
        authorizer=AdminAuthorizer(membership),
        tenancy=tenancy,
        identity=identity,
        membership=membership,
    )
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
    await server.serve()


async def _serve(host: str, port: int) -> None:
    """Serve until shutdown, owning the pool for the whole run.

    The pool is created, used by the stores and closed on the SAME event loop
    that serves the app: an asyncpg pool is bound to the loop it was created
    on, so it must never outlive or precede :func:`asyncio.run`.
    """
    from ..db.pg import create_pool
    from ..identity.pg_stores import (
        PgIdentityStore,
        PgMembershipStore,
        PgTenancyStore,
    )

    pool = await create_pool(os.environ["AGENTICX_DATABASE_URL"])
    try:
        await _assert_low_privilege(pool)
        await _serve_stores(
            host,
            port,
            tenancy=PgTenancyStore(pool),
            identity=PgIdentityStore(pool),
            membership=PgMembershipStore(pool),
        )
    finally:
        await pool.close()


async def _serve_sqlite(host: str, port: int, path: Path) -> None:
    from ..identity.sqlite_stores import SQLiteIdentityAdapter

    db = await SQLiteIdentityAdapter.open(path)
    await _serve_stores(host, port, tenancy=db, identity=db, membership=db)


def main() -> int:
    """Validate the environment, then serve; return a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--host",
        default=os.environ.get("AGENTICX_API_HOST", "127.0.0.1"),
    )
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--sqlite",
        type=Path,
        metavar="FILE",
        help="use a local SQLite file (loopback only; OIDC required)",
    )
    args = parser.parse_args()
    missing = _missing()
    if args.sqlite is not None:
        if args.host not in ("127.0.0.1", "::1"):
            parser.error("--sqlite only supports 127.0.0.1 or ::1")
        if any(
            os.environ.get(name)
            for name in (
                "AGENTICX_DATABASE_URL",
                "ALEMBIC_DATABASE_URL",
            )
        ):
            parser.error("--sqlite cannot be combined with PostgreSQL URLs")
        missing = [name for name in missing if name != "AGENTICX_DATABASE_URL"]
    if missing:
        print(
            "missing required environment: " + ", ".join(missing),
            file=sys.stderr,
        )
        return 2
    if args.sqlite is not None:
        asyncio.run(_serve_sqlite(args.host, args.port, args.sqlite))
        return 0
    rejected = _rejected_dsn()
    if rejected:
        print(rejected, file=sys.stderr)
        return 2
    asyncio.run(_serve(args.host, args.port))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
