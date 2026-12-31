import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from journey.catalog import load_case, load_suite, plan_suite
from journey.production import validate_selection

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / 'cases' / 'journey-6'


class Journey6CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = json.loads((REGISTRY / 'suite.json').read_text(encoding='utf-8'))
        cls.rows = cls.manifest['cases']

    def test_registry_counts_and_source_mapping(self):
        self.assertEqual(len(self.rows), 755)
        self.assertEqual(len({row['case_id'] for row in self.rows}), 755)
        self.assertEqual(len({row['source_case_id'] for row in self.rows}), 755)
        self.assertEqual([row['case_id'] for row in self.rows], [f'J6-{number:03d}' for number in range(1, 756)])
        self.assertEqual(self.manifest['family_counts'], {
            'document_extraction': 379, 'knowledge_base_qa': 200,
            'nl2sql_spider': 50, 'nl2sql_enron': 53,
            'document_parsing': 50, 'legacy_api': 23})

    def test_every_imported_case_loads_with_provenance(self):
        for row in self.rows:
            with self.subTest(case_id=row['case_id']):
                case = load_case(row['case_id'])
                self.assertEqual(case['workspace'], 'journey-6')
                self.assertEqual(case['journey6']['source_case_id'], row['source_case_id'])
                self.assertEqual(case['journey6']['family'], row['family'])
                self.assertEqual(case['executor'], row['executor'])

    def test_generic_execution_is_explicitly_disabled(self):
        self.assertEqual(load_suite('journey-6')['cases'], [])
        self.assertEqual(plan_suite(load_suite('journey-6'))['include'][0]['case'], 'EMPTY')

    def test_journey7_remains_invalid(self):
        with self.assertRaisesRegex(ValueError, 'invalid_case_id'):
            load_case('J7-01')

    def test_production_still_rejects_journey6(self):
        with patch.dict(os.environ, {'MOI_ENVIRONMENT': 'production', 'GITHUB_REF': 'refs/heads/main',
                                     'GITHUB_EVENT_NAME': 'workflow_dispatch'}):
            with self.assertRaises(SystemExit):
                validate_selection(['journey-6'])


if __name__ == '__main__':
    unittest.main()
