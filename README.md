# 虚幻翻译插件 · 源码仓库

此仓库已公开，用于维护插件与管理器源码。

- `Plugin/XHNodeChinese`：可构建的插件源码及已验证定制引擎二进制参考。
- `Manager`：更新器、共享词典及发布脚本源码。
- 说明、维护与下载入口：https://365.kdocs.cn/l/cpi4ASG5Izsi?source=wiki
- 自动更新文件仓库：https://github.com/Yck0701/XHNodeChinese-new

管理器 1.0.20 会自动取得经校验的编译源码，普通用户无需手动操作仓库。安装包由 `Manager/publish.py` 去除 C++ 源码和维护工具后生成。运行时 Python 脚本仍需随插件分发。

## 为另一引擎编译

推荐打开管理器 1.0.20，选择目标工程和 UE，点“自动适配并安装”。有匹配包直接使用；没有时自动获取源码、安装编译依赖、编译并安装。Windows 授权、重启和缺失的定制 SDK 仍需本人处理。手动源码包应以 XHNodeChinese 为包内根目录。新构建通过目标引擎验证后才能加入正式清单。

不要提交个人词典、原始长文本采集、API 密钥、Codex 连接配置或工作工程。这里的 User.csv 为空，共享译文单独维护在 Manager/shared。

安装与发布步骤见 Manager/README.md 和 Manager/PUBLISHING.md。

## 当前版本

管理器 1.0.20、插件 0.2.19、共享词库 2026.10.12.3。选择工程和 UE，点「自动适配并安装」即可复用已有包，或自动获取源码、安装 C++ 环境、编译并安装。管理器在原目录更新，原快捷方式继续有效。源码已公开。

安装说明与金山云下载：https://365.kdocs.cn/l/cpi4ASG5Izsi?source=wiki
版本附件与自动更新见 [0.2.19 下载页](https://github.com/Yck0701/XHNodeChinese-new/releases/tag/plugin-v0.2.19)。

插件 0.2.19 修复个人词库投稿漏检，新增 Niagara 来源，区分本地新增、可提交和来源待核实。见[投稿说明](docs/translation-and-contributions.md)。

插件 0.2.18 修复了自配 API 一条译文异常导致整批中断的问题。合格译文先导入，点击「任务进度／中断后继续」可查看异常原文与原因。手动继续时，已收到的有效结果和已补好的个人译文会直接复用。

本次增加编译源码 r4：优先使用所选 SDK 已有的 UnrealBuildTool，减少引擎 C# 工具重复构建；Windows CET 失败时显示更新系统并重启的处理步骤。本机编译验证通过，反馈用户电脑尚未实测。


1.0.20 / 插件 0.2.17：API 设置改为窗口，默认 2 路请求、合并导入和增量显示；个人词库可生成审阅包，经 GitHub 投稿去重审核后共享。具体操作见 [翻译与投稿](docs/translation-and-contributions.md)。
