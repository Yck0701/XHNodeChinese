"""Only migrate hash-identified old source distributions to the bundled fix."""
from pathlib import Path
import json
import tempfile
import unittest
import zipfile
import auto_setup as setup
import manager_core as core


class SourceSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.base=self.root/'manager'
        self.release=self.base/'release'
        self.release.mkdir(parents=True)

    def archive(self, path, revision, version='0.2.16', custom=False):
        path.parent.mkdir(parents=True,exist_ok=True)
        with zipfile.ZipFile(path,'w') as z:
            files={'XHNodeChinese.uplugin':json.dumps({'VersionName':version}),
                   'Tools/build-config.json':json.dumps({'compiler_selection':'ubt_response_file','source_revision':revision}),
                   'Tools/build_bridge.py':'for relative in ("Source/Test.h",):\n    pass\n',
                   'Tools/msvc_toolchain.py':'', 'Tools/ubt_configuration.py':'',
                   'Source/SlateBridge/Bridge.cpp':'', 'Source/SlateBridge/ModuleIndex.cpp':''}
            if custom:files['CUSTOM.md']='user changes'
            for name,data in files.items():z.writestr('XHNodeChinese/'+name,data)
        return path

    def bundle(self, replaces=(), version='0.2.16'):
        path=self.archive(self.release/'plugin-source-r4.zip',4,version)
        core.write_json(self.release/'manifest.json',{'source':{
            'url':path.name,'sha256':core.digest(path),'version':version,'replaces_sha256':list(replaces)}})
        return str(path.resolve())

    def discover(self, saved=''):
        return setup.discover_source(saved,self.base,self.root/'state',self.root/'out')

    def test_old_official_source_is_upgraded_even_when_saved(self):
        old=self.archive(self.root/'old-source.zip',2)
        new=self.bundle([core.digest(old)])
        self.assertEqual(self.discover(str(old))['path'],new)

    def test_custom_source_selection_is_preserved(self):
        old=self.archive(self.root/'custom-source.zip',2,custom=True)
        self.bundle(['0'*64])
        self.assertEqual(self.discover(str(old))['path'],str(old.resolve()))

    def test_known_source_migrates_to_new_plugin_version(self):
        old=self.archive(self.root/'old-source.zip',4)
        new=self.bundle([core.digest(old)],version='0.2.17')
        self.assertEqual(self.discover(str(old))['path'],new)

    def test_cross_version_custom_source_is_preserved(self):
        custom=self.archive(self.root/'custom-source.zip',4,custom=True)
        self.bundle(['0'*64],version='0.2.17')
        self.assertEqual(self.discover(str(custom))['path'],str(custom.resolve()))

    def test_newer_selected_plugin_is_preserved(self):
        new=self.archive(self.root/'new-source.zip',1,version='0.2.17')
        self.bundle([core.digest(new)])
        self.assertEqual(self.discover(str(new))['path'],str(new.resolve()))

    def test_clean_install_finds_hash_verified_bundled_source(self):
        new=self.bundle()
        self.assertEqual(self.discover()['path'],new)

    def test_tampered_bundle_is_never_used(self):
        new=Path(self.bundle())
        with new.open('ab') as f:f.write(b'tampered')
        self.assertIsNone(self.discover())

    def test_r4_without_helper_is_rejected(self):
        path=self.archive(self.root/'broken-source.zip',4)
        with zipfile.ZipFile(path) as z:data={n:z.read(n) for n in z.namelist() if not n.endswith('/ubt_configuration.py')}
        with zipfile.ZipFile(path,'w') as z:
            for name,value in data.items():z.writestr(name,value)
        with self.assertRaisesRegex(ValueError,'UBT'):setup.source_info(path)


if __name__=='__main__':unittest.main()
