# 本地改动（相对上游 pdf2tex skill）

本目录原为只读 vendored 副本，约定“不改动，便于跟随上游升级”。2026-12 起，
**md/tex→pdf 这一层带本地补丁**，其余 OCR 组件仍保持上游原样。

同步前请先读本文件；重新同步上游时，以下改动会被覆盖。

## 改动清单

| 文件 | 状态 | 内容 |
|---|---|---|
| `scripts/md2pdf.py` | **新增** | 一条命令完成 Markdown → PDF：预检 → pandoc → XeLaTeX×2 → 门禁 → 交付 PDF + JSON 报告 |
| `scripts/validate_latex.py` | 加固 | `--passes N`（目录页码收敛）、`--strict`（缺字即失败）、`--max-overfull N`；报告新增 `overfull_count / overfull_worst_pt / underfull_count / passes`；控制台改 ASCII 摘要 |
| `scripts/validate_markdown.py` | 加固 | 新增 `bom / exotic_spaces / circled_numerals / math_alphanumerics / cjk_in_math`；`cjk_in_math` 会让 `passed=false`；控制台改 ASCII 摘要 |
| `SKILL.md` | 更新 | 新增 “Markdown to pandoc” 一键轨道、质量门禁第 3–6 条、Script map 的 `md2pdf.py` 条目 |

## 为什么改这四处

都来自真实故障，不是风格偏好：

1. **只编译一遍 → 目录未定，页数少 1–2 页**（实测报告 60 页、交付 61 页）。→ `--passes`。
2. **`passed` 只看“能否编译”**，有豆腐块（`.notdef`）仍返回 true。→ `--strict`。
3. **Overfull/Underfull 从不统计**，表格与长公式溢出页边只能人工 grep。→ 进报告并设阈值。
4. **打印非 ASCII JSON 在 Windows GBK 控制台崩溃**（实测 U+2001 触发 `UnicodeEncodeError`），把流水线打断在“报告已写、摘要未打印”一步。→ 改 ASCII 摘要，完整 JSON 仍写文件。
5. **`md2pdf.py`**：`pdf2tex_run.py` 只覆盖“扫描件 → 书”；自写讲义/笔记这类 “Markdown → PDF” 没有带门禁的一键入口，只能手敲三条命令 + 人工核对日志。

## 预检判定的边界

`cjk_in_math` 只对**会真的渲染成 tofu** 的位置报错：

- 裸中文出现在数学环境 → 失败
- `\mathrm{kg/kg 干空气}` 这类把中文塞进数学字体命令 → 失败
- `$\sigma_{\text{拉}}$` 这类 `\text{...}` / `\mbox{...}` 内的中文 → **合法**（ctex 会切回正文字体），不报

早期版本把第三类也判为失败，导致一篇正常文档报 106 处误报；已修正。

## 回归测试

`tests/test_skill_gates.py` 用 `tests/fixtures/gate/` 下四个用例锁定上述行为：

| 用例 | 期望 |
|---|---|
| `bad_cjk.md`（`\mathrm` 内中文） | 退出码 2，`preflight.cjk_in_math > 0` |
| `bad_space.md`（U+2001） | 自动修复，退出码 0，`sanitized_changes >= 1` |
| `bad_cmd.md`（未定义命令） | 退出码 1，门禁 FAIL |
| `bad_wide.md`（超宽公式） | 退出码 1，`gates.overfull == FAIL` |

运行：

```powershell
python -m pytest tests/test_skill_gates.py -q
```

## 重新同步上游的做法

1. 取上游 `scripts/validate_latex.py`、`scripts/validate_markdown.py`、`SKILL.md`，与本目录逐行比对；
2. 若上游已内置同等能力（例如也加了 `--passes`），删除本文件对应条目并采用上游版本；
3. **`md2pdf.py` 若无上游对应物，始终保留**；
4. 同步后必须跑 `tests/test_skill_gates.py`，全绿才算完成。
