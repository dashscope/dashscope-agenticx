# -*- coding: utf-8 -*-
"""Envelope encryption for the credential vault (I05), cryptography AES-GCM.

A per-credential data key (DEK, AES-256) encrypts the secret; the DEK is itself
wrapped by a key-encryption key (KEK) supplied by the caller (env/KMS at deploy
time). Only the wrapped DEK and ciphertext are persisted -- the plaintext
secret and the unwrapped DEK never leave this module's ``open`` return value,
which is the TRUSTED sender path, never an API response or a log line.

Infrastructure-independent: importing this module needs only ``cryptography``
(the B06-frozen stack). The PostgreSQL persistence + RLS cross-tenant denial
live in :mod:`..identity.pg_vault`. Errors carry references only, never key
material or plaintext.
"""

from __future__ import annotations

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..contracts.errors import ContractError

_NONCE_BYTES = 12
_KEY_BYTES = 32


class VaultError(ContractError):
    """A vault operation failed; the message never carries key material."""

    code = "vault_error"


class VaultKeyError(VaultError):
    """The sealed record's KEK version does not match the loaded KEK."""

    code = "vault_key_mismatch"


class EnvelopeCipher:
    """AES-256-GCM envelope seal/open under a single caller-supplied KEK."""

    def __init__(self, kek: bytes, kek_id: str) -> None:
        if len(kek) != _KEY_BYTES:
            raise VaultError("KEK must be 32 bytes (AES-256)")
        if not kek_id:
            raise VaultError("kek_id is required for key-version binding")
        self._kek = AESGCM(kek)
        self.kek_id = kek_id

    def seal(self, plaintext: str) -> dict:
        """Return sealed fields (bytes); never returns the plaintext."""
        dek = os.urandom(_KEY_BYTES)
        dek_nonce = os.urandom(_NONCE_BYTES)
        wrapped_dek = self._kek.encrypt(dek_nonce, dek, None)
        nonce = os.urandom(_NONCE_BYTES)
        ciphertext = AESGCM(dek).encrypt(
            nonce,
            plaintext.encode("utf-8"),
            None,
        )
        return {
            "kek_id": self.kek_id,
            "wrapped_dek": wrapped_dek,
            "dek_nonce": dek_nonce,
            "ciphertext": ciphertext,
            "nonce": nonce,
        }

    def open(self, sealed: dict) -> str:
        """Decrypt for the trusted sender; fail-closed on tamper/key."""
        if sealed.get("kek_id") != self.kek_id:
            raise VaultKeyError("sealed KEK version does not match loaded KEK")
        try:
            dek = self._kek.decrypt(
                sealed["dek_nonce"],
                sealed["wrapped_dek"],
                None,
            )
            plaintext = AESGCM(dek).decrypt(
                sealed["nonce"],
                sealed["ciphertext"],
                None,
            )
        except (InvalidTag, KeyError) as exc:
            # InvalidTag = tampered ciphertext/wrapped DEK or wrong KEK.
            raise VaultError(
                "credential decryption failed (tamper or key)",
            ) from exc
        return plaintext.decode("utf-8")
