<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/branding/hero-dark.svg">
  <img src="../../docs/assets/readme/branding/hero-light.svg" width="720" alt="">
</picture>

# Anki Toolkit

[English](../../README.md) · [Русский](README.ru.md) · **简体中文**

**在 Anki 桌面版中查看日语音高重音和词频。**

查询日语单词的读音和音高重音，根据本地语料库评估词汇词频，自定义音高曲线的显示样式，并为本地词典添加自定义词条。

在 Anki 桌面版插件的配置窗口中使用这些功能。在普通字段中输入[音高重音查询](../../docs/pitch-accent.md#тональный-акцент-на-карточке-anki-desktop)；启用渲染时，查询必须填满整个字段。在普通或 `text:` 替换中，Toolkit 会显示解析后的读音，并在有可用音高重音时添加曲线。位置由模板决定。

[![CI](https://img.shields.io/github/actions/workflow/status/FlandreXXX/anki-toolkit/ci.yml?branch=main&label=CI&logo=githubactions&logoColor=white)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml)
[![CodeQL](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/github-code-scanning/codeql/badge.svg?branch=main)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/github-code-scanning/codeql)
[![pyproject.toml 中声明的最低 Python 版本](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fmain%2Fpyproject.toml&query=%24.project%5B%27requires-python%27%5D&label=Python&logo=python&logoColor=white&color=3776ab)](../../pyproject.toml)
[![核心模块和 CLI 的 CI 测试平台](https://img.shields.io/badge/CLI%20CI-Windows%20%7C%20Linux-informational)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml)
[![许可证](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fmain%2Fpyproject.toml&query=%24.project.license&label=license&color=blue)](../../LICENSE)
[![main 分支的最新提交](https://img.shields.io/github/last-commit/FlandreXXX/anki-toolkit/main)](https://github.com/FlandreXXX/anki-toolkit/commits/main)
[![AnkiWeb 下载量](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fbadges%2Fankiweb-downloads.json&label=AnkiWeb%20%E4%B8%8B%E8%BD%BD%E9%87%8F)](https://ankiweb.net/shared/info/2104278619)
[<img src="https://devin.ai/assets/askdeepwiki.png" alt="Ask DeepWiki" height="20">](https://deepwiki.com/FlandreXXX/anki-toolkit)

**[快速上手](#快速上手)** · [功能](#功能) · [界面](#界面) · [文档](#文档)

</div>

<p align="center">
  <a href="DONATE.zh-CN.md">
    <img
      src="../../docs/assets/readme/branding/support-development.svg"
      width="360"
      alt="支持 Anki Toolkit——捐赠以支持项目发展"
    >
  </a>
</p>

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/screenshots/zh-CN/analysis-dark.png">
  <img src="../../docs/assets/readme/screenshots/zh-CN/analysis-light.png" width="760" alt="单词查询窗口：输入 まゆげ{眉毛} 后显示匹配的音高重音、音高曲线及来源 kanjium · pitch1">
</picture>
</p>

<p align="center"><sub>单词查询：读音、各音拍的音高曲线及结果来源。Anki Toolkit 在 Anki 桌面版中的实际界面；截图会随 GitHub 主题切换。</sub></p>

## 功能

### 不仅能查读音，还能查看音高重音

<p align="center">
<img src="../../docs/assets/readme/features/pitch-accent.svg" width="560" alt="まゆげ 的音高曲线：音拍 ま 为高音，ゆ 和 げ 为低音">
</p>

<p align="center"><strong>ま 为高音，ゆ 和 げ 为低音。</strong></p>

在插件的自动模式下输入不带括号的写法，例如 `眉毛`；如需输入带括号的完整查询，请切换到原始查询模式，输入 `{眉毛}` 或 `まゆげ{眉毛}` 这样的准确写法与读音组合。Anki Toolkit 会查找可用读音，展示不同的音高重音形式，并用颜色区分各音拍的高低音。结果旁会注明数据来源；如果读音存在歧义，也可以手动指定。

### 日语词汇词频

按 0–100 分评估日语单词和表达式的常用程度。单词使用书面语料库 BCCWJ1 SUW 1.0 和口语语料库 CEJC 2022.09，表达式使用 Tatoeba 句子的初步估计。在“工具”→“词频”中可以使用带细化条件的“手动查询”、按笔记类型设置规则、扫描并填写字段和标签，以及手动处理有歧义或初步的结果。可以在用户词典中保存 0–100 的个人评分。请在“词典”中安装语料库，并从插件窗口安装 Sudachi；音高重音不需要它们。更多信息见[词频词典](../../docs/frequency.md)和[词频分析](../../docs/frequency-analysis.md)。

### 更多功能

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="../../docs/assets/readme/features/appearance.svg" width="320" alt=""><br>
      <strong>自定义显示样式</strong>
      <p>可调整高低音颜色、线条粗细、圆角、边距和缩放比例，并在保存前预览效果。</p>
    </td>
    <td width="50%" valign="top">
      <img src="../../docs/assets/readme/features/dictionaries.svg" width="320" alt=""><br>
      <strong>管理词典</strong>
      <p>Kanjium 提供音高重音数据，JMdict 提供读音和释义。支持安装、校验和更新词典。词典安装后，分析、查询和编辑词条均可离线完成。</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="../../docs/assets/readme/features/custom-entries.svg" width="320" alt=""><br>
      <strong>添加自定义词条</strong>
      <p>自行指定写法与读音的组合、音高曲线的不同变体及其排列顺序。</p>
    </td>
    <td width="50%" valign="top">
      <img src="../../docs/assets/readme/features/offline.svg" width="320" alt=""><br>
      <strong>离线使用</strong>
      <p>安装词典后，分析、查询和编辑词条均无需联网；另提供可用于脚本的独立 CLI，支持机器可读的 JSON 输出。</p>
    </td>
  </tr>
</table>

## 界面

截图显示中文界面，并随 GitHub 主题切换浅色和深色图片。

### 在插件窗口中调整音高曲线样式

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/screenshots/zh-CN/appearance-dark.png">
  <img src="../../docs/assets/readme/screenshots/zh-CN/appearance-light.png" width="760" alt="音高曲线设置：高低音颜色、线宽、圆角、文字间距和预览">
</picture>
</p>

<p align="center"><sub>浅色和深色主题下的同一组设置。保存后的外观设置也会用于卡片显示。两张截图均来自 Anki 桌面版；GitHub 会显示与当前主题对应的图片。</sub></p>

### 词典与自定义词条

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/screenshots/zh-CN/dictionaries-dark.png">
  <img src="../../docs/assets/readme/screenshots/zh-CN/dictionaries-light.png" width="760" alt="词典页面：JMdict 以及 BCCWJ1 SUW、CEJC SUW、Tatoeba 词频语料库的安装状态和详情按钮">
</picture>
</p>

列表中会显示各词典来源及其安装状态，包括词频语料库和用户词典；此处的操作会立即生效。可在“我的词条”中添加和编辑自定义词条。

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/screenshots/zh-CN/editor-dark.png">
  <img src="../../docs/assets/readme/screenshots/zh-CN/editor-light.png" width="760" alt="词条编辑器：写法 猫、读音 ねこ、词频 65、单位“单词”、一个音高模式，以及“添加模式”“取消”“保存词条”按钮">
</picture>
</p>

<p align="center"><sub><a href="../../docs/assets/readme/README.md">截图来源、运行环境与限制</a>。</sub></p>

## 快速上手

**[查看安装指南 →](../../docs/installation.md)**

Anki Desktop 的最低支持版本和主要测试稳定版本由单独的[桌面验收固定值](../../tests/e2e/desktop/pyproject.toml)和插件清单确定。兼容性元数据允许较新的 Anki 版本加载插件，但在单独验收前不能保证兼容。主要固定版本由 Renovate 在发布冷却期后维护并手动合并，最低版本只根据验收结果调整。请先备份牌组集合、插件文件夹和任何外部词典目录，并在单独的 Anki 配置（profile）中试用插件。

1. 从兼容的 [GitHub 发布](https://github.com/FlandreXXX/anki-toolkit/releases)下载 `.ankiaddon` 和 `SHA256SUMS`，核对校验和后按照[安装说明](../../docs/installation.md#установка-и-обновление-дополнения)安装。
2. 启动 Anki，点击“同步”右侧的 **Anki Toolkit**；也可在“工具 → 插件”中选择 Anki Toolkit 并点击“配置”，打开同一窗口。在“词典”页面安装 Kanjium 和 JMdict。
3. 打开“词语分析”，切换到“原始查询”模式，输入 `まゆげ{眉毛}`，即可查看读音、音高曲线及数据来源。
4. 如需词频，请在“词典”中安装 BCCWJ1 SUW 和 CEJC SUW（表达式的初步估计还需要 Tatoeba），然后在“工具 → 词频”中安装 Sudachi。之后即可使用“手动查询”、按笔记类型设置规则，并在扫描后手动处理。

更习惯使用终端？[安装与首次 CLI 查询](../../docs/installation.md#первый-анализ-в-cli) · [CLI 命令参考](../../docs/cli.md)。

## 项目现状与发展方向

Anki Toolkit 是一套可扩展的 Anki 工具。日语音高重音是首个模块，项目未来并不局限于此。

| 现已支持 | 尚未实现 |
| --- | --- |
| Anki 桌面版配置窗口、自动字段渲染、可直接安装并可通过 Anki 标准方式安装和更新的 `.ankiaddon` 包、独立 CLI 和共享本地核心 | 移动端支持 |
| 读音与音高重音分析、基于本地语料库的单词和表达式词频、规则与批量处理笔记、手动处理、外观设置、词典及自定义词条 | 在 Anki 窗口中导入和导出个人词条（CLI 已支持） |

核心模块和 CLI 在 Windows 和 Linux 上进行 CI 测试；发布检查在这两个当前启用的平台上验证安装与更新。macOS arm64 的原生验收因 GitHub Actions 运行器不稳定而暂时停用，只有经所有者单独决定后才会重新启用。独立的 Linux 测试环境验证卡片渲染。是否兼容特定 Anki 版本取决于其内置的 Python 和 Qt 版本。核心模块要求 Python 3.13 或更高版本。下载词典和检查更新时需要联网。

## 文档

俄文文档是规范来源，并优先更新；英文翻译优先更新，简体中文可能滞后。本页已对照[当前俄文原文](README.ru.md)和[本次核对所用的不可变修订](https://github.com/FlandreXXX/anki-toolkit/blob/a923f0881ac227c6d1e862ef8a519793a8a6ac56/docs/i18n/README.ru.md)复核。下表中的用户指南链接仍指向俄文原文；英文版本见[英文用户指南](en/README.md)，语言政策见 [AGENTS.md](../../AGENTS.md#language-and-style)。架构和测试指南目前仅提供俄文。贡献指南提供英文、俄文和简体中文版本。

| 用户指南 | 开发者指南 |
| --- | --- |
| [全部文档](../../docs/README.md) | [架构](../../docs/architecture.md) |
| [安装](../../docs/installation.md) · [CLI](../../docs/cli.md) | [参与贡献](CONTRIBUTING.zh-CN.md) |
| [配置](../../docs/configuration.md) · [词典](../../docs/dictionaries.md) | [端到端测试](../../docs/pitch-accent-testing.md) · [视觉测试](../../docs/visual-testing.md) |
| [音高重音](../../docs/pitch-accent.md) · [自定义词条](../../docs/user-entries.md) | [反馈问题](https://github.com/FlandreXXX/anki-toolkit/issues) · [安全策略](SECURITY.zh-CN.md) |
| [词频词典](../../docs/frequency.md) · [词频分析](../../docs/frequency-analysis.md) | |

## 许可证

本项目采用 [AGPL-3.0-or-later](../../LICENSE) 许可证。第三方词典数据的使用条款和署名信息见[词典文档](../../docs/dictionaries.md)。

<p align="center">
<img src="../../docs/assets/readme/branding/logo.svg" width="48" alt="">
</p>
