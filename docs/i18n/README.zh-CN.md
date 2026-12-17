<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/branding/hero-dark.svg">
  <img src="../../docs/assets/readme/branding/hero-light.svg" width="720" alt="">
</picture>

# Anki Toolkit

[English](../../README.md) · [Русский](README.ru.md) · **简体中文**

**在 Anki 桌面版中查看日语音高重音。**

查询日语单词的读音和音高重音，自定义音高曲线的显示样式，并为本地词典添加自定义词条。

目前，这些功能均在 Anki 桌面版的插件窗口中使用，暂不支持在卡片上自动显示音高曲线。

[![CI](https://img.shields.io/github/actions/workflow/status/FlandreXXX/anki-toolkit/ci.yml?branch=main&label=CI&logo=githubactions&logoColor=white)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml)
[![CodeQL](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/github-code-scanning/codeql/badge.svg?branch=main)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/github-code-scanning/codeql)
[![pyproject.toml 中声明的最低 Python 版本](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fmain%2Fpyproject.toml&query=%24.project%5B%27requires-python%27%5D&label=Python&logo=python&logoColor=white&color=3776ab)](../../pyproject.toml)
[![核心模块和 CLI 的 CI 测试平台](https://img.shields.io/badge/CLI%20CI-Windows%20%7C%20Linux-informational)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml)
[![许可证](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fmain%2Fpyproject.toml&query=%24.project.license&label=license&color=blue)](../../LICENSE)
[![main 分支的最新提交](https://img.shields.io/github/last-commit/FlandreXXX/anki-toolkit/main)](https://github.com/FlandreXXX/anki-toolkit/commits/main)
[<img src="https://devin.ai/assets/askdeepwiki.png" alt="Ask DeepWiki" height="20">](https://deepwiki.com/FlandreXXX/anki-toolkit)

**[快速上手](#快速上手)** · [功能](#功能) · [界面](#界面) · [文档](#文档)

</div>

<p align="center">
<img src="../../docs/assets/readme/screenshots/analysis.png" width="760" alt="单词查询窗口：输入 まゆげ{眉毛} 后显示匹配的音高重音、音高曲线及来源 kanjium · pitch1">
</p>

<p align="center"><sub>单词查询：读音、各音拍的音高曲线及结果来源。截图为 Anki Toolkit 0.7.2 在 Anki 桌面版中的实际界面。</sub></p>

## 功能

### 不仅能查读音，还能查看音高重音

<p align="center">
<img src="../../docs/assets/readme/features/pitch-accent.svg" width="560" alt="まゆげ 的音高曲线：音拍 ま 为高音，ゆ 和 げ 为低音">
</p>

<p align="center"><strong>ま 为高音，ゆ 和 げ 为低音。</strong></p>

输入单词，或指定准确的读音与写法组合，例如 `まゆげ{眉毛}`。Anki Toolkit 会查找可用读音，展示不同的音高重音形式，并用颜色区分各音拍的高低音。结果旁会注明数据来源；如果读音存在歧义，也可以手动指定。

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
      <p>Kanjium 提供音高重音数据，JMdict 提供读音和释义。支持安装、校验和更新词典。</p>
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
      <p>安装词典后，分析、查询和编辑词条均无需联网；另提供可用于脚本的独立 CLI。</p>
    </td>
  </tr>
</table>

## 界面

截图中的界面标签为俄文。下文保留相关插件页面的俄文名称，方便查找。

### 在插件窗口中调整音高曲线样式

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/screenshots/appearance-dark.png">
  <img src="../../docs/assets/readme/screenshots/appearance-light.png" width="760" alt="音高曲线设置：高低音颜色、线条粗细、圆角、边距和预览">
</picture>
</p>

<p align="center"><sub>浅色和深色主题下的同一组设置。颜色、线条粗细、圆角、边距和缩放比例仅作用于窗口内的预览和单词列表，不会修改 Anki 卡片模板。浅色截图来自 Anki 桌面版，深色截图来自 Chromium。</sub></p>

### 词典与自定义词条

<p align="center">
<img src="../../docs/assets/readme/screenshots/dictionaries-dark.png" width="620" alt="词典页面：显示 Kanjium 和 JMdict 的安装状态，并提供检查更新、完整性校验和恢复选项">
</p>

列表中会显示各词典来源及其安装状态，此处的操作会立即生效。可在“我的单词”（Мои слова）中添加和编辑自定义词条。

<p align="center">
<img src="../../docs/assets/readme/screenshots/editor-dark.png" width="640" alt="词条编辑器：写法 来客、读音 きゃく、两种音高曲线，以及添加变体和保存按钮">
</p>

<p align="center"><sub><a href="../../docs/assets/readme/README.md">截图来源、运行环境与限制</a>。</sub></p>

## 快速上手

**[查看安装指南 →](../../docs/installation.md)**

目前需要从构建好的软件包手动安装 Anki 桌面版插件，暂未提供可直接安装的 `.ankiaddon` 文件或 AnkiWeb 安装代码。首次试用时，请使用单独的 Anki 测试用户档案（profile）。

1. 按照[安装说明](../../docs/installation.md#подключение-anki-desktop)构建软件包并安装插件。
2. 打开“工具 → 插件”，根据在 `addons21` 中创建的文件夹名称选中已安装的插件，然后点击“配置”。在“词典”（Словари）页面安装 Kanjium 和 JMdict。
3. 打开“单词查询”（Проверка слов），输入 `まゆげ{眉毛}`，即可查看读音、音高曲线及数据来源。

更习惯使用终端？[安装与首次 CLI 查询](../../docs/installation.md#первый-анализ-в-cli) · [CLI 命令参考](../../docs/cli.md)。

## 项目现状与发展方向

Anki Toolkit 是一套可扩展的 Anki 工具。日语音高重音是首个模块，项目未来并不局限于此。

| 现已支持 | 尚未实现 |
| --- | --- |
| Anki 桌面版配置窗口、独立 CLI 和共用的本地核心模块 | 卡片上的自动渲染及 Anki 模板过滤器 |
| 读音与音高重音分析、样式设置、词典及自定义词条 | 自定义词条导入导出、可直接安装的 `.ankiaddon` 文件、版本发布及移动端支持 |

核心模块和 CLI 在 Windows 和 Linux 上进行 CI 测试；发布检查在这两个当前启用的平台上验证安装与更新。macOS arm64 的原生验收因 GitHub Actions 运行器不稳定而暂时停用，只有经所有者单独决定后才会重新启用。Anki 原生环境的测试则通过独立的 Linux 测试环境完成。是否兼容特定 Anki 版本取决于其内置的 Python 和 Qt 版本。核心模块要求 Python 3.13 或更高版本。下载词典和检查更新时需要联网。

## 文档

俄文文档是规范来源，英文翻译优先更新，简体中文翻译可能滞后。本次更新了中文页面的导航和 CI 平台说明，未全面复核译文正文。[当前俄文原文](README.ru.md) · [本次导航更新前的俄文原文](https://github.com/FlandreXXX/anki-toolkit/blob/6bbfb2f0a4971ecae8a4529d664c33da66523ff7/docs/i18n/README.ru.md) · [CI 平台说明依据的俄文原文](https://github.com/FlandreXXX/anki-toolkit/blob/e68cb2b75c6b6ff410c4d66c0eb3cda108dd518d/docs/i18n/README.ru.md) · [英文用户指南](en/README.md)。下表中的用户指南链接仍指向俄文原文；英文版本见英文用户指南。架构和测试指南目前仅提供俄文。贡献指南提供英文、俄文和简体中文版本。

| 用户指南 | 开发者指南 |
| --- | --- |
| [全部文档](../../docs/README.md) | [架构](../../docs/architecture.md) |
| [安装](../../docs/installation.md) · [CLI](../../docs/cli.md) | [参与贡献](CONTRIBUTING.zh-CN.md) |
| [配置](../../docs/configuration.md) · [词典](../../docs/dictionaries.md) | [端到端测试](../../docs/pitch-accent-testing.md) · [视觉测试](../../docs/visual-testing.md) |
| [音高重音](../../docs/pitch-accent.md) · [自定义词条](../../docs/user-entries.md) | [反馈问题](https://github.com/FlandreXXX/anki-toolkit/issues) · [安全策略](SECURITY.zh-CN.md) |

## 支持项目

<p align="center">
  <a href="DONATE.zh-CN.md">
    <img
      src="../../docs/assets/readme/branding/support-development.svg"
      width="360"
      alt="支持 Anki Toolkit——捐赠以支持项目发展"
    >
  </a>
</p>

## 许可证

本项目采用 [AGPL-3.0-or-later](../../LICENSE) 许可证。第三方词典数据的使用条款和署名信息见[词典文档](../../docs/dictionaries.md)。

<p align="center">
<img src="../../docs/assets/readme/branding/logo.svg" width="48" alt="">
</p>
