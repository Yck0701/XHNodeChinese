"""Prepare deployment files from maintainer-approved engine/shared resources only.

This script never logs into GitHub or uploads anything. It does not read User.csv
from an installed project. Explicit --terms/--long-texts point to curated release
baselines, not a user's working personal dictionary.
"""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE.parent
PLUGIN = WORKSPACE / 'Plugin/XHNodeChinese'
if not PLUGIN.is_dir():
    PLUGIN = WORKSPACE / 'output/XHNodeChinese'
sys.path.insert(0, str(PLUGIN / 'Content/Python'))
from xh_node_chinese import core, dictionary_share as protocol


def engine_catalogue(engine):
    engine = Path(engine)
    if (engine / 'Engine/Content/Localization').is_dir():
        engine = engine / 'Engine'
    if not (engine / 'Content/Localization').is_dir():
        raise ValueError('Engine path must contain Engine/Content/Localization or Content/Localization')
    entries = core.build_catalogue(engine)
    if not entries:
        raise ValueError('No supported English engine localization entries were found; check the engine installation')
    return entries


def prepare(root, terms, long_texts, engines=(), catalogue=()):
    root = Path(root)
    rows = {}
    for name, source in (('User.csv', terms), ('LongText.csv', long_texts)):
        source = Path(source)
        if not source.is_file():
            raise ValueError('Missing maintainer-approved shared baseline')
        rows[name] = protocol.read_rows(source.read_bytes(), maximum=250000)
    entries = list(catalogue)
    for engine in engines:
        entries.extend(engine_catalogue(engine))
    allowlist = protocol.make_allowlist(entries, rows['User.csv'] + rows['LongText.csv'])
    # Stock localization alone omits reviewed asset labels, parameter names
    # and identities from other engine releases. Preserve the released hashes.
    prior = [protocol.load_source_index()]
    index = root / 'catalog/dictionary-sources.json'
    if index.exists():
        prior.append(protocol.compiled_allowlist(json.loads(index.read_bytes())))
    for field in ('sources', 'scoped_identities'):
        allowlist[field] = sorted(set(allowlist[field]).union(*(item[field] for item in prior)))
    protocol.compiled_allowlist(allowlist)
    (root / 'catalog/shared-dictionaries').mkdir(parents=True, exist_ok=True)
    for name in rows:
        core.atomic_write(root / 'catalog/shared-dictionaries' / name, protocol.encode_rows(rows[name]))
    core.atomic_write(index, protocol.canonical(allowlist))
    scripts = root / '.github/intake'
    workflows = root / '.github/workflows'
    scripts.mkdir(parents=True, exist_ok=True)
    workflows.mkdir(parents=True, exist_ok=True)
    core.atomic_write(scripts / 'dictionary_share.py', (PLUGIN / 'Content/Python/xh_node_chinese/dictionary_share.py').read_bytes())
    for name in ('dictionary_intake.py', 'dictionary_publish.py', 'test_dictionary_intake.py'):
        core.atomic_write(scripts / name, (HERE / name).read_bytes())
    for name in ('dictionary-intake.yml', 'dictionary-publish.yml'):
        core.atomic_write(workflows / name, (HERE / name).read_bytes())
    core.atomic_write(root / 'DICTIONARY-CONTRIBUTING.md', (HERE / 'DICTIONARY-CONTRIBUTING.md').read_bytes())
    return {'terms': len(rows['User.csv']), 'long_texts': len(rows['LongText.csv']),
            'trusted_sources': len(allowlist['sources']), 'trusted_scopes': len(allowlist['scoped_identities']),
            'files_prepared': True, 'uploaded': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Prepare dictionary intake deployment without uploading')
    parser.add_argument('--output-root', required=True, type=Path)
    parser.add_argument('--terms', required=True, type=Path)
    parser.add_argument('--long-texts', required=True, type=Path)
    parser.add_argument('--engine', action='append', default=[], type=Path)
    parser.add_argument('--catalogue', type=Path, help='Maintainer-generated engine catalogue JSON list')
    args = parser.parse_args()
    catalogue = json.loads(args.catalogue.read_text(encoding='utf-8')) if args.catalogue else []
    if not isinstance(catalogue, list):
        raise ValueError('Engine catalogue must be a JSON list')
    print(json.dumps(prepare(args.output_root, args.terms, args.long_texts, args.engine, catalogue), ensure_ascii=False))
