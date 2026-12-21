# -*- coding: utf-8 -*-
"""Envelope-cipher unit tests (I05), infrastructure-independent.

Prove AES-256-GCM envelope round-trip, tamper/wrong-key fail-closed,
key-version binding, and that neither the sealed fields nor any error message
ever carries the plaintext secret. Needs only ``cryptography`` (B06-frozen),
no database.
"""

from __future__ import annotations

import os

import pytest

from dashscope_agenticx_platform.security.envelope import (
    EnvelopeCipher,
    VaultError,
    VaultKeyError,
)

SECRET = "sk-live-超机密-token-0123456789"


def _cipher(kek_id: str = "kek-1") -> EnvelopeCipher:
    return EnvelopeCipher(os.urandom(32), kek_id)


def test_round_trip_preserves_plaintext():
    cipher = _cipher()
    sealed = cipher.seal(SECRET)
    assert cipher.open(sealed) == SECRET


def test_sealed_fields_never_contain_plaintext():
    cipher = _cipher()
    sealed = cipher.seal(SECRET)
    blob = b"".join(v for v in sealed.values() if isinstance(v, bytes))
    assert SECRET.encode("utf-8") not in blob
    assert "secret" not in sealed
    assert set(sealed) == {
        "kek_id",
        "wrapped_dek",
        "dek_nonce",
        "ciphertext",
        "nonce",
    }


def test_each_seal_uses_fresh_dek_and_nonce():
    cipher = _cipher()
    a = cipher.seal(SECRET)
    b = cipher.seal(SECRET)
    assert a["ciphertext"] != b["ciphertext"]
    assert a["wrapped_dek"] != b["wrapped_dek"]
    assert a["nonce"] != b["nonce"]


def test_tampered_ciphertext_fails_closed():
    cipher = _cipher()
    sealed = cipher.seal(SECRET)
    bad = dict(sealed)
    bad["ciphertext"] = (
        bytes([sealed["ciphertext"][0] ^ 0xFF]) + sealed["ciphertext"][1:]
    )
    with pytest.raises(VaultError) as exc:
        cipher.open(bad)
    assert SECRET not in str(exc.value)


def test_tampered_wrapped_dek_fails_closed():
    cipher = _cipher()
    sealed = cipher.seal(SECRET)
    bad = dict(sealed)
    bad["wrapped_dek"] = (
        bytes([sealed["wrapped_dek"][0] ^ 0xFF]) + sealed["wrapped_dek"][1:]
    )
    with pytest.raises(VaultError):
        cipher.open(bad)


def test_wrong_kek_fails_closed():
    sealed = _cipher().seal(SECRET)
    other = EnvelopeCipher(os.urandom(32), "kek-1")
    with pytest.raises(VaultError):
        other.open(sealed)


def test_kek_version_mismatch_fails_closed():
    sealed = _cipher("kek-1").seal(SECRET)
    rotated = _cipher("kek-2")
    with pytest.raises(VaultKeyError):
        rotated.open(sealed)


def test_bad_kek_length_rejected():
    with pytest.raises(VaultError):
        EnvelopeCipher(os.urandom(16), "kek-1")


def test_empty_kek_id_rejected():
    with pytest.raises(VaultError):
        EnvelopeCipher(os.urandom(32), "")
