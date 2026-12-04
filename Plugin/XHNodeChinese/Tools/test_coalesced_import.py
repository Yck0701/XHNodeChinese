"""Coalesced file imports in temporary dictionaries; no network or UE needed."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Content/Python'))
from xh_node_chinese import core, personal, codex_translate as ct
from xh_node_chinese.live import append_pairs


class CoalescedImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.plugin = self.root / 'Plugin'
        self.save = self.root / 'Saved'
        self.folder = self.save / 'Requests' / 'synthetic'
        (self.plugin / 'Dictionaries').mkdir(parents=True)
        self.folder.mkdir(parents=True)
        self.user = self.plugin / 'Dictionaries/User.csv'
        core.atomic_write(self.user, b'Key,Value\n')
        self.items = [dict(id=str(n), kind='term', source='Unique Label ' + str(n))
                      for n in range(1, 7)]
        self.items += [dict(id=str(n), kind='long', source=(
            'This module uses {Value} to control the selected particle attribute '
            'and applies the result to every particle on each simulation frame. '
            'Description number ' + str(n) + '.')) for n in range(7, 9)]
        self.request = dict(request_id='synthetic', protocol=2, items=self.items)
        self.write_csv('Live.csv', {i['source']: '' for i in self.items if i['kind'] == 'term'})
        self.write_csv('LongText.csv', {i['source']: '' for i in self.items if i['kind'] == 'long'})
        core.write_json(self.folder / 'request.json', self.request)
        self.session = ct.Session(self.plugin, self.save)
        self.session.state = dict(phase='waiting', request_id='synthetic', folder=str(self.folder),
                                  total=len(self.items), processed_ids=[], accepted_files={}, completed=0)
        self.session.persist()

    def write_csv(self, name, values):
        core.atomic_write(self.save / name, append_pairs(b'Key,Value\n', values))

    def batch(self, filename, ids, skipped=()):
        rows = []
        for identity in ids:
            source = next(i for i in self.items if i['id'] == identity)
            text = '完整中文说明 {Value} ' + identity if source['kind'] == 'long' else '中文标签 ' + identity
            rows.append(dict(id=identity, translation=text))
        response = dict(request_id=self.request['request_id'], translations=rows,
                        skipped=[dict(id=i, reason='保留专有名称') for i in skipped])
        core.write_json(self.folder / filename, response)
        return response

    def user_values(self):
        return {r['Source']: r['Translation'] for r in core.load_dictionary(self.user)}

    def test_many_files_merge_once_and_write_each_dictionary_once(self):
        self.batch('response-0003.json', ['5', '6', '8'])
        self.batch('response-0001.json', ['1', '2', '7'])
        self.batch('response-0002.json', ['3'], skipped=['4'])
        writes = []
        atomic = core.atomic_write
        def observed(path, data):
            writes.append(Path(path))
            return atomic(path, data)
        with patch.object(ct, 'apply_response', wraps=ct.apply_response) as apply, \
                patch.object(core, 'atomic_write', side_effect=observed):
            self.assertTrue(self.session.poll())
        self.assertEqual(apply.call_count, 1)
        self.assertEqual(len(apply.call_args.args[2]['items']), 8)
        self.assertEqual(writes.count(self.user), 1)
        self.assertEqual(writes.count(self.save / 'LongText.csv'), 1)
        self.assertEqual(len(self.user_values()), 5)
        self.assertEqual(self.session.state['last_import_files'], 3)
        self.assertEqual(self.session.state['last_import_entries'], 8)
        receipt = json.loads((self.folder / 'applied.json').read_text(encoding='utf-8'))
        self.assertTrue(receipt['complete'])
        self.assertEqual((receipt['completed'], receipt['batches']), (8, 3))
        self.assertFalse(self.session.poll())

    def test_duplicate_between_new_files_rejects_entire_conflicting_neighbor(self):
        self.batch('response-0001.json', ['1'])
        self.batch('response-0002.json', ['1', '2'])
        self.batch('response-0003.json', ['3'])
        with patch.object(ct, 'apply_response', wraps=ct.apply_response) as apply:
            self.assertTrue(self.session.poll())
        self.assertEqual(apply.call_count, 1)
        self.assertEqual(self.session.state['processed_ids'], ['1', '3'])
        self.assertNotIn(self.items[1]['source'], self.user_values())
        self.assertEqual(set(self.session.state['accepted_files']),
                         {'response-0001.json', 'response-0003.json'})
        self.assertEqual(self.session.state['phase'], 'error')

    def test_invalid_neighbors_do_not_block_valid_files_or_partially_apply(self):
        bad = self.batch('response-0001.json', ['1', '7'])
        bad['translations'][-1]['translation'] = '丢失占位符'
        core.write_json(self.folder / 'response-0001.json', bad)
        core.atomic_write(self.folder / 'response-0002.json', b'{invalid JSON')
        self.batch('response-0003.json', ['2', '3'])
        with patch.object(ct, 'apply_response', wraps=ct.apply_response) as apply:
            self.assertTrue(self.session.poll())
        self.assertEqual(apply.call_count, 1)
        self.assertEqual(self.session.state['processed_ids'], ['2', '3'])
        self.assertNotIn(self.items[0]['source'], self.user_values())
        self.assertTrue(all(not r['Translation'] for r in core.load_dictionary(self.save / 'LongText.csv', True)))
        self.assertEqual(self.session.state['phase'], 'error')

    def test_duplicate_within_file_is_not_partially_applied(self):
        response = self.batch('response-0001.json', ['1'])
        response['skipped'] = [dict(id='1', reason='重复测试')]
        core.write_json(self.folder / 'response-0001.json', response)
        with patch.object(ct, 'apply_response', wraps=ct.apply_response) as apply:
            self.assertFalse(self.session.poll())
        apply.assert_not_called()
        self.assertEqual(self.user_values(), {})

    def test_max_batches_limits_valid_files_and_following_poll_resumes(self):
        core.write_json(self.folder / 'response-0001.json', dict(request_id='wrong'))
        for number in range(2, 6):
            self.batch(f'response-{number:04}.json', [str(number - 1)])
        with patch.object(ct, 'apply_response', wraps=ct.apply_response) as apply:
            self.assertTrue(self.session.poll(max_batches=2))
            self.assertEqual(self.session.state['last_import_files'], 2)
            self.assertEqual(self.session.state['processed_ids'], ['1', '2'])
            self.assertTrue(self.session.poll(max_batches=2))
        self.assertEqual(apply.call_count, 2)
        self.assertEqual(self.session.state['processed_ids'], ['1', '2', '3', '4'])

    def test_intervening_manual_edits_are_preserved_across_merged_files(self):
        personal.update(self.plugin, self.save, {self.items[0]['source']: '我的专用译名'})
        self.write_csv('Live.csv', {i['source']: ('手工填写译文' if i['id'] == '2' else '')
                                   for i in self.items if i['kind'] == 'term'})
        self.write_csv('LongText.csv', {i['source']: ('我的长说明 {Value}' if i['id'] == '7' else '')
                                       for i in self.items if i['kind'] == 'long'})
        self.batch('response-0001.json', ['1', '2', '7'])
        self.batch('response-0002.json', ['3', '8'])
        self.assertTrue(self.session.poll())
        self.assertEqual(self.user_values()[self.items[0]['source']], '我的专用译名')
        self.assertNotIn(self.items[1]['source'], self.user_values())
        long_values = {r['Source']: r['Translation'] for r in core.load_dictionary(self.save / 'LongText.csv')}
        self.assertEqual(long_values[self.items[6]['source']], '我的长说明 {Value}')
        self.assertEqual(self.session.state['result']['preserved'], 3)
        self.assertEqual((self.session.state['result']['terms'], self.session.state['result']['long_texts']), (1, 1))

    def test_request_cache_reused_then_invalidated_on_replacement(self):
        reads = []
        read_text = Path.read_text
        def observed(path, *args, **kwargs):
            if path == self.folder / 'request.json':
                reads.append(path)
            return read_text(path, *args, **kwargs)
        with patch.object(Path, 'read_text', observed):
            self.batch('response-0001.json', ['1'])
            self.assertTrue(self.session.poll())
            self.batch('response-0002.json', ['2'])
            self.assertTrue(self.session.poll())
            self.assertEqual(len(reads), 1)
            self.request['items'][2]['source'] = 'Replaced New Label'
            core.write_json(self.folder / 'request.json', self.request)
            self.batch('response-0003.json', ['3'])
            self.assertTrue(self.session.poll())
            self.assertEqual(len(reads), 2)
        self.assertEqual(self.user_values()['Replaced New Label'], '中文标签 3')

    def test_duplicate_request_ids_reject_all_neighboring_batches(self):
        self.request['items'].append(dict(self.items[0]))
        core.write_json(self.folder / 'request.json', self.request)
        self.batch('response-0001.json', ['1'])
        self.batch('response-0002.json', ['2'])
        with patch.object(ct, 'apply_response', wraps=ct.apply_response) as apply:
            self.assertFalse(self.session.poll())
        apply.assert_not_called()
        self.assertEqual(self.user_values(), {})

    def test_cached_request_replacement_with_wrong_request_id_is_rejected(self):
        self.batch('response-0001.json', ['1'])
        self.assertTrue(self.session.poll())
        original_user = self.user.read_bytes()
        replaced = dict(self.request, request_id='another-request')
        core.write_json(self.folder / 'request.json', replaced)
        self.batch('response-0002.json', ['2'])
        with patch.object(ct, 'apply_response', wraps=ct.apply_response) as apply:
            self.assertFalse(self.session.poll())
        apply.assert_not_called()
        self.assertEqual(self.user.read_bytes(), original_user)
        self.assertEqual(self.session.state['processed_ids'], ['1'])

    def test_transient_apply_failure_retries_without_reopening_request(self):
        self.batch('response-0001.json', ['1'])
        self.batch('response-0002.json', ['2'])
        with patch.object(ct, 'apply_response', side_effect=RuntimeError('dictionary being edited')):
            self.assertFalse(self.session.poll())
        self.assertEqual(self.session.state['processed_ids'], [])
        self.assertEqual(self.session.state['accepted_files'], {})
        with patch.object(ct, 'apply_response', wraps=ct.apply_response) as apply:
            self.assertTrue(self.session.poll())
        self.assertEqual(apply.call_count, 1)
        self.assertEqual(self.session.state['processed_ids'], ['1', '2'])


if __name__ == '__main__':
    unittest.main()
