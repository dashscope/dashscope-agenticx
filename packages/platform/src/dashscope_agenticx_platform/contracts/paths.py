# -*- coding: utf-8 -*-
"""Single resolution point for the frozen ``contracts/`` registry.

The registry lives OUTSIDE the import package (it is a signed-out data tree,
never moved or renamed). A wheel therefore carries a byte-identical copy under
``dashscope_agenticx_platform/_resources/`` (copied at build time by
``setup.py``); this module is the only place that decides which copy is
authoritative, so no caller re-derives a path from ``__file__``.

Resolution order: explicit ``AGENTICX_CONTRACTS_DIR`` override, then the
packaged copy, then the in-tree checkout. A candidate is only accepted when
the sentinel files every caller reads are present — an existing but incomplete
directory is a broken copy, never a registry. An invalid override is an error
with NO fallback: a misconfigured deployment must not silently read a
different registry than the one it asked for.

The choice is made once per process. Callers cache what they load from it, so
switching registries half-way through a run would mix two contract sets; the
override is therefore start-up configuration.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from .errors import ContractError

_PACKAGED = Path(__file__).resolve().parents[1] / "_resources" / "contracts"
_IN_TREE = Path(__file__).resolve().parents[3] / "contracts"

# Sentinel files the loaders in this package read on every run.
_REQUIRED = (
    "manifest.json",
    "schemas/common/core.schema.json",
    "state_machines/M0-B.json",
    "state_machines/M0-D.json",
    "state_machines/M0-E.json",
)


class ContractsResourceMissing(ContractError):
    """No usable contracts registry could be resolved."""

    code = "contracts_resource_missing"


def _accept(base: Path) -> Path:
    """Return ``base`` when it holds a complete registry, else raise."""
    if not base.is_dir():
        raise ContractsResourceMissing(f"not a directory: {base}")
    missing = [name for name in _REQUIRED if not (base / name).is_file()]
    if missing:
        raise ContractsResourceMissing(
            f"incomplete contracts registry at {base}: missing "
            + ", ".join(missing),
        )
    return base


@lru_cache(maxsize=1)
def contracts_dir() -> Path:
    """The authoritative frozen contracts directory for this process."""
    override = os.environ.get("AGENTICX_CONTRACTS_DIR")
    if override:
        return _accept(Path(override))
    for base in (_PACKAGED, _IN_TREE):
        if base.is_dir():
            return _accept(base)
    raise ContractsResourceMissing(
        "no contracts registry: neither the packaged _resources copy nor "
        "the in-tree checkout exists",
    )
