# -*- coding: utf-8 -*-
"""Real mTLS / workload sender-identity proof (gate IDP-C6 / IDP-MTLS-01).

Mints a real CA + workload leaf certificates (cryptography), runs a genuine
mutual-TLS handshake over a local socket (server REQUIRES the client cert
against the trusted CA), and binds the verified peer's SPIFFE ID to the
``sender_binding`` pinned in a GatewayInvocationGrant. Proves: a trusted
workload completes mTLS and its verified SPIFFE ID becomes the sender_binding;
an untrusted-CA workload cannot complete the handshake; expired / wrong-domain
/ missing-SAN certs fail closed in verify_peer; and a grant pinned to one
workload's binding rejects a different binding (no impersonation / no copyable
bearer). Infra-independent: pure crypto + stdlib TLS, always runs in CI.
"""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from dashscope_agenticx_platform.gateway import GrantAuthority, GrantRejected
from dashscope_agenticx_platform.gateway.epoch import RevocationAuthority
from dashscope_agenticx_platform.security.workload import (
    WorkloadIdentityAuthority,
    WorkloadIdentityError,
)

TRUST_DOMAIN = "agenticx.test"
SERVER_SPIFFE = f"spiffe://{TRUST_DOMAIN}/ns/platform/sa/gateway"
SENDER_A = f"spiffe://{TRUST_DOMAIN}/ns/default/sa/sender-a"
SENDER_B = f"spiffe://{TRUST_DOMAIN}/ns/default/sa/sender-b"
NOW = "2026-12-16T08:00:00Z"
EXPIRES = "2026-12-16T09:00:00Z"
SCOPE = {"deployment_id": "dep-1", "tenant_id": "t-a", "workspace_id": "ws-a1"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _key() -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def _key_usage(*, ca: bool) -> x509.KeyUsage:
    return x509.KeyUsage(
        digital_signature=True,
        key_cert_sign=ca,
        crl_sign=ca,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        encipher_only=False,
        decipher_only=False,
    )


def _mint_ca(cn: str = "agenticx-test-ca"):
    key = _key()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(_now() - timedelta(minutes=5))
        .not_valid_after(_now() + timedelta(days=1))
        .add_extension(
            x509.BasicConstraints(ca=True, path_length=None),
            critical=True,
        )
        .add_extension(_key_usage(ca=True), critical=True)
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _mint_leaf(
    ca_key,
    ca_cert,
    spiffe,
    eku,
    *,
    not_before=None,
    not_after=None,
    with_san=True,
):
    key = _key()
    aki = x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(
        ca_cert.extensions.get_extension_for_class(
            x509.SubjectKeyIdentifier,
        ).value,
    )
    builder = (
        x509.CertificateBuilder()
        .subject_name(
            x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "workload")]),
        )
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before or _now() - timedelta(minutes=5))
        .not_valid_after(not_after or _now() + timedelta(hours=1))
        .add_extension(_key_usage(ca=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([eku]), critical=False)
        .add_extension(aki, critical=False)
    )
    if with_san:
        builder = builder.add_extension(
            x509.SubjectAlternativeName(
                [x509.UniformResourceIdentifier(spiffe)],
            ),
            critical=False,
        )
    return key, builder.sign(ca_key, hashes.SHA256())


def _pem(cert) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


def _der(cert) -> bytes:
    return cert.public_bytes(serialization.Encoding.DER)


def _key_pem(key) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def _write(tmp_path, name, cert, key):
    certfile = tmp_path / f"{name}.crt"
    keyfile = tmp_path / f"{name}.key"
    certfile.write_bytes(_pem(cert))
    keyfile.write_bytes(_key_pem(key))
    return str(certfile), str(keyfile)


def _handshake(server_ctx, client_ctx):
    """Run a real mutual-TLS handshake; return what the server observed."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    seen: dict = {}

    def serve():
        try:
            conn, _ = listener.accept()
            with conn:
                tls = server_ctx.wrap_socket(conn, server_side=True)
                with tls:
                    seen["peer"] = tls.getpeercert(binary_form=True)
                    tls.sendall(b"ok")
        except Exception as exc:  # noqa: BLE001 - record transport failure
            seen["server_error"] = exc
        finally:
            listener.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=10) as raw:
            tls = client_ctx.wrap_socket(raw, server_side=False)
            with tls:
                tls.recv(16)
    except Exception as exc:  # noqa: BLE001 - record transport failure
        seen["client_error"] = exc
    thread.join(timeout=10)
    return seen


@pytest.fixture
def env(tmp_path):
    ca_key, ca_cert = _mint_ca()
    authority = WorkloadIdentityAuthority(_pem(ca_cert), TRUST_DOMAIN)
    srv_key, srv_cert = _mint_leaf(
        ca_key,
        ca_cert,
        SERVER_SPIFFE,
        ExtendedKeyUsageOID.SERVER_AUTH,
    )
    cli_key, cli_cert = _mint_leaf(
        ca_key,
        ca_cert,
        SENDER_A,
        ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    server_files = _write(tmp_path, "server", srv_cert, srv_key)
    client_files = _write(tmp_path, "client-a", cli_cert, cli_key)
    return {
        "ca_key": ca_key,
        "ca_cert": ca_cert,
        "authority": authority,
        "server_files": server_files,
        "client_files": client_files,
        "client_der": _der(cli_cert),
        "tmp_path": tmp_path,
    }


def test_verify_peer_binds_spiffe_sender_binding(env):
    binding = env["authority"].verify_peer(env["client_der"])
    assert binding == SENDER_A


def test_untrusted_ca_rejected(env):
    other_key, other_ca = _mint_ca("untrusted-ca")
    _, leaf = _mint_leaf(
        other_key,
        other_ca,
        SENDER_A,
        ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    with pytest.raises(WorkloadIdentityError):
        env["authority"].verify_peer(_der(leaf))


def test_expired_cert_rejected(env):
    _, leaf = _mint_leaf(
        env["ca_key"],
        env["ca_cert"],
        SENDER_A,
        ExtendedKeyUsageOID.CLIENT_AUTH,
        not_before=_now() - timedelta(days=2),
        not_after=_now() - timedelta(days=1),
    )
    with pytest.raises(WorkloadIdentityError):
        env["authority"].verify_peer(_der(leaf))


def test_wrong_trust_domain_rejected(env):
    _, leaf = _mint_leaf(
        env["ca_key"],
        env["ca_cert"],
        "spiffe://evil.test/ns/default/sa/sender-a",
        ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    with pytest.raises(WorkloadIdentityError):
        env["authority"].verify_peer(_der(leaf))


def test_missing_spiffe_san_rejected(env):
    _, leaf = _mint_leaf(
        env["ca_key"],
        env["ca_cert"],
        SENDER_A,
        ExtendedKeyUsageOID.CLIENT_AUTH,
        with_san=False,
    )
    with pytest.raises(WorkloadIdentityError):
        env["authority"].verify_peer(_der(leaf))


def test_real_mtls_handshake_binds_verified_peer(env):
    authority = env["authority"]
    server_ctx = authority.server_context(*env["server_files"])
    client_ctx = authority.client_context(*env["client_files"])
    seen = _handshake(server_ctx, client_ctx)
    assert "client_error" not in seen and "server_error" not in seen, seen
    # The binding comes from the cert the server actually verified at the
    # transport layer, not a self-asserted string.
    assert authority.verify_peer(seen["peer"]) == SENDER_A


def test_untrusted_workload_cannot_complete_mtls(env):
    authority = env["authority"]
    other_key, other_ca = _mint_ca("untrusted-ca")
    evil_key, evil_cert = _mint_leaf(
        other_key,
        other_ca,
        SENDER_A,
        ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    evil_files = _write(env["tmp_path"], "evil", evil_cert, evil_key)
    # Client presents a cert from an untrusted CA; server requires a cert
    # chaining to the trusted CA -> handshake fails closed.
    server_ctx = authority.server_context(*env["server_files"])
    client_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    client_ctx.load_cert_chain(*evil_files)
    client_ctx.load_verify_locations(cadata=_pem(env["ca_cert"]).decode())
    client_ctx.check_hostname = False
    client_ctx.verify_mode = ssl.CERT_REQUIRED
    seen = _handshake(server_ctx, client_ctx)
    assert "peer" not in seen
    assert "client_error" in seen or "server_error" in seen


def test_grant_pins_verified_binding_rejects_other_workload(env):
    binding = env["authority"].verify_peer(env["client_der"])
    grants = GrantAuthority(RevocationAuthority())
    grant = grants.issue(
        jti="j-mtls-1",
        scope=SCOPE,
        actor={"actor_id": "u-1", "actor_type": "human"},
        root_task_id="task-1",
        run_id="run-1",
        sandbox_id="sbx-1",
        sender_binding=binding,
        allowed_tool_refs=["tool://crm/read"],
        backend_execution_profile_ref="bep-1",
        budget={"quota_ref": "q-1"},
        expires_at=EXPIRES,
    )
    assert grants.verify(grant, sender_binding=binding, now=NOW) is True
    # A different workload's verified binding cannot reuse this grant.
    _, other = _mint_leaf(
        env["ca_key"],
        env["ca_cert"],
        SENDER_B,
        ExtendedKeyUsageOID.CLIENT_AUTH,
    )
    other_binding = env["authority"].verify_peer(_der(other))
    assert other_binding == SENDER_B
    with pytest.raises(GrantRejected):
        grants.verify(grant, sender_binding=other_binding, now=NOW)
