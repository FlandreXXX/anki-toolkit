# 参与 Anki Toolkit 开发

[English](../../CONTRIBUTING.md) · [Русский](CONTRIBUTING.ru.md) · **简体中文**

[文档](../../docs/README.md) · [架构](../../docs/architecture.md)

俄文文档是规范来源，简体中文翻译可能滞后。本次更新了中文页面的导航和 CI 平台说明，未全面复核译文正文。[当前俄文原文](CONTRIBUTING.ru.md) · [本次导航更新前的俄文原文](https://github.com/FlandreXXX/anki-toolkit/blob/6bbfb2f0a4971ecae8a4529d664c33da66523ff7/docs/i18n/CONTRIBUTING.ru.md) · [CI 平台说明依据的俄文原文](https://github.com/FlandreXXX/anki-toolkit/blob/e68cb2b75c6b6ff410c4d66c0eb3cda108dd518d/docs/i18n/CONTRIBUTING.ru.md) · [英文用户指南](en/README.md)。本页技术指南链接仍指向俄文原文；架构和测试指南目前仅提供俄文。

Anki Toolkit 是一个 Python 软件包，包含共用的核心模块、CLI，以及运行在 Anki 桌面版中的 Svelte 界面。初次参与项目开发时，无需安装 Anki 或使用个人牌组：大部分检查都使用合成测试数据。

## 搭建开发环境

开发环境需要 Git、Python 3.13（开发使用的版本）和 [uv](https://docs.astral.sh/uv/)；构建插件界面还需要 Node.js 24 和 pnpm 12.26.0。软件包最低要求 Python 3.13。具体依赖和工具版本以 [pyproject.toml](../../pyproject.toml)、[uv.lock](../../uv.lock)、[`frontend/package.json`](../../frontend/package.json) 和 [pnpm-lock.yaml](../../frontend/pnpm-lock.yaml) 为准。

```console
git clone https://github.com/FlandreXXX/anki-toolkit.git
cd anki-toolkit
uv lock --check
uv sync --locked --group visual
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend check
pnpm --dir frontend build
```

`uv sync` 会创建 `.venv`，以可编辑模式安装项目，并安装开发依赖组（Ruff、Pyright、pytest 和 pytest-benchmark）；指定 `--group visual` 时，还会安装 Playwright 和 Pillow。Vite 构建会在 `src/anki_toolkit/resources/configuration/` 中生成资源。请修改 `frontend/src/` 中的源文件，而不是构建生成的文件。

## 从哪里着手修改

| 任务 | 对应模块 |
| --- | --- |
| 配置结构（Schema）、错误和路径 | [core](../../src/anki_toolkit/core) 和[配置文档](../../docs/configuration.md) |
| CLI 命令和序列化 | [cli](../../src/anki_toolkit/cli) 和 [CLI 命令参考](../../docs/cli.md) |
| 词典来源、导入、查询和恢复 | [dictionaries](../../src/anki_toolkit/dictionaries) |
| 读音、音拍和音高曲线 | [modules/pitch_accent](../../src/anki_toolkit/modules/pitch_accent) |
| 原生窗口和桥接层 | [anki](../../src/anki_toolkit/anki) |
| 界面样式和交互 | [`frontend/src`](../../frontend/src) |
| 回归测试和集成测试 | [tests](../../tests)、[tests/e2e](../../tests/e2e) |

从入口追踪调用链，找到负责相应逻辑的模块。不要将语言分析逻辑或 SQLite 操作移入 UI。修改对外行为时，请同步更新相应文档和测试。

## 运行检查

```console
uv run --group visual ruff format --check
uv run --group visual ruff check
uv run --group visual pyright
uv run --group visual pytest
```

以上是标准的 Python 检查。CI 还会检查并构建 Web 界面，在 Ubuntu 和 Windows 上安装并验证构建生成的 wheel 包，并在 Linux 上运行 Chromium 功能测试场景。macOS arm64 的原生验收因 GitHub Actions 运行器不稳定而暂时停用。实际执行的命令和当前测试矩阵见 [CI 配置](https://github.com/FlandreXXX/anki-toolkit/blob/main/.github/workflows/ci.yml)。常规单元测试无需个人牌组、无需在测试期间联网，也无需 Docker。

涉及语言分析逻辑、词典或迁移的修改，请参照[分析测试和端到端测试](../../docs/pitch-accent-testing.md)；涉及界面的修改，请参照 [Chromium 和 Anki 原生环境测试](../../docs/visual-testing.md)。在 Anki 中使用 APKG 文件进行实际测试、截取界面图像以及运行基准测试，均需单独执行；pytest 通过并不代表这些检查已经完成。

## 构建发行包

按照开发环境一节中的步骤构建 Web 界面后，运行：

```console
uv build
```

`dist/` 目录中会生成 wheel 包和源码发行包（sdist）。`pyproject.toml` 中固定了 Hatchling 的版本，但仅锁定一个构建依赖的版本，并不意味着其传递依赖能够实现逐位一致的可复现构建。请在源码工作副本之外的目录中验证已安装的软件包。例如，在 PowerShell 中将 `$wheel` 设为实际 wheel 文件的绝对路径：

```powershell
$verify = Join-Path ([IO.Path]::GetTempPath()) "anki-verify-$([guid]::NewGuid())"
$requirements = "$verify-requirements.txt"
uv venv --no-project --python 3.13 $verify
uv export --locked --no-dev --no-emit-project --format requirements-txt --output-file $requirements
uv pip sync --python $verify --require-hashes $requirements
uv pip install --python $verify --no-index --no-deps $wheel
Push-Location ([IO.Path]::GetTempPath())
try {
    & (Join-Path $verify 'Scripts/python.exe') -m anki_toolkit --version
    & (Join-Path $verify 'Scripts/anki-toolkit.exe') config show --json
} finally {
    Pop-Location
}
```

在 POSIX 系统上，请使用 `bin/python` 和 `bin/anki-toolkit`。CI 还会核对源码、已安装模块、包元数据和两个 CLI 入口中的版本是否一致，执行端到端 JSON 读写检查，并验证界面资源和词典的 Schema 文件是否存在。若修改发行包的内容，请检查两个归档文件的实际内容（例如运行 `python -m zipfile -l WHEEL` 和 `python -m tarfile -l SDIST`，将占位符替换为实际文件路径）。源码发行包包含文档、Web 界面源码和测试；wheel 包包含 Python 软件包及构建好的资源，而不是整个工作副本。如何通过 wheel 安装到 Anki，请参阅[安装指南](../../docs/installation.md#подключение-anki-desktop)。

## 如何提交修改

在本地仓库副本或派生仓库（fork）中创建独立分支。每次修改聚焦一项任务，必要时添加验证可观察行为的测试，并执行适用的检查。向[项目仓库](https://github.com/FlandreXXX/anki-toolkit)提交 Pull Request，说明修改原因、具体内容、实际执行的检查以及存在的限制。请勿提交个人 APKG 文件、用户词典、临时报告、环境依赖或自动生成的资源。

项目版本由 `src/anki_toolkit/_version.py` 定义，请勿引入第二个可编辑的版本来源。修改必须保持现有接口兼容，或明确说明不兼容之处。本项目采用 [AGPL-3.0-or-later](../../LICENSE) 许可证；外部词典数据的使用条款见[单独说明](../../docs/dictionaries.md#источники-и-обновления)。
