#!/usr/bin/env python3
"""Import the accepted 755-case J2 registry into an isolated Journey-6 registry.

The source workspace is required only for this one-time migration. Imported cases and
fixtures are self-contained in this repository. Generic CI suites deliberately keep
Journey 6 empty until the family-specific execution adapters are enabled explicitly.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
BENCHMARK = 'j2-moi-benchmark-expansion-20261229'
SKIP_DIRS = {'.git', 'node_modules', '.venv', '.venv311', '.bootstrap-venv', '.uv-cache',
             'external-sources', '__pycache__', 'results', 'logs', 'rendered'}
SKIP_FILES = {'.DS_Store', 'result.json', 'execution.json', 'execution-result.json',
              'events.jsonl', 'score.json', 'task.json', 'trace.json'}
VALID_EXECUTORS = {'office', 'browser', 'api', 'knowledge', 'feishu'}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def family(scope, source_id):
    number = int(source_id.split('-')[1])
    if scope == 'prior_memoria_200':
        return 'knowledge_base_qa'
    if scope == 'document_parsing_50':
        return 'document_parsing'
    if scope == 'existing_base_173':
        if 133 <= number <= 182:
            return 'nl2sql_spider'
        if 183 <= number <= 235:
            return 'nl2sql_enron'
        if 236 <= number <= 282:
            return 'document_extraction'
        return 'legacy_api'
    return 'document_extraction'


def index_sources(source_root):
    index = {}
    for base, dirs, files in os.walk(source_root):
        dirs[:] = [name for name in dirs if name not in SKIP_DIRS and not name.startswith('.venv')]
        if 'case.json' not in files:
            continue
        path = Path(base) / 'case.json'
        if re.fullmatch(r'J2-\d+', path.parent.name):
            index.setdefault(path.parent.name, []).append(path)
    return index


def explicit_overrides(source_root):
    base = source_root / BENCHMARK
    paths = {}
    extraction = base / 'fail100-recheck-20261231/extraction-correction-v1/batch-01/moi-agent-journey/cases/journey-2'
    for case_id in ['J2-238', 'J2-440', 'J2-442', 'J2-445', 'J2-451', 'J2-484',
                    'J2-501', 'J2-520', 'J2-847', 'J2-861', 'J2-892']:
        paths[case_id] = extraction / case_id / 'case.json'
    paths['J2-173'] = base / 'fail100-recheck-20261231/nl2sql-correction-v1/spider-J2-173/worktree/moi-agent-journey/cases/journey-2/J2-173/case.json'
    for case_id in ['J2-210', 'J2-230']:
        paths[case_id] = base / f'fail100-recheck-20261231/nl2sql-correction-v1/enron-J2-210-J2-230/worktree/cases/journey-2/{case_id}/case.json'
    paths['J2-153'] = base / 'legacy-case-correction-v1-20261230/spider-J2-153/worktree/moi-agent-journey/cases/journey-2/J2-153/case.json'
    paths['J2-220'] = base / 'legacy-case-correction-v1-20261230/enron-J2-220/worktree/cases/journey-2/J2-220/case.json'
    paths['J2-387'] = base / 'round2-j2-387-prompt-correction-v1-20261230/batch-01/moi-agent-journey/cases/journey-2/J2-387/case.json'
    return paths


def scope_prefixes(scope):
    base = BENCHMARK + '/'
    common = {
        'existing_extraction_27': ['case-robustness-v2/'],
        'existing_expansion_100': ['round2-j2-387-prompt-correction-v1-20261230/',
                                   'fail7-prompt-v4-20261230/', 'fail31-prompt-v3-20261230/',
                                   'expansion-100-prompt-v2-20261229/'],
        'existing_expansion_200': ['fail100-recheck-20261231/extraction-correction-v1/',
                                   'expansion-200-production-v1-20261230/'],
        'prior_memoria_200': ['memoria-200-migration-20261230/correction-v1/',
                              'memoria-200-migration-20261230/cases/'],
        'document_parsing_50': ['document-parsing-50-migration-20261230/cases/'],
        'new_100': ['fail100-recheck-20261231/extraction-correction-v1/',
                    'expansion300-correction-v2-20261230/', 'expansion300-correction-v1-20261230/',
                    'expansion-300-20261230/'],
        'new_5_kleister': ['fail100-recheck-20261231/extraction-correction-v1/',
                           'expansion5-correction-v2-20261230/', 'expansion5-correction-v1-20261230/',
                           'expansion-5-kleister-20261230/'],
    }
    return [base + value for value in common.get(scope, [])]


def same_run_base_case(source_root, dashboard, source_id):
    ref = dashboard['current_run']['current_records'].get(source_id)
    if not ref:
        return None
    record = next((row for row in dashboard['data']
                   if (row.get('case_id'), row.get('run_id'), row.get('run_attempt')) ==
                   (source_id, ref['run_id'], ref['run_attempt'])), None)
    source_path = (record or {}).get('source_path')
    if not source_path:
        return None
    result_path = Path(source_path)
    run_root = next((parent for parent in result_path.parents
                     if parent.parent.name == 'full-regression-20261224-5x2'), None)
    if run_root is None:
        return None
    for relative in ['worktree/moi-agent-journey/cases/journey-2', 'worktree/cases/journey-2',
                     'moi-agent-journey/cases/journey-2', 'cases']:
        candidate = run_root / relative / source_id / 'case.json'
        if candidate.is_file():
            return candidate
    matches = [path for path in index_sources(run_root).get(source_id, [])]
    return matches[0] if len(matches) == 1 else None


def select_source(source_root, index, dashboard, overrides, row):
    case_id, scope = row['case_id'], row['scope']
    override = overrides.get(case_id)
    if override is not None:
        if not override.is_file():
            raise ValueError('missing_explicit_correction:' + case_id)
        return override
    if scope == 'existing_base_173':
        selected = same_run_base_case(source_root, dashboard, case_id)
        if selected:
            return selected
    candidates = index.get(case_id, [])
    for prefix in scope_prefixes(scope):
        matches = [path for path in candidates
                   if path.relative_to(source_root).as_posix().startswith(prefix)]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            # Prefer a native repository case over a package/result copy at the same revision.
            native = [path for path in matches if '/moi-agent-journey/cases/' in path.as_posix()]
            if len(native) == 1:
                return native[0]
            raise ValueError(f'ambiguous_source:{case_id}:{prefix}:{len(matches)}')
    original = source_root / 'moi-agent-journey/cases/journey-2' / case_id / 'case.json'
    if original.is_file():
        return original
    if len(candidates) == 1:
        return candidates[0]
    raise ValueError(f'no_unambiguous_source:{case_id}:candidates={len(candidates)}')


def baseline(row, overrides):
    case_id = row['case_id']
    if case_id in overrides:
        return overrides[case_id]['post_review_outcome'], overrides[case_id].get('post_review_quality_score')
    if row['scope'] == 'document_parsing_50':
        score = round(float(row['weighted_score']) * 100, 6)
        return ('PASS' if score >= 60 else 'FAIL'), score
    return row['outcome'], row.get('quality_score')


def source_files(case_dir):
    files = []
    for path in sorted(case_dir.rglob('*')):
        relative = path.relative_to(case_dir)
        if any(part in SKIP_DIRS for part in relative.parts):
            continue
        if path.is_symlink():
            raise ValueError('symlink_requires_review:' + str(path))
        if not path.is_file() or path.name in SKIP_FILES or path.suffix in {'.pyc', '.log'}:
            continue
        if path.name.endswith('-evaluation.json'):
            continue
        if path.stat().st_size > 100_000_000:
            raise ValueError('github_file_size_limit:' + str(path))
        files.append((path, relative))
    return files


def sensitive_key_paths(value, prefix=''):
    hits = []
    if isinstance(value, dict):
        for key, item in value.items():
            path = f'{prefix}.{key}' if prefix else key
            if key.lower() in {'password', 'secret', 'client_secret', 'pat', 'api_key', 'access_token'} and item:
                hits.append(path)
            hits.extend(sensitive_key_paths(item, path))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            hits.extend(sensitive_key_paths(item, f'{prefix}[{index}]'))
    return hits


def rebase_local_paths(value):
    """Replace source-workspace absolute paths with portable provenance paths."""
    if isinstance(value, dict):
        output = {}
        count = 0
        for key, item in value.items():
            output[key], changed = rebase_local_paths(item)
            count += changed
        return output, count
    if isinstance(value, list):
        output = []
        count = 0
        for item in value:
            converted, changed = rebase_local_paths(item)
            output.append(converted)
            count += changed
        return output, count
    if isinstance(value, str) and value.startswith('/Users/'):
        if '/source/moi-benchmark/' in value:
            return 'moi-benchmark/' + value.split('/source/moi-benchmark/', 1)[1], 1
        if '/score/' in value:
            return value.split('/score/', 1)[1], 1
        raise ValueError('unsupported_absolute_local_path')
    return value, 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    source_root = args.source_root.resolve()
    ledger_path = source_root / BENCHMARK / 'latest-755-scope-report-20261231/case-status.json'
    review_path = source_root / BENCHMARK / 'fail100-recheck-20261231/review-100.json'
    dashboard_path = source_root / 'j2-production-style-report-20261222-01/dashboard-data.json'
    ledger = read(ledger_path)['cases']
    review = {row['case_id']: row for row in read(review_path)['cases']}
    dashboard = read(dashboard_path)
    if len(ledger) != 755 or len({row['case_id'] for row in ledger}) != 755:
        raise ValueError('expected_755_unique_source_cases')
    index = index_sources(source_root)
    overrides = explicit_overrides(source_root)
    selected = [(row, select_source(source_root, index, dashboard, overrides, row)) for row in ledger]
    planned = []
    total_bytes = 0
    sensitive = []
    for number, (row, source_path) in enumerate(selected, 1):
        source_id = row['case_id']
        target_id = f'J6-{number:03d}'
        source_case = read(source_path)
        if source_case.get('id') != source_id:
            raise ValueError('source_id_mismatch:' + str(source_path))
        if source_case.get('private_spec'):
            raise ValueError('private_spec_requires_hydration:' + source_id)
        sensitive_paths = sensitive_key_paths(source_case)
        if sensitive_paths:
            sensitive.append({'case_id': source_id, 'keys': sensitive_paths})
        files = source_files(source_path.parent)
        total_bytes += sum(path.stat().st_size for path, _ in files)
        outcome, score = baseline(row, review)
        planned.append({'source_row': row, 'source_path': source_path, 'source_case': source_case,
                        'target_id': target_id, 'files': files, 'baseline_outcome': outcome,
                        'baseline_score': score})
    if sensitive:
        print(json.dumps({'status': 'BLOCKED_SENSITIVE_KEYS', 'cases': sensitive}, ensure_ascii=False))
        raise SystemExit(2)

    target_root = ROOT / 'cases/journey-6'
    manifest_cases = []
    for item in planned:
        source_case = item['source_case']
        source_id = source_case['id']
        target_id = item['target_id']
        case = dict(source_case)
        case['id'] = target_id
        case['workspace'] = 'journey-6'
        source_executor = case.get('executor')
        default_executor = 'knowledge' if family(item['source_row']['scope'], source_id) == 'knowledge_base_qa' else 'api'
        if source_executor not in VALID_EXECUTORS:
            case['executor'] = default_executor
        case.setdefault('assets', [])
        case.setdefault('oracles', [])
        case['journey6'] = {'schema_version': 1, 'source_case_id': source_id,
                            'source_scope': item['source_row']['scope'],
                            'family': family(item['source_row']['scope'], source_id),
                            'source_executor': source_executor,
                            'source_case_sha256': sha(item['source_path'])}
        case, rebased_paths = rebase_local_paths(case)
        case['journey6']['local_paths_rebased'] = rebased_paths
        target_dir = target_root / target_id
        case_path = target_dir / 'case.json'
        if args.apply:
            target_dir.mkdir(parents=True, exist_ok=True)
            dump(case_path, case)
            for source_file, relative in item['files']:
                if relative.as_posix() == 'case.json':
                    continue
                destination = target_dir / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source_file, destination)
        new_hash = sha(case_path) if args.apply else hashlib.sha256((json.dumps(case, ensure_ascii=False, indent=2) + '\n').encode()).hexdigest()
        manifest_cases.append({'case_id': target_id, 'source_case_id': source_id,
            'scope': item['source_row']['scope'], 'family': case['journey6']['family'],
            'executor': case['executor'], 'case_sha256': new_hash,
            'source_package': item['source_path'].relative_to(source_root).as_posix(),
            'baseline_outcome': item['baseline_outcome'], 'baseline_score': item['baseline_score']})

    families = Counter(row['family'] for row in manifest_cases)
    outcomes = Counter(row['baseline_outcome'] for row in manifest_cases)
    expected_families = {'document_extraction': 379, 'knowledge_base_qa': 200,
                         'nl2sql_spider': 50, 'nl2sql_enron': 53,
                         'document_parsing': 50, 'legacy_api': 23}
    if dict(families) != expected_families:
        raise ValueError(f'family_counts_invalid:{dict(families)}')
    if dict(outcomes) != {'PASS': 658, 'FAIL': 91, 'UNCERTAIN': 4, 'QUARANTINED': 2}:
        raise ValueError(f'baseline_outcomes_invalid:{dict(outcomes)}')
    batches = []
    for start in range(0, 755, 50):
        ids = [row['case_id'] for row in manifest_cases[start:start + 50]]
        batches.append({'name': f'batch-{start // 50 + 1:02d}', 'cases': ids})
    generated_at = datetime.now(timezone.utc).isoformat()
    manifest = {'schema_version': 1, 'workspace': 'journey-6', 'generated_at': generated_at,
        'execution_status': 'imported_isolated_registry_generic_ci_disabled',
        'case_count': 755, 'id_mapping': 'source J2 IDs sorted numerically, then assigned J6-001 through J6-755',
        'family_counts': dict(families), 'baseline_outcome_counts': dict(outcomes),
        'document_parsing_binary_policy': {'primary_score': 'weighted_score * 100', 'pass_threshold': 60},
        'batches': batches, 'cases': manifest_cases}
    summary = {'status': 'APPLIED' if args.apply else 'DRY_RUN_PASS', 'case_count': 755,
               'family_counts': dict(families), 'baseline_outcome_counts': dict(outcomes),
               'batch_count': len(batches), 'total_file_bytes': total_bytes,
               'source_cases_with_explicit_final_override': sorted(overrides),
               'manifest': str(target_root / 'suite.json')}
    if args.apply:
        dump(target_root / 'suite.json', manifest)
        dump(target_root / 'import-validation.json', summary)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
