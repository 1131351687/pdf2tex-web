"""门禁回归测试：vendor/pdf2tex/scripts/md2pdf.py 与 validate_markdown.py。

不依赖 MinerU、LLM、网络；只需要 pandoc 与 xelatex（缺失则整组跳过）。
这些用例对应 2026-12 加固时实测出的四类真实故障，防止后续改动把它们放回去。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "vendor" / "pdf2tex" / "scripts"
MD2PDF = SCRIPTS / "md2pdf.py"
VALIDATE_MD = SCRIPTS / "validate_markdown.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "gate"

needs_tex = pytest.mark.skipif(
    shutil.which("pandoc") is None or shutil.which("xelatex") is None,
    reason="需要 pandoc 与 xelatex",
)


def _md2pdf(md: Path, tmp: Path) -> tuple[subprocess.CompletedProcess, dict]:
    pdf = tmp / f"{md.stem}.pdf"
    proc = subprocess.run(
        [
            sys.executable,
            str(MD2PDF),
            str(md),
            str(pdf),
            "--work-dir",
            str(tmp / "work"),
            "-V",
            "documentclass=ctexart",
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    report_path = pdf.with_suffix(".report.json")
    report = (
        json.loads(report_path.read_text(encoding="utf-8"))
        if report_path.exists()
        else {}
    )
    return proc, report


@needs_tex
def test_cjk_in_math_is_fatal(tmp_path: Path) -> None:
    proc, report = _md2pdf(FIXTURES / "bad_cjk.md", tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert report["preflight"]["cjk_in_math"] > 0
    assert report["passed"] is False


@needs_tex
def test_exotic_space_is_sanitized(tmp_path: Path) -> None:
    proc, report = _md2pdf(FIXTURES / "bad_space.md", tmp_path)
    assert report["preflight"]["exotic_spaces"] >= 1
    assert report["sanitized_changes"] >= 1
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert report["passed"] is True


@needs_tex
def test_undefined_command_fails_gate(tmp_path: Path) -> None:
    proc, report = _md2pdf(FIXTURES / "bad_cmd.md", tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert report["passed"] is False
    assert any("FAIL" in str(v) for v in report["gates"].values())


@needs_tex
def test_overfull_fails_gate(tmp_path: Path) -> None:
    proc, report = _md2pdf(FIXTURES / "bad_wide.md", tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert report["gates"].get("overfull") == "FAIL"
    assert report["compile"]["overfull_count"] >= 1


def test_markdown_validator_flags_cjk_in_math(tmp_path: Path) -> None:
    out = tmp_path / "qa.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(VALIDATE_MD),
            str(FIXTURES / "bad_cjk.md"),
            "--report",
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["cjk_in_math"] > 0
    assert report["passed"] is False
    assert proc.returncode == 1
