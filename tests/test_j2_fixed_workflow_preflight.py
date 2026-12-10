from collections import Counter
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import UUID

from tools import j2_fixed_workflow_preflight as audit


def identity(n):
    return str(UUID(int=n))


def case_ids():
    return [f'J2-{n:02d}' for n in range(1, 112)]


def resources():
    return [dict(case_id=case, workflow_id=identity(i + 1), automation_id='automation-' + case,
                 historical_workflow_version_id=identity(i + 200))
            for i, case in enumerate(case_ids())]


class WorkflowPreflightTests(unittest.TestCase):
    def fixture(self):
        return {'cases': resources(), 'workspace_id': identity(999)}

    def reader(self, data):
        workflows = {r['workflow_id']: r['historical_workflow_version_id'] for r in data['cases']}
        commands = Counter()

        def read(workspace, domain, op, flag, value, *tail):
            self.assertEqual(workspace, data['workspace_id'])
            commands[domain, op] += 1
            if (domain, op, flag) == ('workflow', 'latest-published-version', '--workflow-id'):
                return 'read_ok', {'status': 'published', 'id': workflows[value]}
            self.assertEqual((domain, op, flag, value), ('agent', 'resource-get', '--resource', 'agent-automation-tasks'))
            self.assertEqual(tail[0], '--tail-path')
            return 'read_ok', {'Value': {'status': 'active', 'id': tail[1].lstrip('/')}}
        return read, commands

    def test_full_readiness_reconciles_111_canonical_ids_without_dispatch(self):
        data = self.fixture()
        read, commands = self.reader(data)
        result = audit.audit_live(data, read=read, get_version=lambda: 'version-A')
        self.assertEqual(result['status'], 'ready_for_small_batch')
        self.assertEqual(result['ready'], 111)
        self.assertEqual(result['not_run'], 0)
        self.assertEqual([r['case_id'] for r in result['rows']], case_ids())
        self.assertEqual(commands, {('workflow', 'latest-published-version'): 111,
                                    ('agent', 'resource-get'): 111})

    def test_auth_failure_stops_after_first_attempt(self):
        calls = []
        def unauthorized(*args):
            calls.append(args)
            return 'authentication_required', None
        result = audit.audit_live(self.fixture(), read=unauthorized, get_version=lambda: 'version-A')
        self.assertEqual(result['status'], 'blocked_on_first_read')
        self.assertEqual(result['not_run'], 110)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result['rows'][0]['state'], 'authentication_required')

    def test_expired_session_stops_after_already_dispatched_read_wave(self):
        data = self.fixture()
        read, commands = self.reader(data)
        def expires_after_canary(workspace, domain, op, flag, value, *tail):
            if domain == 'workflow' and value != data['cases'][0]['workflow_id']:
                return 'authentication_required', None
            return read(workspace, domain, op, flag, value, *tail)
        result = audit.audit_live(data, read=expires_after_canary, get_version=lambda: 'version-A')
        self.assertEqual(result['status'], 'blocked_during_inventory_authentication')
        self.assertEqual(result['checked'], 4)
        self.assertEqual(result['ready'], 1)
        self.assertEqual(result['not_run'], 107)

    def test_production_cli_forces_astra_auth_and_strips_qa_credentials(self):
        injected = {'MOI_API_KEY': 'qa-fixture', 'MOI_ENDPOINT': 'qa-fixture',
                    'MOI_PAT': 'qa-fixture', 'MOI_WORKSPACE_ID': 'qa-fixture',
                    'MOI_RUNTIME_AUTHORIZATION': 'qa-fixture', 'MOI_BASE_URL': 'qa-fixture'}
        with patch.dict(os.environ, injected), patch.object(audit.subprocess, 'run') as run:
            run.return_value.returncode = 0
            run.return_value.stdout = '{}'
            self.assertEqual(audit.read_cli(identity(999), 'workflow', 'get-run'), ('read_ok', {}))
        self.assertEqual(run.call_args.args[0][:5], ['moi-cli', '-auth', 'moi', '-endpoint', audit.ENDPOINT])
        self.assertTrue(set(injected).isdisjoint(run.call_args.kwargs['env']))

    def test_live_release_change_invalidates_readiness(self):
        data = self.fixture()
        read, _ = self.reader(data)
        versions = iter(['version-A', 'version-B'])
        self.assertEqual(audit.audit_live(data, read=read, get_version=lambda: next(versions))['status'],
                         'version_drift')

    def test_new_published_version_is_not_silently_used(self):
        state = audit.inspect(identity(999), resources()[0],
                              lambda *_: ('read_ok', {'id': identity(987), 'status': 'published'}))
        self.assertEqual(state['state'], 'workflow_version_changed_requires_review')

    def test_scope_rejects_duplicate_replacement_and_changed_case_bytes(self):
        data = self.fixture()
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            request, inventory = base / 'request.json', base / 'inventory.json'
            baseline = {'baseline_id': audit.BASELINE_ID, 'environment': 'production',
                        'workspace_id': data['workspace_id'], 'quality_comparison_eligible': False,
                        'cases': [{**row, 'checkpoint_registry_sha256': 'a' * 64,
                                   'scoring_policy': 'checkpoint_equal_v1'} for row in data['cases']]}
            historical = {'environment': 'production', 'workspace_id': data['workspace_id'],
                          'cases': [{**r, 'expected_workflow_id': r['workflow_id'],
                                     'published_version_id': r['historical_workflow_version_id'],
                                     'published_version_status': 'published', 'automation_status': 'active'}
                                    for r in data['cases']]}
            (base / 'baseline-manifest.json').write_text(json.dumps(baseline))
            inventory.write_text(json.dumps(historical))
            for order in [case_ids()[:-1] + ['J2-126'], case_ids()[:-1] + ['J2-01']]:
                request.write_text(json.dumps({'environment': 'production', 'action': 'suite_start', 'cases': order}))
                with self.assertRaisesRegex(ValueError, 'frozen_111_scope_mismatch'):
                    audit.plan(base, request, inventory, base)
            request.write_text(json.dumps({'environment': 'production', 'action': 'suite_start', 'cases': case_ids()}))
            path = base / 'cases/journey-2/J2-01/case.json'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'changed')
            with patch.object(audit.subprocess, 'check_output', return_value=b'original'):
                with self.assertRaisesRegex(ValueError, 'case_definition_changed:J2-01'):
                    audit.plan(base, request, inventory, base)


if __name__ == '__main__':
    unittest.main()
