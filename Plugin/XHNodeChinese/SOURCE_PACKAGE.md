# 虚幻翻译插件 0.2.19 · 编译源码 r4

一般用户：解压管理器 1.0.20，选择工程和 UE，点击「自动适配并安装」。有匹配包直接使用，没有时自动使用随包源码适配。

使用旧版管理器时，在「引擎编译 → 高级设置 → 插件源码包」选择 `XHNodeChinese-0.2.19-source-r4.zip`，不用解压。

本包修复个人词库漏检，补充了 Niagara 标签与参数。安装请保留 Content/Python/xh_node_chinese/dictionary-sources.json，投稿时会按它核实来源。原生组件沿用 0.2.17 的源码，源配置修订号仍为 r4。

## 保留的编译兼容修复

优先复用所选完整 SDK 自带的 `UnrealBuildTool.dll`，通过该 SDK 的 `GetDotnetPath.bat` 选择内置 .NET，避免仅生成插件配置就重新编译引擎 C# 构建工具。现成工具缺失或不完整时保留引擎原构建入口。

如果仍出现 `Your Windows doesn't fully support CET`，安装适用的 Windows 更新并重启后重试；公司电脑不能自行更新时请联系 IT。也可以使用与目标 UE 文件指纹完全一致的预编译插件包。同为 5.8.3 不代表定制引擎一定适配。

本包不包含个人词库、个人长文本、API 配置、缓存或预编译 DLL。编译成功后仍需在目标引擎的独立工程验证。
