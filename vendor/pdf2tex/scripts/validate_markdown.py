#!/usr/bin/env python3
"""Fast structural QA for merged Markdown before LaTeX conversion."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
HTML_IMAGE_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.I)

# 2026-12 增强：以下四类问题能编译但会渲染成豆腐块/错位，原版未检查
EXOTIC_SPACE = re.compile(r"[\u2000-\u200A\u202F\u205F\u00A0]")
CIRCLED = re.compile(r"[\u2460-\u2473\u2160-\u217F]")
MATH_ALNUM = re.compile(r"[\U0001D400-\U0001D7FF]")
CJK_IN_MATH_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")
TEXT_CMD = re.compile(r"\\(?:text|mbox|textrm|textbf|textit|operatorname)\s*\{")


def text_spans(s: str):
    """\\text{...}/\\mbox{...} 的内容区间：这些位置出现中文合法（ctex 切回正文字体）。"""
    out = []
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


def strip_code(markdown: str) -> str:
    return re.sub(r"```.*?```", "", markdown, flags=re.S)


def image_report(markdown: str, base_dir: Path) -> dict[str, object]:
    refs = IMAGE_RE.findall(markdown) + HTML_IMAGE_RE.findall(markdown)
    missing: list[str] = []
    for ref in refs:
        path = base_dir / ref.split("#", 1)[0].split("?", 1)[0]
        if not path.is_file():
            missing.append(ref)
    return {
        "image_refs": len(refs),
        "missing_image_refs": missing[:100],
        "missing_image_count": len(missing),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("markdown", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()

    markdown = args.markdown.read_text(encoding="utf-8", errors="replace")
    clean = strip_code(markdown)
    replacements = markdown.count("\ufffd")
    math_block_count = clean.count("$$") // 2
    unbalanced_math_blocks = clean.count("$$") % 2
    inline_dollar_pairs = 0
    inline_unbalanced = 0
    outside_blocks = re.sub(r"\$\$.*?\$\$", "", clean, flags=re.S)
    dollars = re.findall(r"(?<!\\)\$", outside_blocks)
    inline_dollar_pairs = len(dollars) // 2
    inline_unbalanced = len(dollars) % 2

    # 数学环境内出现中文 -> LaTeX 必出 tofu（实测 \mathrm{kg/kg 干空气}）
    spans = [m.span() for m in re.finditer(r"\$\$.*?\$\$|\$[^$\n]*\$", markdown, flags=re.S)]

    def _in_math(pos: int) -> bool:
        return any(a <= pos < b for a, b in spans)

    _allowed = text_spans(markdown)

    def _bad(pos: int) -> bool:
        if not any(a <= pos < b for a, b in spans):
            return False
        return not any(a <= pos < b for a, b in _allowed)

    cjk_in_math = [m.group(0) for m in CJK_IN_MATH_RE.finditer(markdown) if _bad(m.start())]
    exotic_spaces = len(EXOTIC_SPACE.findall(markdown))
    circled = len(CIRCLED.findall(markdown))
    math_alnum = len(MATH_ALNUM.findall(markdown))
    bom = markdown.startswith("\ufeff")

    report = {
        "markdown": str(args.markdown.resolve()),
        "chars": len(markdown),
        "lines": markdown.count("\n") + 1,
        "replacement_chars": replacements,
        "math_block_count": math_block_count,
        "unbalanced_math_blocks": unbalanced_math_blocks,
        "inline_dollar_pairs": inline_dollar_pairs,
        "unbalanced_inline_math": inline_unbalanced,
        "bom": bom,
        "exotic_spaces": exotic_spaces,
        "circled_numerals": circled,
        "math_alphanumerics": math_alnum,
        "cjk_in_math": len(cjk_in_math),
        "cjk_in_math_samples": cjk_in_math[:10],
        **image_report(markdown, args.markdown.parent),
    }
    passed = (
        replacements == 0
        and unbalanced_math_blocks == 0
        and inline_unbalanced == 0
        and report["missing_image_count"] == 0
        and len(cjk_in_math) == 0
    )
    report["passed"] = passed
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(
        "---- validate_markdown ----\n"
        f"markdown : {report['markdown']}\n"
        f"passed   : {report['passed']}\n"
        f"math     : blocks={math_block_count} unbalanced={unbalanced_math_blocks} "
        f"inline_pairs={inline_dollar_pairs} inline_unbalanced={inline_unbalanced}\n"
        f"hygiene  : bom={bom} exotic_spaces={exotic_spaces} circled={circled} "
        f"math_alnum={math_alnum} cjk_in_math={len(cjk_in_math)}\n"
        f"images   : refs={report['image_refs']} missing={report['missing_image_count']}"
    )
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
