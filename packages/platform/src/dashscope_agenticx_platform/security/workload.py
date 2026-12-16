# -*- coding: utf-8 -*-
"""Real mTLS / workload sender-identity authority (IDP-C6 / sender_binding).

A ``sender_binding`` pinned in a GatewayInvocationGrant must come from a
VERIFIED workload identity, never a self-asserted string or a copyable bearer.
This authority verifies a TLS peer certificate's chain against a trusted CA
(cryptography x509 verification: signature, validity, CA basic constraints /
key usage), then extracts the single SPIFFE URI SAN and binds it to the
configured trust domain. The verified SPIFFE ID is the ``sender_binding`` ref
(metadata only -- no wire token). Untrusted CA / expired / wrong-domain /
missing-SAN certificates fail closed.

The mutual-TLS contexts require the peer certificate (CERT_REQUIRED) against
the same CA, so a workload without a trusted cert cannot complete the
handshake at all. Production sandbox/gateway transport wiring is deferred;
this is the reusable identity authority + transport context factory.

Infra-independent: requires ``cryptography`` + the stdlib ``ssl`` module.
"""

from __future__ import annotations

import ssl
from datetime import datetime, timezone

from cryptography import x509
from cryptography.x509.verification import (
    PolicyBuilder,
    Store,
    VerificationError,
)

from ..contracts.errors import ContractError

_SPIFFE_PREFIX = "spiffe://"


class WorkloadIdentityError(ContractError):
    """A peer certificate failed mTLS / workload-identity verification."""

    code = "workload_identity_error"


class WorkloadIdentityAuthority:
    """Verify mTLS peer certs into a SPIFFE-bound ``sender_binding``."""

    def __init__(self, ca_cert_pem: bytes, trust_domain: str) -> None:
        if not trust_domain:
            raise WorkloadIdentityError("trust domain required")
        self._ca_pem = ca_cert_pem
        self._ca = x509.load_pem_x509_certificate(ca_cert_pem)
        self._trust_domain = trust_domain

    def verify_peer(
        self,
        cert_der: bytes,
        *,
        now: datetime | None = None,
    ) -> str:
        """Verify the peer chain + SPIFFE ID; return the sender_binding ref."""
        moment = now or datetime.now(timezone.utc)
        try:
            leaf = x509.load_der_x509_certificate(cert_der)
            verifier = (
                PolicyBuilder()
                .store(Store([self._ca]))
                .time(moment)
                .build_client_verifier()
            )
            verifier.verify(leaf, [])
            san = leaf.extensions.get_extension_for_class(
                x509.SubjectAlternativeName,
            ).value
            uris = [
                u
                for u in san.get_values_for_type(
                    x509.UniformResourceIdentifier,
                )
                if u.startswith(_SPIFFE_PREFIX)
            ]
        except (VerificationError, ValueError, x509.ExtensionNotFound) as exc:
            raise WorkloadIdentityError(
                "peer certificate rejected; fail closed",
            ) from exc
        if len(uris) != 1:
            raise WorkloadIdentityError(
                "expected exactly one SPIFFE workload identity",
            )
        uri = uris[0]
        domain = uri[len(_SPIFFE_PREFIX) :].split("/", 1)[0]
        if domain != self._trust_domain:
            raise WorkloadIdentityError("SPIFFE trust domain mismatch")
        return uri

    def server_context(self, certfile: str, keyfile: str) -> ssl.SSLContext:
        """mTLS server context: require + verify the client cert against CA."""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile, keyfile)
        ctx.load_verify_locations(cadata=self._ca_pem.decode("ascii"))
        # Chain verification stays ON (CERT_REQUIRED against the trusted CA).
        ctx.verify_mode = ssl.CERT_REQUIRED
        # SPIFFE workload identity is a URI SAN, not a DNS hostname; identity
        # is bound by verify_peer (chain + trust domain), so DNS hostname
        # matching is intentionally off -- cert verification is NOT disabled.
        ctx.check_hostname = False
        return ctx

    def client_context(self, certfile: str, keyfile: str) -> ssl.SSLContext:
        """mTLS client context: present the workload cert, verify server."""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile, keyfile)
        ctx.load_verify_locations(cadata=self._ca_pem.decode("ascii"))
        # Verify the server chain against the CA; SPIFFE URI SAN identity is
        # checked by verify_peer, so DNS hostname matching is off (not cert
        # verification).
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_REQUIRED
        return ctx
