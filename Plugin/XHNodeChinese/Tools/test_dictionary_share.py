"""Synthetic contribution tests: no personal data or remote submissions."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid
import warnings
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'Content/Python'))
from xh_node_chinese import core, dictionary_share as ds


LONG = ('Uses {Value} for 2 frames to adjust the initial particle lifetime and '
        'evaluates Particles.Age before updating the particle.')
LONG_ZH = '在 2 帧内使用 {Value} 调整粒子的初始寿命，并在更新粒子前计算 Particles.Age。'


def row(source='Sprite Size', translated='精灵尺寸', **kwargs):
    return dict(Source=source, Translation=translated, Namespace=kwargs.get('namespace', ''),
                Key=kwargs.get('key', ''), Category=kwargs.get('category', ''))


class ShareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.plugin = self.root / 'Plugin'
        self.save = self.root / 'Saved'
        (self.plugin / 'Dictionaries').mkdir(parents=True)
        self.save.mkdir()
        self.user = self.plugin / 'Dictionaries/User.csv'
        self.long = self.save / 'LongText.csv'
        self.user.write_bytes(ds.encode_rows([]))
        self.long.write_bytes(ds.encode_rows([]))
        self.catalogue = [row(), row(LONG, LONG_ZH)]
        self.allowed = ds.make_allowlist(shared=self.catalogue)

    def bundle(self, terms=None, texts=None, metadata=None, extra=None):
        payloads = {'Terms.csv': ds.encode_rows(terms if terms is not None else [row()]),
                    'LongText.csv': ds.encode_rows(texts or [])}
        meta = {'schema': 1, 'submission_id': str(uuid.uuid4()),
                'files': {name: ds.sha(data) for name, data in payloads.items()}}
        if metadata is not None:
            meta = metadata(meta)
        payloads['submission.json'] = ds.canonical(meta)
        payloads.update(extra or {})
        path = self.root / ('bundle-' + str(uuid.uuid4()) + '.zip')
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, data in payloads.items():
                archive.writestr(name, data)
        return path

    def test_prepare_only_verified_new_data_and_never_changes_personal_files(self):
        self.user.write_bytes(ds.encode_rows([row(translated='旧尺寸'), row(),
            row('Unknown project label', '项目标签'), row('Spawn Rate', '生成速率')]))
        self.long.write_bytes(ds.encode_rows([row(LONG, LONG_ZH)]))
        shared = self.plugin / 'Dictionaries/Shared.csv'
        shared.write_bytes(ds.encode_rows([row('Spawn Rate', '生成速率')]))
        before = {p: p.read_bytes() for p in (self.user, self.long, shared)}
        with patch('urllib.request.urlopen', side_effect=AssertionError('network forbidden')), \
                patch.object(ds, 'load_source_index', return_value=self.allowed):
            prepared = ds.prepare(self.plugin, self.save, catalogue=self.catalogue)
        self.assertTrue(Path(prepared['archive']).is_relative_to(self.save))
        self.assertFalse(prepared['report']['uploaded'])
        self.assertEqual(prepared['report']['input_rows'], 5)
        self.assertEqual(prepared['report']['personal_duplicate_rows'], 1)
        self.assertEqual(prepared['report']['added'], 2)
        self.assertEqual(prepared['report']['duplicates'], 1)
        self.assertEqual(prepared['report']['excluded'], {'unverified_engine_source': 1})
        rows, metadata, kinds = ds.validate_bundle(prepared['archive'],
            ds.make_allowlist(shared=self.catalogue + [row('Spawn Rate', '生成速率')]))
        self.assertEqual({r['Source'] for r in rows}, {'Sprite Size', LONG})
        self.assertEqual(kinds[ds.identity(row())], 'Terms.csv')
        self.assertEqual(kinds[ds.identity(row(LONG, LONG_ZH))], 'LongText.csv')
        self.assertEqual(set(metadata), {'schema', 'submission_id', 'files'})
        for path, original in before.items():
            self.assertEqual(path.read_bytes(), original)
        body = Path(prepared['body_path']).read_text(encoding='utf-8')
        self.assertIn(ds.CONSENT.replace('[x]', '[ ]'), body)
        self.assertNotIn(ds.CONSENT, body)
        self.assertNotIn(str(self.root), body)
        self.assertNotIn('Unknown project label', Path(prepared['report_path']).read_text(encoding='utf-8'))
        self.assertIn('/issues/new?', prepared['issue_url'])

    def test_shared_precedence_and_conflict_report_without_rewriting(self):
        (self.plugin / 'Dictionaries/Base.csv').write_bytes(ds.encode_rows([row(translated='基础尺寸')]))
        (self.plugin / 'Dictionaries/Shared.csv').write_bytes(ds.encode_rows([row()]))
        self.user.write_bytes(ds.encode_rows([row(translated='个人尺寸')]))
        before = self.user.read_bytes()
        prepared = ds.prepare(self.plugin, self.save)
        self.assertIsNone(prepared['archive'])
        self.assertEqual(prepared['report']['conflicts'][0]['shared'], '精灵尺寸')
        self.assertEqual(prepared['report']['conflicts'][0]['submitted'], '个人尺寸')
        self.assertEqual(self.user.read_bytes(), before)

    def test_duplicate_only_produces_local_report(self):
        (self.plugin / 'Dictionaries/Shared.csv').write_bytes(ds.encode_rows([row()]))
        self.user.write_bytes(ds.encode_rows([row()]))
        prepared = ds.prepare(self.plugin, self.save)
        self.assertIsNone(prepared['archive'])
        self.assertIsNone(prepared['issue_url'])
        self.assertEqual(prepared['report']['duplicates'], 1)
        self.assertTrue(Path(prepared['report_path']).is_file())

    def test_packaged_index_matches_niagara_labels_without_authorizing_custom_scope(self):
        dynamic = row('Random Range Vector 2D', '随机范围向量 2D')
        parameter = row('SpawnRemainder', '生成余量')
        scoped = dict(dynamic, Namespace='PrivateExtension', Key='PrivateKey')
        unknown = row('Unknown project label', '私人标签')
        self.user.write_bytes(ds.encode_rows([dynamic, parameter, unknown, scoped,
            row('Stop', '路径 /Game/Private/Secret'), row('Empty', ''), dynamic]))
        self.long.write_bytes(ds.encode_rows([row(LONG, LONG_ZH)]))
        before = [path.read_bytes() for path in (self.user, self.long)]
        prepared = ds.prepare(self.plugin, self.save)
        report = prepared['report']
        self.assertEqual(report['local_new'], 5)
        self.assertEqual(report['added'], 2)
        self.assertEqual(report['pending_verification'], 3)
        self.assertEqual(report['personal_duplicate_rows'], 1)
        self.assertEqual(report['excluded'], {'unverified_engine_source': 3,
                                             'project_or_personal_path': 1, 'empty': 1})
        self.assertEqual(report['pending_records'], {'User.csv': [3, 4], 'LongText.csv': [1]})
        expected = ds.make_allowlist(shared=[dynamic, parameter])
        self.assertEqual(ds.validate_bundle(prepared['archive'], expected)[0], [dynamic, parameter])
        self.assertEqual(before, [path.read_bytes() for path in (self.user, self.long)])
        preview = Path(prepared['preview_path']).read_text(encoding='utf-8-sig')
        self.assertIn('Random Range Vector 2D', preview)
        for private in ('Unknown project label', 'PrivateExtension', '私人标签', '/Game/', LONG):
            for key in ('report_path', 'preview_path', 'body_path'):
                self.assertNotIn(private, Path(prepared[key]).read_text(encoding='utf-8-sig'))

    def test_unverified_only_shows_local_new_without_a_public_bundle(self):
        self.user.write_bytes(ds.encode_rows([row('Unknown project label', '项目标签')]))
        prepared = ds.prepare(self.plugin, self.save)
        self.assertIsNone(prepared['archive'])
        self.assertIsNone(prepared['issue_url'])
        summary = ds.review_summary(prepared['report'])
        for text in ('本地新增 1 条', '可提交 0 条', '来源待核实 1 条'):
            self.assertIn(text, summary)
        self.assertNotIn('暂无新增', summary)

    def test_compare_existing_before_requiring_public_source(self):
        existing = row('Only in older local dictionary', '本地已有')
        updated = row('Other installed label', '本地新译文')
        self.user.write_bytes(ds.encode_rows([existing, updated]))
        prepared = ds.prepare(self.plugin, self.save,
                              known_shared=[existing, dict(updated, Translation='已有译文')])
        report = prepared['report']
        self.assertEqual((report['duplicates'], len(report['conflicts'])), (1, 1))
        self.assertEqual((report['local_new'], report['pending_verification']), (0, 0))
        self.assertIsNone(prepared['archive'])

    def test_limit_does_not_hide_additional_verified_candidates(self):
        self.user.write_bytes(ds.encode_rows(self.catalogue))
        with patch.object(ds, 'MAX_ROWS', 1), patch.object(ds, 'load_source_index', return_value=self.allowed):
            prepared = ds.prepare(self.plugin, self.save, catalogue=self.catalogue)
        self.assertEqual(prepared['report']['local_new'], 2)
        self.assertEqual(prepared['report']['added'], 1)
        self.assertIn('超出单包上限 1 条', ds.review_summary(prepared['report']))

    def test_missing_source_index_never_falls_back_to_personal_sources(self):
        self.user.write_bytes(ds.encode_rows([row('Unknown project label', '项目标签')]))
        with patch.object(ds, 'SOURCE_INDEX', self.root / 'absent.json'):
            with self.assertRaisesRegex(ValueError, '来源索引'):
                ds.prepare(self.plugin, self.save)
        self.assertFalse((self.save / 'DictionaryContributions').exists())

    def test_old_editor_catalogue_cannot_grant_or_remove_public_eligibility(self):
        untrusted = row('Unknown project label', '本地名称')
        verified = row('Ribbon Facing Mode', '条带朝向模式')
        self.user.write_bytes(ds.encode_rows([untrusted, verified]))
        prepared = ds.prepare(self.plugin, self.save, catalogue=[untrusted])
        self.assertEqual(ds.validate_bundle(prepared['archive'], ds.load_source_index())[0], [verified])

    def test_scoped_identities_are_exact_and_case_is_preserved(self):
        material = row('Normal', '法线', category='Material')
        blueprint = row('Normal', '正常', category='Blueprint')
        scoped = row('Normal', '法线', namespace='MaterialNode', key='N', category='Material')
        wrong = dict(scoped, Key='Other')
        lower = row('normal', '普通')
        allow = ds.make_allowlist(shared=[material, blueprint, scoped, lower])
        merged, report = ds.merge_rows([material], [material, blueprint, scoped, wrong, lower], allow)
        self.assertEqual(len(merged), 4)
        self.assertEqual(report['duplicates'], 1)
        self.assertEqual(report['added'], 3)
        self.assertEqual(report['excluded'], {'unverified_engine_source': 1})

    def test_merge_idempotent_shared_wins_and_does_not_mutate_inputs(self):
        existing = [row(), row()]
        submitted = [row(translated='用户大小'), row(LONG, LONG_ZH), row(LONG, LONG_ZH)]
        before = copy.deepcopy((existing, submitted, self.allowed))
        merged, report = ds.merge_rows(existing, submitted, self.allowed)
        again, rerun = ds.merge_rows(merged, submitted, self.allowed)
        self.assertEqual(merged, again)
        self.assertEqual(report['added'], 1)
        self.assertEqual(report['duplicates'], 1)
        self.assertEqual(report['conflicts'][0]['shared'], '精灵尺寸')
        self.assertEqual(rerun['added'], 0)
        self.assertEqual((existing, submitted, self.allowed), before)

    def test_privacy_and_non_engine_content_filters(self):
        cases = [
            (row(translated='停止C:\\Private\\file'), 'project_or_personal_path'),
            (row(translated='停止BP_Secret'), 'project_or_personal_path'),
            (row(translated='停止ghp_'+'x'*16), 'possible_private_data'),
            (row(translated='停止Bearer '+'x'*16), 'possible_private_data'),
            (row('Path C:\\Users\\Name\\File', '路径'), 'project_or_personal_path'),
            (row('Path \\\\server\\private', '路径'), 'project_or_personal_path'),
            (row('Open /Game/FX/Asset.Asset', '打开资源'), 'project_or_personal_path'),
            (row('BP_SecretProject', '项目蓝图'), 'project_or_personal_path'),
            (row('NS_ProjectExplosion', '项目爆炸'), 'project_or_personal_path'),
            (row('Token ghp_abcdefghijklmnop', '令牌'), 'possible_private_data'),
            (row('api_key=abcdefghijklm', '密钥'), 'possible_private_data'),
            (row('Bearer abcdefghijklmnop', '令牌'), 'possible_private_data'),
            (row('Contact author@example.com', '联系作者'), 'possible_private_data'),
            (row('-----BEGIN PRIVATE KEY-----', '私钥'), 'possible_private_data'),
            (row('Sprite Size', 'Sprite Size'), 'not_translation'),
            (row('你好', '您好'), 'not_translation'),
            (row(translated=''), 'empty'),
            (row(source='Bad\0value'), 'control_character'),
            (row(category='ProjectSpecific'), 'unsupported_scope'),
        ]
        for candidate, expected in cases:
            with self.subTest(candidate=candidate):
                self.assertEqual(ds.rejected_reason(candidate), expected)
        self.assertEqual(ds.rejected_reason(dict(row(), Source=123)), 'invalid_fields')
        self.assertEqual(ds.rejected_reason(dict(row(), extra='hidden')), 'invalid_fields')
        self.assertEqual(ds.rejected_reason(row('A' * (ds.MAX_TEXT + 1))), 'too_long')

    def test_technical_content_and_numbers_preserved(self):
        good = row(LONG, LONG_ZH)
        self.assertIsNone(ds.rejected_reason(good))
        for token, expected in (('{Value}', 'placeholder_mismatch'),
                                ('Particles.Age', 'identifier_mismatch'), ('2', 'number_mismatch')):
            damaged = dict(good, Translation=LONG_ZH.replace(token, ''))
            self.assertEqual(ds.rejected_reason(damaged), expected)
        self.assertIsNone(ds.rejected_reason(row('Uses 50% gray for 2 frames.', '在 2 帧内使用 50% 灰色。')))
        self.assertEqual(ds.rejected_reason(row('Uses %d particles.', '使用粒子。')), 'placeholder_mismatch')
        self.assertEqual(ds.rejected_reason(row('Use /Engine/Path/Name.Name', '使用引擎资源。')), 'identifier_mismatch')

    def test_preview_distinguishes_valid_scoped_entries(self):
        terms = [row('Normal', '法线', category='Material', namespace='Graph', key='N'),
                 row('Normal', '正常', category='Blueprint')]
        self.user.write_bytes(ds.encode_rows(terms))
        with patch.object(ds, 'load_source_index', return_value=ds.make_allowlist(shared=terms)):
            prepared = ds.prepare(self.plugin, self.save)
        preview = Path(prepared['preview_path']).read_text(encoding='utf-8-sig')
        for text in ('Material', 'Blueprint', 'Namespace=Graph', 'Key=N'):
            self.assertIn(text, preview)

    def test_empty_release_index_is_not_a_zero_result(self):
        index = self.root / 'empty.json'
        index.write_bytes(ds.canonical(ds.make_allowlist()))
        with patch.object(ds, 'SOURCE_INDEX', index), self.assertRaisesRegex(ValueError, '来源索引'):
            ds.prepare(self.plugin, self.save)

    def test_csv_roundtrip_utf8_multiline_and_limits(self):
        candidate = row('Uses "quoted", separated\ntext.', '使用“引号”和逗号分隔的\n文本。')
        self.assertEqual(ds.read_rows(ds.encode_rows([candidate])), [candidate])
        self.assertEqual(ds.read_rows('Key,Value\n"Size","尺寸"\n'.encode()), [row('Size', '尺寸')])
        for invalid in (b'Wrong,Column\n', b'Key,Value\n"unterminated', b'Key,Value\n\xff,word',
                        b'Key,Value\nSource,Value,Extra\n'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ds.read_rows(invalid)
        with self.assertRaises(ValueError):
            ds.read_rows(ds.encode_rows([row(), row()]), maximum=1)

    def test_bundle_roundtrip_and_no_untrusted_data(self):
        path = self.bundle(texts=[row(LONG, LONG_ZH)])
        rows, meta, kinds = ds.validate_bundle(path, self.allowed)
        self.assertEqual(rows, self.catalogue)
        self.assertEqual(meta['schema'], 1)
        self.assertEqual(set(kinds.values()), {'Terms.csv', 'LongText.csv'})
        for candidate in (row('Unknown engine title', '引擎标题'), row(translated='secret@example.com中文')):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                ds.validate_bundle(self.bundle([candidate]), self.allowed)

    def test_bundle_wrong_hash_or_metadata_rejected(self):
        def bad_hash(meta):
            meta['files']['Terms.csv'] = '0' * 64
            return meta
        changes = [lambda m: dict(m, schema=True), lambda m: dict(m, schema=2),
                   lambda m: dict(m, submission_id=123), lambda m: dict(m, submission_id='bad'),
                   lambda m: dict(m, submission_id='ABCD0000-0000-4000-8000-000000000000'),
                   lambda m: dict(m, extra='unknown'), lambda m: dict(m, files=[]), bad_hash,
                   lambda m: []]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                ds.validate_bundle(self.bundle(metadata=change), self.allowed)

    def test_bundle_traversal_extra_symlink_and_duplicate_files_rejected(self):
        for name in ('../outside.txt', '/outside.txt', 'unwanted.py', 'nested/Terms.csv'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                ds.validate_bundle(self.bundle(extra={name: b'data'}), self.allowed)
        for mode in ('symlink', 'duplicate'):
            path = self.bundle()
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', UserWarning)
                with zipfile.ZipFile(path, 'a') as archive:
                    if mode == 'symlink':
                        info = zipfile.ZipInfo('link')
                        info.create_system = 3
                        info.external_attr = 0o120777 << 16
                        archive.writestr(info, 'Terms.csv')
                    else:
                        archive.writestr('Terms.csv', ds.encode_rows([row()]))
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                ds.validate_bundle(path, self.allowed)

    def test_bundle_symbolic_term_member_rejected(self):
        path = self.bundle()
        with zipfile.ZipFile(path) as archive:
            members = {name: archive.read(name) for name in ds.MEMBERS}
        with zipfile.ZipFile(path, 'w') as archive:
            for name, payload in members.items():
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = (0o120777 if name == 'Terms.csv' else 0o100600) << 16
                archive.writestr(info, payload)
        with self.assertRaises(ValueError):
            ds.validate_bundle(path, self.allowed)

    def test_duplicate_identities_or_empty_bundle_rejected(self):
        for terms, texts in (([row(), row()], []), ([row()], [row()]), ([], [])):
            with self.subTest(terms=terms, texts=texts), self.assertRaises(ValueError):
                ds.validate_bundle(self.bundle(terms, texts), self.allowed)

    def test_bundle_byte_and_row_limits(self):
        path = self.bundle()
        for name, limit in (('MAX_ARCHIVE', 1), ('MAX_EXPANDED', 10), ('MAX_ROWS', 0)):
            with self.subTest(name=name), patch.object(ds, name, limit), self.assertRaises(ValueError):
                ds.validate_bundle(path, self.allowed)

    def test_bundle_rejects_unneeded_high_memory_compression(self):
        path = self.bundle()
        with zipfile.ZipFile(path) as archive:
            members = {name: archive.read(name) for name in ds.MEMBERS}
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_LZMA) as archive:
            for name, payload in members.items():
                archive.writestr(name, payload)
        with self.assertRaises(ValueError):
            ds.validate_bundle(path, self.allowed)

    def test_allowlist_is_trusted_structured_configuration(self):
        for malformed in ({}, {'schema': True}, {'schema': 2},
                          {'schema': 1, 'sources': 'abc', 'scoped_identities': []},
                          {'schema': 1, 'sources': ['unhashed-source'], 'scoped_identities': []}):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                ds.validate_bundle(self.bundle(), malformed)

    def test_catalogue_lowercase_fields_and_newline_normalization(self):
        catalogue = [{'source': 'Normal', 'namespace': 'MaterialNode', 'key': 'N', 'category': 'Material'}]
        allowed = ds.make_allowlist(catalogue)
        self.assertTrue(ds.allowed(row('Normal', '法线', namespace='MaterialNode', key='N', category='Material'), allowed))
        self.assertFalse(ds.allowed(row('normal', '法线'), allowed))
        self.assertEqual(ds.identity(row('Source\r\nline', '译文')), ds.identity(row('Source\nline', '译文')))

    def test_prepare_rejects_redirected_output_before_directory_creation(self):
        original = core.no_links
        def reject(path):
            if 'DictionaryContributions' in Path(path).parts:
                raise ValueError('redirected path')
            return original(path)
        self.user.write_bytes(ds.encode_rows([row()]))
        with patch.object(core, 'no_links', side_effect=reject), patch.object(ds, 'load_source_index', return_value=self.allowed), self.assertRaises(ValueError):
            ds.prepare(self.plugin, self.save, catalogue=self.catalogue)
        self.assertFalse((self.save / 'DictionaryContributions').exists())

    def test_untranslated_duplicate_does_not_clear_a_personal_translation(self):
        self.user.write_bytes(ds.encode_rows([row(), row(translated='')]))
        with patch.object(ds, 'load_source_index', return_value=self.allowed):
            prepared = ds.prepare(self.plugin, self.save)
        rows, _, _ = ds.validate_bundle(prepared['archive'], self.allowed)
        self.assertEqual(rows, [row()])


if __name__ == '__main__':
    unittest.main()
