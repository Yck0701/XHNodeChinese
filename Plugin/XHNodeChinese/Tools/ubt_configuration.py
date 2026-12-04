"""Generate plugin configuration with the selected SDK's existing UBT.

Build.bat may rebuild UnrealBuildTool itself even with -SkipBuild. A complete
SDK already ships UBT, so use that binary and its own bundled DotNet selection.
No system runtime, Windows mitigation, or engine source file is changed here.
"""
from pathlib import Path
import subprocess


def _quoted(value):
    value = str(value)
    if any(c in value for c in '\r\n"%&|<>!^'):
        raise ValueError('编译路径或参数含有不支持的命令行字符：' + value)
    return '"' + value + '"'


def generate(sdk, work, arguments, log=print):
    sdk, work = Path(sdk).resolve(), Path(work).resolve()
    arguments = list(arguments)
    for value in (sdk, work, *arguments):
        _quoted(value)
    batch = sdk / 'Build/BatchFiles'
    ubt = sdk / 'Binaries/DotNET/UnrealBuildTool/UnrealBuildTool.dll'
    companions = [ubt, ubt.with_suffix('.runtimeconfig.json'), ubt.with_suffix('.deps.json')]
    setup = batch / 'GetDotnetPath.bat'
    if setup.is_file() and all(p.is_file() and p.stat().st_size for p in companions):
        # Use a local wrapper to call the engine's architecture/version selector.
        # Reset inherited selectors so a different UE's host is never reused.
        script = (
            '@echo off\nsetlocal\n'
            'set "UE_USE_SYSTEM_DOTNET="\n'
            'set "UE_DOTNET_VERSION="\n'
            'set "UE_DOTNET_DIR="\n'
            'call ' + _quoted(setup) + '\n'
            'if errorlevel 1 exit /b 999\n'
            'if not defined UE_DOTNET_DIR (\n'
            ' echo ERROR: Selected SDK did not provide its bundled DotNet path.\n'
            ' exit /b 999\n)\n'
            'if not exist "%UE_DOTNET_DIR%\\dotnet.exe" (\n'
            ' echo ERROR: Selected SDK is missing its bundled dotnet.exe.\n'
            ' exit /b 999\n)\n'
            '"%UE_DOTNET_DIR%\\dotnet.exe" ' + _quoted(ubt) + ' ' +
            ' '.join(_quoted(a) for a in arguments) + '\nexit /b %ERRORLEVEL%\n'
        )
        work.mkdir(parents=True, exist_ok=True)
        wrapper = work / 'run-prebuilt-ubt.cmd'
        # cmd.exe reads local batch files using the console code page. chcp 65001
        # applies only to this child and keeps Chinese/space-containing paths intact.
        wrapper.write_text('@chcp 65001 >nul\n' + script, encoding='utf-8')
        log('使用所选 SDK 自带的 UnrealBuildTool；跳过引擎工具的 C# 重编译。', flush=True)
        subprocess.run(['cmd.exe', '/d', '/c', str(wrapper)], cwd=sdk/'Source', check=True)
        return 'prebuilt'
    log('SDK 未提供完整的预编译 UnrealBuildTool，使用引擎原有构建入口。', flush=True)
    subprocess.run(['cmd.exe', '/d', '/c', str(batch/'Build.bat'), *map(str, arguments)],
                   cwd=sdk/'Source', check=True)
    return 'build-script'
