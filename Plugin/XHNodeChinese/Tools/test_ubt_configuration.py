"""Regress rebuilding UBT on a Windows system where the C# compiler fails CET."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import ubt_configuration as ubt


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='xh-ubt-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sdk = self.root/'虚幻 引擎 (SDK)'/'Engine'
        self.work = self.root/'编译 工作目录'
        self.batch = self.sdk/'Build/BatchFiles'
        self.batch.mkdir(parents=True)
        (self.sdk/'Source').mkdir()
        (self.batch/'GetDotnetPath.bat').write_text('@echo off\n')
        (self.batch/'Build.bat').write_text('@echo off\n')
        self.binary = self.sdk/'Binaries/DotNET/UnrealBuildTool/UnrealBuildTool.dll'
        self.binary.parent.mkdir(parents=True)
        for suffix in ('.dll', '.runtimeconfig.json', '.deps.json'):
            self.binary.with_suffix(suffix).write_bytes(b'fixture')
        self.args = ['UnrealEditor', 'Win64', 'Development',
                     '-Project='+str(self.root/'工程 文件/Host.uproject'),
                     '-SkipBuild', '-NoUBA', '-UTF8Output']
        self.logs = []

    def generate(self):
        return ubt.generate(self.sdk, self.work, self.args, lambda s, **kw: self.logs.append(s))

    def test_complete_sdk_reuses_only_its_existing_ubt_and_host(self):
        with patch.object(ubt.subprocess, 'run') as run:
            self.assertEqual(self.generate(), 'prebuilt')
        run.assert_called_once()
        self.assertEqual(run.call_args.kwargs['cwd'], self.sdk/'Source')
        text = (self.work/'run-prebuilt-ubt.cmd').read_text(encoding='utf-8')
        self.assertIn(str(self.binary), text)
        self.assertIn(str(self.batch/'GetDotnetPath.bat'), text)
        self.assertIn('"%UE_DOTNET_DIR%\\dotnet.exe"', text)
        self.assertIn('set "UE_DOTNET_VERSION="', text)
        for arg in self.args:
            self.assertIn('"'+arg+'"', text)
        self.assertNotIn('dotnet build', text)
        self.assertNotIn('Build.bat', text)
        self.assertNotIn('Set-ProcessMitigation', text)

    def test_missing_or_empty_companion_uses_original_build_entry(self):
        companion = self.binary.with_suffix('.deps.json')
        for missing in (True, False):
            if missing:
                companion.unlink()
            else:
                companion.write_bytes(b'')
            with patch.object(ubt.subprocess, 'run') as run:
                self.assertEqual(self.generate(), 'build-script')
            self.assertEqual(run.call_args.args[0][3], str(self.batch/'Build.bat'))
            self.assertEqual(run.call_args.args[0][4:], self.args)

    def test_prebuilt_failure_is_preserved_without_rebuilding_engine(self):
        with patch.object(ubt.subprocess, 'run', side_effect=subprocess.CalledProcessError(7, 'UBT')) as run:
            with self.assertRaises(subprocess.CalledProcessError) as error:
                self.generate()
        self.assertEqual(error.exception.returncode, 7)
        run.assert_called_once()

    def test_shell_metacharacters_are_rejected_before_execution(self):
        for bad in ('&', '%', '!', '^', '\n', '"', '|', '<', '>'):
            self.args.append('-Project=path'+bad+'oops')
            with patch.object(ubt.subprocess, 'run') as run:
                with self.assertRaises(ValueError):
                    self.generate()
                run.assert_not_called()
            self.args.pop()


if __name__ == '__main__':
    unittest.main()
