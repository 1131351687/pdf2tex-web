# pdf2tex-web

把 PDF 变成可编译的 LaTeX 项目和成品 PDF 的本地 Web 应用。

工作流来自 `pdf2tex` skill（MinerU OCR → 结构化修复 → Pandoc/XeLaTeX），
在两端各加了一层可选的大模型能力：

- **LLM 校对**：MinerU 产出的 Markdown 分块送给 OpenAI 兼容模型做 OCR 纠错
  （公式、表格、文字），结构校验不通过就回退原块。
- **LLM 编译修复**：XeLaTeX 报错时，把错误上下文和对应 TeX 片段交给模型生成
  `find/replace` 补丁，自动重编译，直到通过或达到轮次上限。

使用者只需要提供自己的 MinerU API token 和一个 OpenAI 兼容 API（DeepSeek、
OpenAI、Kimi、本地 vLLM 等）即可。

## 快速开始

```powershell
.\run.ps1
```

脚本会创建虚拟环境、安装依赖并启动服务，浏览器打开
<http://127.0.0.1:7860> 即可使用。

本机需要预先具备：

- Python 3.11+
- `pandoc`
- `xelatex`（TeX Live 或 MiKTeX，需带 `xeCJK` 与中文字体）

## 配置

界面右上角可填写并保存密钥，保存后写入项目根目录的 `.env`（已加入
`.gitignore`）。也可以直接复制 `.env.example` 为 `.env` 手工填写：

```dotenv
MINERU_API_TOKEN=
LLM_API_KEY=
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-chat
```

Token 获取：登录 <https://mineru.net/> 后在 API/Token 管理页面创建个人 token。

> `.env` 会以明文保存密钥，请勿提交到仓库或分享该文件。

## 输出

每个任务在 `data/jobs/<job_id>/` 下产出：

| 文件 | 说明 |
| --- | --- |
| `book/book.md` | MinerU 合并后的 Markdown |
| `book/book.compat.md` | 修复表格/公式后的 Markdown |
| `book/<name>.tex` | Pandoc 生成的 LaTeX 工程 |
| `book/<name>.pdf` | XeLaTeX 编译产物 |
| `run-summary.json` | 质量门字段、分段映射、耗时 |

## 目录结构

```text
app/                 FastAPI 后端与前端页面
vendor/pdf2tex/      vendored pdf2tex skill 脚本（md/tex→pdf 层带本地补丁，见 PATCHES.md）
tools/mock_services.py  本地假 MinerU / 假 LLM 服务，用于离线自测
tests/               pytest 用例
docs/INTERFACES.md   模块与 HTTP 接口契约
```

## Markdown → PDF 一键与质量门禁

除了「扫描件 → 书」的完整流水线，`vendor/pdf2tex/scripts/md2pdf.py` 提供
**自写 Markdown 直接出 PDF** 的带门禁入口（讲义、笔记、报告都适用）：

```powershell
python vendor/pdf2tex/scripts/md2pdf.py notes.md out/notes.pdf `
    --work-dir build --toc --toc-depth 2 `
    -V documentclass=ctexart -V geometry:a4paper -V geometry:margin=18mm
```

它按顺序做五件事：

1. **预检**（可自动修）：去 BOM、把 U+2000–200A/202F/205F/00A0 等不可见空格
   归一为普通空格；报告带圈数字、Unicode 数学字母、以及**数学环境内中文**。
   最后一类里，`\text{...}`/`\mbox{...}` 内的中文是合法的（ctex 会切回正文字体），
   只有裸中文或 `\mathrm{kg/kg 干空气}` 这类才判致命。
2. **pandoc** 生成 standalone TeX（`--resource-path` 指向 Markdown 所在目录）。
3. **XeLaTeX 两遍**，目录与页码收敛。
4. **门禁**：`errors == 0`、`missing_glyph_count == 0`、`overfull_hbox <= --max-overfull`
   （默认 0）。
5. **报告**：写出 `<pdf>.report.json`（预检计数、编译统计、逐项 gate 结论、页数），
   并打印 ASCII 摘要；退出码 2/1/0 分别表示预检致命、门禁失败、通过。

`validate_latex.py` 同步支持 `--passes N`、`--strict`（缺字即失败）、
`--max-overfull N`，并把 `overfull_count / overfull_worst_pt / underfull_count`
写进报告。

门禁行为由 `tests/test_skill_gates.py` 锁定（四个反例：数学内中文、不可见空格、
未定义命令、超宽公式），改动后请跑：

```powershell
python -m pytest tests/test_skill_gates.py -q
```

## 测试

```powershell
python -m pytest -q
```

## 许可与致谢

转换流程与脚本来自 `pdf2tex` skill 包；OCR 由 MinerU 提供。

## 并行开发记录

接口契约在 [docs/INTERFACES.md](docs/INTERFACES.md)，流水线、LLM 模块和前端的子代理任务书保存在 [docs/subagent-briefs/](docs/subagent-briefs/)。
