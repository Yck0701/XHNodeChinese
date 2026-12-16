"""Offline coverage for maintaining a multi-version contribution index."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import prepare_dictionary_intake as prepare


class IndexTests(unittest.TestCase):
    def test_rebuild_keeps_the_packaged_index_and_previously_reviewed_scopes(self):
        p = prepare.protocol
        previous = p.make_allowlist([dict(source='Previous', key='old')])
        packaged = p.make_allowlist([dict(source='Niagara Label')])
        newest = p.make_allowlist([dict(source='New', key='new')])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = root/'catalog/dictionary-sources.json'
            index.parent.mkdir()
            index.write_bytes(p.canonical(previous))
            baseline = root/'empty.csv'
            baseline.write_bytes(p.encode_rows([]))
            with patch.object(p, 'load_source_index', return_value=p.compiled_allowlist(packaged)):
                prepare.prepare(root, baseline, baseline, catalogue=[dict(source='New', key='new')])
            actual = json.loads(index.read_bytes())
            for field in ('sources', 'scoped_identities'):
                self.assertEqual(actual[field], sorted(set(previous[field]+packaged[field]+newest[field])))
