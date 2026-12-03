#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""md2pdf: 一条命令把 Markdown 编译成通过门禁的 PDF。

补上 pdf2tex 原先缺失的一环：`pdf2tex_run.py` 只覆盖“扫描件 OCR → 书”，
自写讲义/笔记这类“Markdown → PDF”没有带门禁的一键入口，只能手敲
pandoc + xelatex 两遍 + 人工数日志。本脚本把它固定成：

    预检(可修) → pandoc → xelatex×N → 门禁 → 交付 PDF + JSON 报告

门禁（任一不过即非零退出）：
    errors == 0
    missing_glyph_count == 0        （CJK 文档里非零=豆腐块，可用 --allow-glyphs 放宽）
    overfull_hbox <= --max-overfull （默认 0）

预检项（都是实际踩过的坑）：
    BOM、非常规空白(U+2000–200A/202F/205F/00A0)、数学环境内中文、
    带圈数字 ①-⑳/Ⅰ-Ⅻ、Unicode 数学字母(U+1D400–1D7FF)

用法：
    python md2pdf.py book.md out/book.pdf --work-dir out --toc \
        --variable documentclass=ctexart --variable geometry:margin=18mm
    python md2pdf.py book.md out/book.pdf --strict-unicode --passes 2

退出码：0 全部通过；1 门禁失败；2 环境缺失或预检致命错误。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

GLYPH_RE = re.compile(
    r"Missing character: There is no (.) \(U\+([0-9A-Fa-f]+)\) in font \[([^\]]+)\]"
)
OVERFULL_RE = re.compile(r"Overfull \\hbox \(([\d.]+)pt too wide\)")
UNDERFULL_RE = re.compile(r"Underfull \\hbox")
ERROR_RE = re.compile(r"^! (.+)$", flags=re.M)

# 预检用
EXOTIC_SPACE = re.compile(r"[\u2000-\u200A\u202F\u205F\u00A0]")
CIRCLED = re.compile(r"[\u2460-\u2473\u2160-\u217F]")
MATH_ALNUM = re.compile(r"[\U0001D400-\U0001D7FF]")
MATH_SPAN = re.compile(r"\$\$.*?\$\$|\$[^$\n]*\$", flags=re.S)
CJK = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")


TEXT_CMD = re.compile(r"\\(?:text|mbox|textrm|textbf|textit|operatorname)\s*\{")


def text_spans(s: str) -> list[tuple[int, int]]:
    """`\\text{...}` / `\\mbox{...}` 等文本模式命令的内容区间。

    这些位置里出现中文是合法的（ctex 会切回正文字体）；真正会渲染成
    tofu 的是裸中文或 `\\mathrm{...}` 里的中文。
    """
    out: list[tuple[int, int]] = []
    for m in TEXT_CMD.finditer(s):
        i = m.end() - 1
        depth = 0
        for j in range(i, len(s)):
            if s[j] == "{":
                depth += 1
            elif s[j] == "}":
                depth -= 1
                if depth == 0:
                    out.append((i + 1, j))
                    break
    return out


def cjk_in_math_hits(md_text: str) -> list[str]:
    spans = [m.span() for m in MATH_SPAN.finditer(md_text)]
    allowed = text_spans(md_text)

    def bad(pos: int) -> bool:
        if not any(a <= pos < b for a, b in spans):
            return False          # 正文里的中文，正常
        return not any(a <= pos < b for a, b in allowed)

    return [m.group(0) for m in CJK.finditer(md_text) if bad(m.start())]


def preflight(md_text: str) -> dict:
    """静态预检。返回问题清单；不修改文本。"""
    cjk_in_math = cjk_in_math_hits(md_text)
    issues = {
        "bom": md_text.startswith("\ufeff"),
        "exotic_spaces": len(EXOTIC_SPACE.findall(md_text)),
        "circled_numerals": len(CIRCLED.findall(md_text)),
        "math_alphanumerics": len(MATH_ALNUM.findall(md_text)),
        "cjk_in_math": len(cjk_in_math),
        "cjk_in_math_samples": cjk_in_math[:10],
    }
    issues["fatal"] = issues["cjk_in_math"] > 0  # 数学环境内中文必出豆腐块
    return issues


def sanitize(md_text: str) -> tuple[str, int]:
    """安全修复：去 BOM、非常规空白→空格。返回(新文本, 改动数)。"""
    changed = 0
    if md_text.startswith("\ufeff"):
        md_text = md_text.lstrip("\ufeff")
        changed += 1
    md_text, n = EXOTIC_SPACE.subn(" ", md_text)
    return md_text, changed + n


def run(cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str, bool]:
    try:
        completed = subprocess.run(
            cmd,
            cwd=cwd,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )
        return completed.returncode, completed.stdout or "", False
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return -1, out, True


def main() -> int:
    parser = argparse.ArgumentParser(description="Markdown → PDF with quality gates")
    parser.add_argument("md", type=Path)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--work-dir", type=Path, default=None,
                        help="中间产物目录（默认 md 同级 build/）")
    parser.add_argument("--template", default=None, help="pandoc --template")
    parser.add_argument("-H", "--include-in-header", action="append", default=[],
                        metavar="FILE", help="pandoc -H 头文件，可重复")
    parser.add_argument("--toc", action="store_true")
    parser.add_argument("--toc-depth", default=None)
    parser.add_argument("--number-sections", action="store_true")
    parser.add_argument("--variable", "-V", action="append", default=[],
                        metavar="KEY=VALUE", help="传给 pandoc 的变量，可重复")
    parser.add_argument("--metadata", "-M", action="append", default=[],
                        metavar="KEY=VALUE")
    parser.add_argument("--passes", type=int, default=2,
                        help="xelatex 编译遍数（目录/交叉引用需 2 遍，默认 2）")
    parser.add_argument("--timeout", type=int, default=600, help="每遍编译超时秒")
    parser.add_argument("--max-overfull", type=int, default=0,
                        help="允许的 Overfull hbox 条数，默认 0")
    parser.add_argument("--allow-glyphs", action="store_true",
                        help="允许缺失字形（默认 CJK 文档下视为失败）")
    parser.add_argument("--keep-tex", action="store_true", help="保留 .tex/.log")
    parser.add_argument("--report", type=Path, default=None,
                        help="JSON 报告路径（默认 <pdf>.report.json）")
    parser.add_argument("--no-fix", action="store_true",
                        help="不做 BOM/空白自动修复，只报告")
    args = parser.parse_args()

    md = args.md.resolve()
    if not md.is_file():
        print(f"ERROR: markdown not found: {md}", file=sys.stderr)
        return 2
    for tool in ("pandoc", "xelatex"):
        if not shutil.which(tool):
            print(f"ERROR: {tool} not on PATH", file=sys.stderr)
            return 2

    work = (args.work_dir or (md.parent / "build")).resolve()
    work.mkdir(parents=True, exist_ok=True)

    raw = md.read_text(encoding="utf-8")
    issues = preflight(raw)
    fixed = 0
    text = raw
    if not args.no_fix:
        text, fixed = sanitize(raw)
    src = work / md.name
    src.write_text(text, encoding="utf-8")

    report: dict = {
        "markdown": str(md),
        "work_dir": str(work),
        "preflight": issues,
        "sanitized_changes": fixed,
        "pandoc": None,
        "compile": None,
        "gates": {},
        "passed": False,
    }

    if issues["fatal"]:
        report["gates"]["preflight"] = "FAIL: CJK inside math (would render as tofu)"
        _write_report(args, report)
        _summary(report)
        return 2

    # 1) pandoc → tex
    stem = md.stem
    tex = work / f"{stem}.tex"
    cmd = ["pandoc", str(src), "-s", "-o", str(tex),
           "--resource-path", str(md.parent)]
    if args.template:
        cmd += ["--template", args.template]
    for h in args.include_in_header:
        cmd += ["-H", h]
    if args.toc:
        cmd += ["--toc"]
        if args.toc_depth:
            cmd += ["--toc-depth", args.toc_depth]
    if args.number_sections:
        cmd += ["--number-sections"]
    for v in args.variable:
        cmd += ["-V", v]
    for m in args.metadata:
        cmd += ["-M", m]
    rc, out, timed = run(cmd, work, args.timeout)
    report["pandoc"] = {"returncode": rc, "timed_out": timed,
                        "stderr_tail": out[-2000:] if rc else ""}
    if rc != 0:
        report["gates"]["pandoc"] = f"FAIL: exit {rc}"
        _write_report(args, report)
        _summary(report)
        return 1

    # 2) xelatex × passes
    elapsed = 0.0
    for i in range(max(1, args.passes)):
        started = time.perf_counter()
        rc, out, timed = run(
            ["xelatex", "-interaction=nonstopmode", "-halt-on-error", tex.name],
            work, args.timeout,
        )
        elapsed += time.perf_counter() - started
        if timed:
            report["compile"] = {"returncode": -1, "timed_out": True,
                                 "pass": i + 1, "seconds": round(elapsed, 2)}
            report["gates"]["compile"] = "FAIL: timeout"
            _write_report(args, report)
            _summary(report)
            return 1
        if rc != 0 and i == args.passes - 1:
            # 最后一遍失败才算失败；前几遍可能因交叉引用未定而报错
            report["compile"] = {"returncode": rc, "timed_out": False,
                                 "pass": i + 1, "seconds": round(elapsed, 2),
                                 "stderr_tail": out[-3000:]}
            report["gates"]["compile"] = f"FAIL: exit {rc} on pass {i + 1}"
            _write_report(args, report)
            _summary(report)
            return 1

    log_path = work / f"{stem}.log"
    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else out
    errors = ERROR_RE.findall(log_text)
    glyphs = GLYPH_RE.findall(log_text)
    overfull = [float(x) for x in OVERFULL_RE.findall(log_text)]
    underfull = len(UNDERFULL_RE.findall(log_text))

    distinct_glyphs = {}
    fonts = []
    for ch, cp, font in glyphs:
        distinct_glyphs.setdefault(ch, f"U+{cp.upper()}")
        if font not in fonts:
            fonts.append(font)

    report["compile"] = {
        "returncode": 0, "timed_out": False, "passes": args.passes,
        "seconds": round(elapsed, 2),
        "error_count": len(errors),
        "errors": errors[:30],
        "missing_glyph_count": len(glyphs),
        "missing_glyphs": [{"char": c, "codepoint": p} for c, p in distinct_glyphs.items()][:30],
        "missing_glyph_fonts": fonts[:10],
        "overfull_count": len(overfull),
        "overfull_worst_pt": max(overfull) if overfull else 0.0,
        "underfull_count": underfull,
    }

    gates = {
        "errors": len(errors) == 0,
        "glyphs": len(glyphs) == 0 or args.allow_glyphs,
        "overfull": len(overfull) <= args.max_overfull,
    }
    report["gates"] = {k: ("PASS" if v else "FAIL") for k, v in gates.items()}
    report["passed"] = all(gates.values())

    pdf = work / f"{stem}.pdf"
    if pdf.exists():
        args.pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pdf, args.pdf)
        try:
            from pypdf import PdfReader
            report["pages"] = len(PdfReader(str(pdf)).pages)
        except Exception:
            report["pages"] = None
    else:
        report["gates"]["pdf"] = "FAIL: no PDF produced"
        report["passed"] = False

    if not args.keep_tex:
        for suffix in (".aux", ".out", ".toc", ".log"):
            p = work / f"{stem}{suffix}"
            if p.exists():
                p.unlink()

    _write_report(args, report)
    _summary(report)
    return 0 if report["passed"] else 1


def _write_report(args, report: dict) -> None:
    path = args.report or (args.pdf.with_suffix(".report.json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def _summary(report: dict) -> None:
    """ASCII 安全摘要：避免在 GBK 控制台打印非 ASCII JSON 时崩溃。"""
    c = report.get("compile") or {}
    lines = [
        "---- md2pdf ----",
        f"markdown : {report['markdown']}",
        f"passed   : {report['passed']}",
        f"pages    : {report.get('pages')}",
        f"preflight: bom={report['preflight']['bom']} "
        f"exotic_spaces={report['preflight']['exotic_spaces']} "
        f"cjk_in_math={report['preflight']['cjk_in_math']} "
        f"circled={report['preflight']['circled_numerals']} "
        f"math_alnum={report['preflight']['math_alphanumerics']}",
        f"fixed    : {report.get('sanitized_changes')}",
        f"compile  : rc={c.get('returncode')} passes={c.get('passes')} "
        f"sec={c.get('seconds')} errors={c.get('error_count')} "
        f"glyphs={c.get('missing_glyph_count')} overfull={c.get('overfull_count')} "
        f"worst={c.get('overfull_worst_pt')}pt underfull={c.get('underfull_count')}",
        "gates    : " + ", ".join(f"{k}={v}" for k, v in report["gates"].items()),
    ]
    print("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
