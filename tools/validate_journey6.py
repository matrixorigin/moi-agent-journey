#!/usr/bin/env python3
"""Validate the self-contained Journey-6 registry without network or QA calls."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from journey.catalog import fixture_path, load_case, load_suite  # noqa: E402
from journey.production import validate_selection  # noqa: E402

REGISTRY = ROOT / 'cases/journey-6'
EXPECTED_FAMILIES = {'document_extraction': 379, 'knowledge_base_qa': 200,
                     'nl2sql_spider': 50, 'nl2sql_enron': 53,
                     'document_parsing': 50, 'legacy_api': 23}
EXPECTED_OUTCOMES = {'PASS': 658, 'FAIL': 91, 'UNCERTAIN': 4, 'QUARANTINED': 2}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    manifest = json.loads((REGISTRY / 'suite.json').read_text(encoding='utf-8'))
    rows = manifest['cases']
    ids = [row['case_id'] for row in rows]
    source_ids = [row['source_case_id'] for row in rows]
    expected_ids = [f'J6-{number:03d}' for number in range(1, 756)]
    checks = []

    def check(name, passed, detail=None):
        checks.append({'check': name, 'passed': bool(passed), 'detail': detail})

    check('case_count_755', len(rows) == 755 and manifest['case_count'] == 755)
    check('sequential_unique_ids', ids == expected_ids and len(set(ids)) == 755)
    check('source_ids_unique', len(set(source_ids)) == 755)
    check('family_counts', Counter(row['family'] for row in rows) == Counter(EXPECTED_FAMILIES))
    check('baseline_outcomes', Counter(row['baseline_outcome'] for row in rows) == Counter(EXPECTED_OUTCOMES))
    batch_ids = [case_id for batch in manifest['batches'] for case_id in batch['cases']]
    check('sixteen_disjoint_batches', len(manifest['batches']) == 16 and batch_ids == expected_ids)
    check('generic_ci_disabled', load_suite('journey-6')['cases'] == [])

    errors = []
    fixture_count = 0
    for row in rows:
        case_id = row['case_id']
        path = REGISTRY / case_id / 'case.json'
        try:
            if not path.is_file() or sha(path) != row['case_sha256']:
                raise ValueError('case_hash_mismatch')
            if '/Users/' in path.read_text(encoding='utf-8'):
                raise ValueError('absolute_local_path_leaked')
            case = load_case(case_id)
            metadata = case['journey6']
            if (case['id'], case['workspace'], metadata['source_case_id'], metadata['family']) != (
                    case_id, 'journey-6', row['source_case_id'], row['family']):
                raise ValueError('case_or_provenance_mismatch')
            if case['executor'] != row['executor']:
                raise ValueError('executor_mismatch')
            if row['family'] == 'knowledge_base_qa' and metadata['source_executor'] != 'memoria_feature':
                raise ValueError('memoria_source_executor_not_preserved')
            if row['family'] == 'document_parsing' and metadata['source_executor'] != 'document_parsing':
                raise ValueError('parsing_source_executor_not_preserved')
            for fixture in case.get('fixtures', []):
                fixture_path(case, fixture)
                fixture_count += 1
        except Exception as error:
            errors.append({'case_id': case_id, 'error': type(error).__name__, 'detail': str(error)[:200]})
    check('all_cases_load_and_hash_match', not errors, errors[:20])
    check('no_absolute_workspace_paths', not any(row['detail'] == 'absolute_local_path_leaked' for row in errors))
    with patch.dict(os.environ, {'MOI_ENVIRONMENT': 'production', 'GITHUB_REF': 'refs/heads/main',
                                 'GITHUB_EVENT_NAME': 'workflow_dispatch'}):
        try:
            validate_selection(['journey-6'])
        except SystemExit:
            production_rejected = True
        else:
            production_rejected = False
    check('production_journey6_rejected', production_rejected)

    result = {'schema_version': 1, 'generated_at': datetime.now(timezone.utc).isoformat(),
              'status': 'PASS' if all(row['passed'] for row in checks) else 'FAIL',
              'passed': sum(row['passed'] for row in checks), 'total': len(checks),
              'case_count': len(rows), 'fixture_count': fixture_count,
              'family_counts': dict(Counter(row['family'] for row in rows)),
              'baseline_outcome_counts': dict(Counter(row['baseline_outcome'] for row in rows)),
              'checks': checks}
    temporary = REGISTRY / 'validation.json.tmp'
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(temporary, REGISTRY / 'validation.json')
    print(json.dumps({key: result[key] for key in ['status', 'passed', 'total', 'case_count', 'fixture_count']}, ensure_ascii=False))
    if result['status'] != 'PASS':
        raise SystemExit(2)


if __name__ == '__main__':
    main()
