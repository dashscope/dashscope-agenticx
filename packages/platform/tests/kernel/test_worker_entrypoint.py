# -*- coding: utf-8 -*-
"""Worker CMD fails closed instead of exiting 0 while the loop is unwired."""

from __future__ import annotations

import os
import subprocess
import sys

from dashscope_agenticx_platform import kernel


def test_main_refuses(capsys):
    assert kernel.main() == 2
    assert "not wired" in capsys.readouterr().err


def test_module_entrypoint_exits_non_zero():
    result = subprocess.run(
        [sys.executable, "-m", "dashscope_agenticx_platform.kernel"],
        capture_output=True,
        text=True,
        env=dict(os.environ),
        check=False,
    )
    assert result.returncode == 2
    assert "not wired" in result.stderr
