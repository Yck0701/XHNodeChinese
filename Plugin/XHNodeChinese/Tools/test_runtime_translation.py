"""Translation integration checks with fake Unreal and temporary state only."""
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Content/Python'))
from xh_node_chinese import api_dialog


class FakeEntry:
    def __init__(self, name, type):
        self.name = name
        self.type = type

    def set_label(self, label): self.label = label
    def set_tool_tip(self, tip): self.tip = tip
    def set_string_command(self, kind, custom, command): self.command = command


class FakeMenu:
    def __init__(self, name, registry):
        self.name = name
        self.registry = registry
        self.entries = []

    def add_sub_menu(self, owner, section, name, label, tip):
        menu = FakeMenu(self.name + '.' + name, self.registry)
        self.registry.menus[menu.name] = menu
        return menu

    def add_menu_entry(self, section, entry):
        self.entries.append(entry)


class FakeMenus:
    def __init__(self):
        self.menus = {}
        self.refresh_all_widgets = Mock()

    def remove_menu(self, name):
        for key in list(self.menus):
            if key == name or key.startswith(name + '.'):
                del self.menus[key]

    def extend_menu(self, name):
        if name not in self.menus:
            self.menus[name] = FakeMenu(name, self)
        return self.menus[name]


class RuntimeTranslationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.menus = FakeMenus()
        unreal = types.SimpleNamespace(
            Paths=types.SimpleNamespace(project_saved_dir=lambda: self.tmp.name,
                                         convert_relative_path_to_full=lambda path: path),
            log=Mock(), log_warning=Mock(), log_error=Mock(),
            EditorDialog=types.SimpleNamespace(show_message=Mock()),
            AppMsgType=types.SimpleNamespace(OK=1),
            ToolMenus=types.SimpleNamespace(get=lambda: self.menus),
            ToolMenuEntry=FakeEntry,
            MultiBlockType=types.SimpleNamespace(MENU_ENTRY=1),
            ToolMenuStringCommandType=types.SimpleNamespace(PYTHON=1))
        source = Path(__file__).resolve().parents[1] / 'Content/Python/xh_node_chinese/runtime.py'
        spec = importlib.util.spec_from_file_location('xh_node_chinese._runtime_translation_test', source)
        self.runtime = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, unreal=unreal), \
                patch('xh_node_chinese.hotkey.ForegroundHotkey', return_value=Mock(pressed=lambda: False)):
            spec.loader.exec_module(self.runtime)
        self.runtime._state = dict(translation_provider='doubao', capture_untranslated=False,
                                   auto_translate=True, live_export=True, enabled=True, bilingual=False)
        self.codex = Mock(state=dict(phase='idle'))
        self.external = Mock(state=dict(phase='idle'))
        self.runtime._codex = self.codex
        self.runtime._external = self.external
        self.runtime.write_diagnostics = Mock()
        self.runtime.register_menus = Mock(wraps=self.runtime.register_menus)
        self.fake_status = types.SimpleNamespace(register=Mock())
        self.status_patch = patch.dict(sys.modules, {'xh_node_chinese.status_ui_029': self.fake_status})
        self.status_patch.start()
        self.addCleanup(self.status_patch.stop)
        import xh_node_chinese
        self.package_patch = patch.object(xh_node_chinese, 'status_ui_029', self.fake_status, create=True)
        self.package_patch.start()
        self.addCleanup(self.package_patch.stop)
        self.runtime.translation_history = Mock(return_value=[])

    def save_event(self, **overrides):
        event = dict(event='saved', provider='deepseek', save=str(self.runtime.SAVE))
        event.update(overrides)
        return event

    def deliver(self, *events):
        with patch.object(api_dialog, 'poll_events', return_value=list(events)):
            self.runtime.poll_api_settings()

    def test_saved_settings_enable_api_and_preserve_capture_choice(self):
        self.deliver(self.save_event())
        self.assertEqual(self.runtime.state()['translation_provider'], 'api')
        self.assertFalse(self.runtime.state()['capture_untranslated'])
        self.assertTrue(self.runtime.state()['auto_translate'])
        self.runtime.register_menus.assert_called_once()
        self.external.cancel.assert_not_called()
        self.codex.cancel.assert_not_called()

    def test_other_project_saved_event_is_ignored(self):
        self.deliver(self.save_event(save=str(Path(self.tmp.name) / 'other-project')))
        self.assertEqual(self.runtime.state()['translation_provider'], 'doubao')
        self.runtime.register_menus.assert_not_called()

    def test_saved_settings_do_not_switch_away_from_running_other_tool(self):
        for tool in ('codex', 'doubao'):
            for phase in ('sending', 'waiting', 'error'):
                with self.subTest(tool=tool, phase=phase):
                    self.codex.state = dict(phase='idle')
                    self.external.state = dict(phase='idle')
                    active = self.codex if tool == 'codex' else self.external
                    active.state = dict(phase=phase, provider=tool, folder='synthetic-in-flight', completed=3)
                    before = dict(active.state)
                    self.runtime.state()['translation_provider'] = tool
                    self.runtime.register_menus.reset_mock()
                    self.deliver(self.save_event())
                    self.assertEqual(self.runtime.state()['translation_provider'], tool)
                    self.assertEqual(active.state, before)
                    self.runtime.register_menus.assert_not_called()
                    active.cancel.assert_not_called()

    def test_saved_settings_preserve_running_api_session(self):
        self.runtime.state()['translation_provider'] = 'api'
        self.external.state = dict(phase='waiting', provider='api', folder='synthetic', completed=7)
        before = dict(self.external.state)
        self.deliver(self.save_event(provider='doubao'))
        self.assertEqual(self.runtime.state()['translation_provider'], 'api')
        self.assertEqual(self.external.state, before)
        self.external.cancel.assert_not_called()
        self.external.start.assert_not_called()

    def test_configuration_opens_one_shared_window_without_selecting_provider(self):
        with patch.object(api_dialog, 'show') as show:
            self.runtime.configure_translation_api()
            self.runtime.configure_translation_api('doubao')
        self.assertEqual(show.call_args_list[0].args, (self.runtime.SAVE, 'deepseek'))
        self.assertEqual(show.call_args_list[1].args, (self.runtime.SAVE, 'doubao'))
        self.assertEqual(self.runtime.state()['translation_provider'], 'doubao')
        self.assertFalse(self.runtime.state()['capture_untranslated'])

    def test_menus_have_one_api_settings_entry_per_editor_and_replace_old_menus(self):
        for unused in range(2):
            self.runtime.register_menus()
            for editor in self.runtime.MENU_NAMES:
                providers = self.menus.menus[editor + '.XHNodeChinese.TranslationProviders']
                settings = [e for e in providers.entries if 'configure_translation_api(' in e.command]
                self.assertEqual(len(settings), 1)
                self.assertEqual(settings[0].name, 'XHNodeChinese.ApiSettings')
                self.assertIn('窗口', settings[0].label)

    def prepare_tick(self):
        runtime = self.runtime
        runtime._last_check = 100
        runtime._last_codex_check = 100
        runtime._bridge = Mock()
        runtime.sync_long_text = Mock()
        runtime.supplemental_terms = Mock(return_value={'Synthetic': '测试'})
        runtime.dictionary_stamp = Mock(return_value=('synthetic-stamp',))
        runtime.rebuild = Mock()
        runtime.live_sync = Mock()
        self.codex.poll.return_value = True
        self.external.poll.return_value = False
        self.codex.display.return_value = dict(tooltip='synthetic batch')
        return runtime

    def test_import_refreshes_display_incrementally_without_enabling_capture(self):
        runtime = self.prepare_tick()
        with patch.object(api_dialog, 'poll_events', return_value=[]), \
                patch.object(runtime.time, 'monotonic', return_value=100.7):
            runtime.tick(0.016)
        self.codex.poll.assert_called_once_with(max_batches=4)
        self.external.poll.assert_called_once_with(max_batches=4)
        runtime.sync_long_text.assert_called_once_with(apply_bridge=False)
        runtime._bridge.refresh.assert_called_once_with(runtime.PLUGIN, True, False, {'Synthetic': '测试'})
        runtime._bridge.collect.assert_not_called()
        runtime.rebuild.assert_not_called()
        runtime.live_sync.assert_not_called()
        self.assertFalse(runtime.state()['capture_untranslated'])
        self.assertTrue(runtime._translation_queue_dirty)
        self.assertFalse(runtime._translation_view_pending)

    def test_fast_arriving_imports_coalesce_display_refresh(self):
        runtime = self.prepare_tick()
        runtime._last_translation_refresh = 100.3
        with patch.object(api_dialog, 'poll_events', return_value=[]), \
                patch.object(runtime.time, 'monotonic', return_value=100.7):
            runtime.tick(0.016)
        runtime._bridge.refresh.assert_not_called()
        self.assertTrue(runtime._translation_view_pending)
        with patch.object(api_dialog, 'poll_events', return_value=[]), \
                patch.object(runtime.time, 'monotonic', return_value=101.0):
            runtime.tick(0.016)
        runtime._bridge.refresh.assert_called_once()
        self.assertFalse(runtime.state()['capture_untranslated'])


if __name__ == '__main__':
    unittest.main()
