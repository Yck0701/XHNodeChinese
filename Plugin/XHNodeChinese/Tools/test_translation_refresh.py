"""Refresh regression checks using a native-adapter double, never UE files."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Content/Python'))
from xh_node_chinese import bridge, core, personal


def normalize(source):
    return ' '.join(source.split()).lower().replace('：', ':')


class FakeDLL:
    def __init__(self):
        self.calls = []
        self.global_terms = {}
        self.graph_terms = {}
        self.legacy_terms = {}

    def XH_Clear(self):
        self.calls.append(('clear',))
        self.global_terms.clear()
        self.graph_terms.clear()
        self.legacy_terms.clear()

    def XH_Add(self, source, value):
        self.calls.append(('add', source, value))
        self.global_terms[normalize(source)] = value

    def XH_AddGraph(self, source, value):
        self.calls.append(('graph', source, value))
        self.graph_terms[normalize(source)] = value

    def XH_AddLegacy(self, source, value):
        self.calls.append(('legacy', source, value))
        self.legacy_terms[normalize(source)] = value

    def XH_Enable(self, enabled, bilingual):
        self.calls.append(('enable', bool(enabled), bool(bilingual)))


class TranslationRefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.plugin = Path(self.tmp.name) / 'Plugin'
        (self.plugin / 'Dictionaries').mkdir(parents=True)
        self.adapter = bridge.Bridge.__new__(bridge.Bridge)
        self.adapter.dll = FakeDLL()
        self.adapter.terms = {}
        self.write('User.csv', {})
        self.write('Base.csv', {'Sprite Size': '精灵尺寸'})

    def write(self, name, values, category=''):
        rows = [dict(zip(core.FIELDS, (s, t, '', '', category)))
                for s, t in values.items()]
        core.atomic_write(self.plugin / 'Dictionaries' / name, personal.encode(rows))

    def build(self, long_terms=None):
        self.adapter.rebuild(self.plugin, True, False, long_terms)
        self.adapter.dll.calls.clear()

    def assertMatchesRebuild(self, long_terms=None):
        expected = bridge.Bridge.__new__(bridge.Bridge)
        expected.dll = FakeDLL()
        expected.rebuild(self.plugin, True, False, long_terms)
        for field in ('global_terms', 'graph_terms', 'legacy_terms'):
            self.assertEqual(getattr(self.adapter.dll, field), getattr(expected.dll, field))
        for field in ('terms', 'personal', 'graph_terms', 'known_terms'):
            self.assertEqual(getattr(self.adapter, field), getattr(expected, field))

    def test_first_refresh_uses_full_initialization(self):
        self.assertEqual(self.adapter.refresh(self.plugin, True, False), 'full')
        self.assertEqual(self.adapter.dll.calls[0], ('clear',))
        self.assertMatchesRebuild()

    def test_safe_additions_do_not_clear_or_enable_again(self):
        self.build()
        self.write('User.csv', {'Particle Lifetime': '粒子生命周期'})
        self.assertEqual(self.adapter.refresh(self.plugin, True, False), 'incremental')
        self.assertFalse(any(c[0] in ('clear', 'enable') for c in self.adapter.dll.calls))
        self.assertIn(('legacy', 'Particle Lifetime', '粒子生命周期'), self.adapter.dll.calls)
        self.assertMatchesRebuild()

    def test_long_and_graph_only_additions_preserve_scope(self):
        self.build()
        self.write('Graph.csv', {'World Normal': '世界法线'}, 'Material')
        long_terms = {'This describes a material input.': '此处说明材质输入。'}
        self.assertEqual(self.adapter.refresh(self.plugin, True, False, long_terms), 'incremental')
        self.assertNotIn('world normal', self.adapter.dll.global_terms)
        self.assertEqual(self.adapter.dll.graph_terms['world normal'], '世界法线')
        self.assertEqual(self.adapter.known_terms['World Normal'], '世界法线')
        self.assertMatchesRebuild(long_terms)

    def test_unchanged_maps_only_apply_changed_enable_mode(self):
        self.build()
        self.assertEqual(self.adapter.refresh(self.plugin, True, False), 'unchanged')
        self.assertEqual(self.adapter.dll.calls, [])
        self.assertEqual(self.adapter.refresh(self.plugin, False, True), 'unchanged')
        self.assertEqual(self.adapter.dll.calls, [('enable', False, True)])
        self.adapter.dll.calls.clear()
        self.assertEqual(self.adapter.refresh(self.plugin, False, True), 'unchanged')
        self.assertEqual(self.adapter.dll.calls, [])

    def test_edit_or_removal_requires_full_rebuild(self):
        for replacement in ({'Sprite Size': '精灵大小'}, {}):
            with self.subTest(replacement=replacement):
                self.write('Base.csv', {'Sprite Size': '精灵尺寸'})
                self.build()
                self.write('Base.csv', replacement)
                self.assertEqual(self.adapter.refresh(self.plugin, True, False), 'full')
                self.assertEqual(self.adapter.dll.calls[0], ('clear',))
                self.assertMatchesRebuild()

    def test_normalized_collision_uses_full_and_personal_wins(self):
        for original, alias in (
            ('Sprite Size', 'sprite size'),
            ('Sprite Size', 'Sprite   Size'),
            ('Velocity: Speed', 'Velocity： Speed'),
        ):
            with self.subTest(alias=alias):
                self.write('Base.csv', {original: '共享翻译'})
                self.write('User.csv', {})
                self.build()
                self.write('User.csv', {alias: '个人翻译'})
                self.assertEqual(self.adapter.refresh(self.plugin, True, False), 'full')
                self.assertEqual(self.adapter.dll.global_terms[normalize(original)], '个人翻译')
                self.assertEqual(self.adapter.dll.graph_terms[normalize(original)], '个人翻译')
                self.assertMatchesRebuild()

    def test_new_variants_together_keep_full_rebuild_order(self):
        self.build()
        self.write('Shared.csv', {'New Label': '共享名称', 'NEW  LABEL': '共享别名'})
        self.write('User.csv', {'new label': '个人名称'})
        self.assertEqual(self.adapter.refresh(self.plugin, True, False), 'incremental')
        self.assertEqual(self.adapter.dll.global_terms['new label'], '个人名称')
        self.assertEqual(self.adapter.dll.graph_terms['new label'], '个人名称')
        self.assertMatchesRebuild()

    def test_personal_removal_restores_shared_and_removes_legacy_alias(self):
        self.write('User.csv', {'Sprite Size': '个人大小'})
        self.build()
        self.write('User.csv', {})
        self.assertEqual(self.adapter.refresh(self.plugin, True, False), 'full')
        self.assertEqual(self.adapter.dll.global_terms['sprite size'], '精灵尺寸')
        self.assertEqual(self.adapter.dll.legacy_terms, {})
        self.assertMatchesRebuild()

    def test_graph_scoped_edit_or_removal_requires_full_rebuild(self):
        for replacement in ({'Normal': '材质法线'}, {}):
            with self.subTest(replacement=replacement):
                self.write('Graph.csv', {'Normal': '法线'}, 'Material')
                self.build()
                self.write('Graph.csv', replacement, 'Material')
                self.assertEqual(self.adapter.refresh(self.plugin, True, False), 'full')
                self.assertNotIn('normal', self.adapter.dll.global_terms)
                self.assertMatchesRebuild()

    def test_namespaced_personal_entry_is_not_a_global_or_graph_override(self):
        self.build()
        row = dict(zip(core.FIELDS, ('Scoped Label', '局部译名', 'NodeNamespace', 'LabelKey', '')))
        core.atomic_write(self.plugin / 'Dictionaries/User.csv', personal.encode([row]))
        self.assertEqual(self.adapter.refresh(self.plugin, True, False), 'unchanged')
        self.assertNotIn('scoped label', self.adapter.dll.global_terms)
        self.assertNotIn('scoped label', self.adapter.dll.graph_terms)
        self.assertNotIn('Scoped Label', self.adapter.known_terms)
        self.assertMatchesRebuild()

    def test_rebuild_reuses_precomputed_maps(self):
        self.build()
        maps = ({'Sprite Size': '修改译文'}, {}, {}, {'Sprite Size': '修改译文'})
        with patch.object(self.adapter, '_maps', return_value=maps) as mapped:
            self.assertEqual(self.adapter.refresh(self.plugin, True, False), 'full')
        mapped.assert_called_once_with(self.plugin, None)


if __name__ == '__main__':
    unittest.main()
