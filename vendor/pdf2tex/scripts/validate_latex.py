#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compile LaTeX in an ASCII staging directory and emit a QA report.

2026-09 加固（原版两处缺陷）：
  - subprocess timeout 未捕获：编译卡死会抛 TimeoutExpired 直接崩溃整条流水线，
    而非作为一次失败上报。现在捕获并记 timed_out=true。
  - 缺字只是 .log 里的 warning：字形静默回退（tofu）时 returncode 仍为 0、
    errors 为空，于是 passed=true。现在解析 "Missing character" 行，把缺失字形
    与受影响字体量化进报告，供质量门判定（CJK 文档里非零即强烈 tofu 信号）。

2026-12 增强（md→pdf 流程实测出的四个缺口）：
  - `--passes N`：默认只编译一遍，目录/交叉引用未定，报告页数会比正式产物少
    1–2 页（实测 60 vs 61）。需要稳定页数时传 `--passes 2`。
  - `--strict`：缺字非零即判失败（原版 passed 只看“能否编译”，有豆腐块也算过）。
  - 统计 Overfull/Underfull：表格或长公式溢出页边在 .log 里只是 warning，
    原报告完全没提，得自己 grep。现在进报告并可 `--max-overfull N` 设门限。
  - 控制台输出改为 ASCII 摘要：原版 `print(json.dumps(..., ensure_ascii=False))`
    在 Windows GBK 控制台会抛 UnicodeEncodeError（实测 U+2001 触发），
    把整条流水线打断在“报告已写、摘要未打印”这一步。完整 JSON 仍在报告文件里。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import tempfile
import time
from collections import OrderedDict
from pathlib import Path

from pypdf import PdfReader

# 形如：Missing character: There is no 第 (U+7B2C) in font [lmroman10-regular]...
# （该行在 .log 里可能折行，但本正则在折行前即匹配完毕。）
GLYPH_RE = re.compile(
    r"Missing character: There is no (.) \(U\+([0-9A-Fa-f]+)\) in font \[([^\]]+)\]"
)
OVERFULL_RE = re.compile(r"Overfull \\hbox \(([\d.]+)pt too wide\)")
UNDERFULL_RE = re.compile(r"Underfull \\hbox")
ERROR_RE = re.compile(r"^! (.+)$", flags=re.M)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("tex", type=Path)
    parser.add_argument("output", type=Path, help="报告输出目录（不是文件名）")
    parser.add_argument("--passes", type=int, default=1,
                        help="xelatex 编译遍数；要稳定页数（含目录）用 2")
    parser.add_argument("--strict", action="store_true",
                        help="缺字/溢出非零即判失败")
    parser.add_argument("--max-overfull", type=int, default=None,
                        help="允许的 Overfull hbox 条数（配合 --strict 或单独使用）")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()

    tex = args.tex.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    if not tex.is_file():
        parser.error(f"TeX file not found: {tex}")

    passes = max(1, args.passes)
    with tempfile.TemporaryDirectory(prefix="pdf2tex-") as temporary:
        stage = Path(temporary)
        shutil.copy2(tex, stage / tex.name)
        images = tex.parent / "images"
        if images.is_dir():
            shutil.copytree(images, stage / "images", dirs_exist_ok=True)

        started = time.perf_counter()
        completed = None
        timed_out = False
        timeout_stdout = ""
        for _ in range(passes):
            try:
                completed = subprocess.run(
                    ["xelatex", "-interaction=nonstopmode", tex.name],
                    cwd=stage,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=args.timeout,
                )
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                timeout_stdout = exc.stdout or ""
                if isinstance(timeout_stdout, bytes):
                    timeout_stdout = timeout_stdout.decode("utf-8", "replace")
                break
        elapsed = round(time.perf_counter() - started, 3)

        stem = tex.stem
        log = stage / f"{stem}.log"
        pdf = stage / f"{stem}.pdf"
        log_text = ""
        if log.exists():
            shutil.copy2(log, args.output / log.name)
            log_text = log.read_text(encoding="utf-8", errors="replace")
        elif completed is not None:
            log_text = completed.stdout
        else:
            log_text = timeout_stdout
        pages = 0
        if pdf.exists():
            shutil.copy2(pdf, args.output / pdf.name)
            try:
                pages = len(PdfReader(str(pdf)).pages)
            except Exception:
                pages = 0

    errors = ERROR_RE.findall(log_text)
    glyph_hits = GLYPH_RE.findall(log_text)
    overfull = [float(x) for x in OVERFULL_RE.findall(log_text)]
    underfull = len(UNDERFULL_RE.findall(log_text))

    distinct_glyphs: "OrderedDict[str, str]" = OrderedDict()
    distinct_fonts: "OrderedDict[str, None]" = OrderedDict()
    for ch, cp, font in glyph_hits:
        distinct_glyphs.setdefault(ch, cp)
        distinct_fonts[font] = None

    returncode = completed.returncode if completed is not None else -1
    base_ok = (not timed_out) and returncode == 0 and not errors
    glyph_ok = (not args.strict) or not glyph_hits
    over_ok = args.max_overfull is None or len(overfull) <= args.max_overfull
    passed = base_ok and glyph_ok and over_ok

    notes = []
    if timed_out:
        notes.append(f"timed_out: compilation exceeded {args.timeout}s per pass.")
    if glyph_hits:
        notes.append(
            f"missing_glyph_count={len(glyph_hits)}: glyphs fall back to .notdef "
            "(tofu). For CJK material treat non-zero as a font-coverage failure; "
            "pass --strict to fail the gate."
        )
    if overfull:
        notes.append(
            f"overfull_hbox={len(overfull)} (worst {max(overfull)}pt): content "
            "overflows the text block; split long formulas or narrow tables."
        )
    if passes == 1:
        notes.append(
            "passes=1: page count excludes a resolved table of contents; "
            "use --passes 2 for the delivered page count."
        )

    report = {
        "tex": str(tex),
        "returncode": returncode,
        "passes": passes,
        "seconds": elapsed,
        "timed_out": timed_out,
        "preview_pdf_pages": pages,
        "error_count": len(errors),
        "errors": errors[:50],
        "missing_glyph_count": len(glyph_hits),
        "missing_glyphs": [
            {"char": ch, "codepoint": f"U+{cp.upper()}"}
            for ch, cp in list(distinct_glyphs.items())[:50]
        ],
        "missing_glyph_fonts": list(distinct_fonts.keys())[:20],
        "overfull_count": len(overfull),
        "overfull_worst_pt": max(overfull) if overfull else 0.0,
        "underfull_count": underfull,
        "strict": args.strict,
        "max_overfull": args.max_overfull,
        "passed": passed,
        "note": " ".join(notes) if notes else (
            "A preview PDF may exist despite errors; passed=false means manual "
            "review is required."
        ),
    }
    (args.output / "compile-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    # ASCII 安全摘要（GBK 控制台下也不会崩）
    print(
        "---- validate_latex ----\n"
        f"tex      : {report['tex']}\n"
        f"passed   : {report['passed']}\n"
        f"pages    : {report['preview_pdf_pages']} (passes={passes})\n"
        f"errors   : {report['error_count']}\n"
        f"glyphs   : {report['missing_glyph_count']}\n"
        f"overfull : {report['overfull_count']} (worst {report['overfull_worst_pt']}pt)\n"
        f"underfull: {report['underfull_count']}\n"
        f"report   : {args.output / 'compile-report.json'}"
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
