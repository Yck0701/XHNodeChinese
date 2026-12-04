"""Settings migration and explicit, synthetic connection checks without real APIs."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'Content/Python'))
from xh_node_chinese import api_settings as settings, core, multi_translate as mt


class ApiSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.save=Path(self.temp.name)

    def values(self, **extra):
        result=settings.load(self.save)
        result['api_key']='test-window-key'
        result.update(extra)
        return result

    def test_new_deepseek_only_needs_key(self):
        before=list(self.save.iterdir())
        values=self.values()
        normalized=settings.normalize(values)
        self.assertEqual(normalized['endpoint'],'https://api.deepseek.com/chat/completions')
        self.assertEqual(normalized['model'],'deepseek-flash')
        self.assertEqual(normalized['concurrency'],2)
        self.assertEqual(normalized['extra_body']['thinking'],{'type':'disabled'})
        self.assertEqual(list(self.save.iterdir()),before)

    def test_base_urls_and_full_urls(self):
        pairs=[('https://api.deepseek.com','deepseek','https://api.deepseek.com/chat/completions'),
               ('https://example.com','custom','https://example.com/v1/chat/completions'),
               ('https://example.com/v1/','custom','https://example.com/v1/chat/completions'),
               ('http://localhost:1234/v1','custom','http://localhost:1234/v1/chat/completions'),
               ('http://[::1]:1234/v1/chat/completions','custom','http://[::1]:1234/v1/chat/completions')]
        for value,provider,expected in pairs:
            with self.subTest(value=value):self.assertEqual(settings.endpoint_url(value,provider),expected)

    def test_unsafe_endpoint_rejected_without_echoing_secret(self):
        for value in ('http://example.com/v1','https://u:test-window-key@example.com/v1',
                      'https://example.com/v1?key=test-window-key','https://example.com/v1#test-window-key',
                      'https://example.com:bad/v1','file:///somewhere'):
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as caught:settings.normalize(self.values(endpoint=value))
                self.assertNotIn('test-window-key',str(caught.exception))

    def test_doubao_model_required_and_custom_has_no_thinking_parameter(self):
        values=self.values(provider='doubao',**settings.PRESETS['doubao'])
        with self.assertRaisesRegex(ValueError,'模型'):settings.normalize(values)
        values['model']='ep-user-model'
        self.assertIn('thinking',settings.normalize(values)['extra_body'])
        values.update(provider='custom',endpoint='https://example.com/v1',model='custom-model')
        self.assertEqual(settings.normalize(values)['extra_body'],{})

    def test_existing_custom_settings_and_explicit_thinking_are_retained(self):
        data={'endpoint':'https://example.com/v1/chat/completions','model':'private-model',
              'api_key':'legacy-key','timeout_seconds':77,'extra_body':{'temperature':.2}}
        core.write_json(settings.path(self.save),data)
        values=settings.load(self.save,'doubao')
        self.assertEqual(values['provider'],'custom');self.assertEqual(values['api_key'],'legacy-key')
        self.assertEqual(values['extra_body'],{'temperature':.2})
        self.assertEqual(settings.normalize(values)['timeout_seconds'],77)
        core.write_json(settings.path(self.save),self.values(extra_body={'thinking':{'type':'enabled'}},fast_mode=False))
        self.assertEqual(settings.normalize(settings.load(self.save))['extra_body']['thinking']['type'],'enabled')

    def test_environment_key_is_not_resolved_into_saved_file_or_backup(self):
        values=self.values(api_key='',api_key_env='XH_WINDOW_TEST_KEY')
        with patch.dict(os.environ,{'XH_WINDOW_TEST_KEY':'env-key-not-on-disk'}):
            settings.save(self.save,values)
            self.assertEqual(mt.api_config(self.save)['api_key'],'env-key-not-on-disk')
        payload=settings.path(self.save).read_text(encoding='utf-8')
        self.assertNotIn('env-key-not-on-disk',payload)
        self.assertEqual([p.name for p in self.save.iterdir()],['TranslationAPI.json'])

    def test_invalid_save_preserves_previous_file(self):
        settings.save(self.save,self.values())
        before=settings.path(self.save).read_bytes()
        with self.assertRaises(ValueError):settings.save(self.save,self.values(api_key='bad\nkey'))
        self.assertEqual(settings.path(self.save).read_bytes(),before)
        for extra in ({'messages':[]},{'tools':[]}):
            with self.assertRaises(ValueError):settings.normalize(self.values(extra_body=extra))

    def test_connection_test_only_sends_one_synthetic_term_and_does_not_save(self):
        seen=[]
        def transport(config,batch):
            seen.append(batch)
            return {'request_id':batch['request_id'],'translations':[{'id':'1','translation':'精灵尺寸'}],'skipped':[]}
        message=settings.test_connection(self.values(),transport)
        self.assertIn('检查通过',message)
        self.assertEqual(seen[0]['items'],[{'id':'1','kind':'term','source':'Sprite Size'}])
        self.assertFalse(settings.path(self.save).exists())

    def test_connection_error_redacts_key(self):
        def transport(config,batch):raise RuntimeError('echo '+config['api_key'])
        with self.assertRaises(RuntimeError) as caught:settings.test_connection(self.values(),transport)
        self.assertNotIn('test-window-key',str(caught.exception))

    def test_concurrency_bounds_and_bad_numbers(self):
        for value,expected in ((0,1),(1,1),(2,2),(99,4)):
            self.assertEqual(settings.normalize(self.values(concurrency=value))['concurrency'],expected)
        for value in (None,'oops'):
            with self.assertRaisesRegex(ValueError,'数字'):settings.normalize(self.values(timeout_seconds=value))

    def test_api_instructions_sent_once(self):
        batch={'request_id':'t','items':[{'id':'1','source':'Sprite Size','kind':'term'}]}
        data={'request_id':'t','translations':[{'id':'1','translation':'精灵尺寸'}],'skipped':[]}
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,n):return json.dumps({'choices':[{'message':{'content':json.dumps(data)}}]}).encode()
        with patch.object(mt.http,'build_opener') as opener:
            opener.return_value.open.return_value=Response()
            mt.api_translate(settings.normalize(self.values()),batch)
            payload=json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertEqual(payload['messages'][0]['content'],mt.INSTRUCTIONS)
        self.assertNotIn(mt.INSTRUCTIONS,payload['messages'][1]['content'])
        self.assertEqual(json.loads(payload['messages'][1]['content'])['request_id'],'t')

    @unittest.skipUnless(os.name=='nt','Native Windows settings window')
    def test_native_window_opens_masks_key_saves_and_closes(self):
        import ctypes
        from ctypes import wintypes as w
        from xh_node_chinese import api_dialog
        api_dialog.close();api_dialog.poll_events()
        self.addCleanup(api_dialog.close)
        self.assertTrue(api_dialog.show(self.save))
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            window=api_dialog._window
            if 203 in window.controls or window.finished.is_set():break
            time.sleep(.02)
        self.assertIn(203,window.controls,api_dialog.poll_events())
        self.assertFalse(api_dialog.show(self.save))
        user=ctypes.WinDLL('user32',use_last_error=True)
        user.SetWindowTextW.argtypes=[w.HWND,w.LPCWSTR]
        user.PostMessageW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM]
        user.GetWindowLongW.argtypes=[w.HWND,ctypes.c_int]
        self.assertTrue(user.GetWindowLongW(window.controls[102],-16)&0x20)
        user.SetWindowTextW(window.controls[102],'synthetic-window-test')
        user.PostMessageW(window.hwnd,0x111,202,0)
        window.thread.join(3)
        self.assertFalse(window.thread.is_alive())
        events=api_dialog.poll_events()
        self.assertTrue(any(e['event']=='saved' for e in events),events)
        self.assertTrue(all('api_key' not in e for e in events))
        self.assertEqual(mt.api_config(self.save)['api_key'],'synthetic-window-test')


if __name__=='__main__':unittest.main()
