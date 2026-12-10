import json
from pathlib import Path
import tempfile
import unittest
from uuid import UUID

from tools import j2_fixed_workflow_driver as driver, j2_fixed_workflow_preflight as preflight


def uid(number):
    return str(UUID(int=number))


class DriverTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.state = base / 'state.json'
        self.audit = base / 'audit.json'
        self.rows = [dict(case_id=f'J2-{i:02d}', workflow_id=uid(i), automation_id=f'test-{i}',
                          historical_workflow_version_id=uid(200+i), case_sha256='a' * 64,
                          scoring_policy='checkpoint_equal_v1', checkpoint_registry_sha256='b' * 64)
                     for i in range(1,112)]
        self.workspace = uid(999)
        self.audit.write_text(json.dumps({'endpoint': preflight.ENDPOINT, 'workspace_id': self.workspace,
            'case_count': 111, 'baseline_id': preflight.BASELINE_ID,
            'runner_commit_checked_for_case_files': preflight.RUNNER, 'cases': self.rows,
            'live': {'status': 'ready_for_small_batch', 'ready': 111, 'version_before': 'v1', 'version_after': 'v1',
                'rows': [{'case_id': row['case_id'], 'published_version_id': row['historical_workflow_version_id'],
                          'state': 'ready'} for row in self.rows]}}))
        self.workflows = {row['workflow_id']: row for row in self.rows}
        self.started = {}
        self.remote_status = 'completed'
        self.read_version = 'v1'

    def read(self, workspace, domain, name, *args):
        self.assertEqual(workspace, self.workspace)
        if (domain,name)==('workflow','latest-published-version'):
            workflow = self.workflows[args[1]]
            return 'read_ok', {'id': workflow['historical_workflow_version_id'], 'status': 'published'}
        if (domain,name)==('agent','resource-get'):
            return 'read_ok', {'Value': {'id': args[-1][1:], 'status': 'active'}}
        wid, eid = args[1::2]
        self.assertEqual(eid, self.started[wid])
        row = self.workflows[wid]
        data = dict(workflow_id=wid, execution_id=eid, status=self.remote_status)
        if name == 'get-run':
            return 'read_ok', {'execution': {**data, 'moi_workflow_version_id': row['historical_workflow_version_id']}}
        self.assertEqual(name, 'get-run-result')
        return 'read_ok', {'result': {**data, 'case_result': '{}' }}

    def submit(self, workspace, wid):
        self.assertEqual(workspace, self.workspace)
        self.assertNotIn(wid, self.started)
        eid = uid(2000 + len(self.started))
        self.started[wid] = eid
        return {'workflow_run': {'workflow_id': wid, 'execution_id': eid}}

    def step(self, **kwargs):
        return driver.step(self.state, **{'get_version': lambda: self.read_version, 'read': self.read,
                                          'submit': self.submit, **kwargs})

    def test_full_111_dispatch_and_reconcile_replay_with_exactly_one_per_case(self):
        driver.freeze(self.audit, self.state)
        self.assertEqual(self.step()['event'], 'dispatch_not_requested')
        self.assertEqual(len(self.started), 0)
        for case in self.rows:
            dispatched = self.step(allow_dispatch=True)
            self.assertEqual(dispatched['event'], 'one_execution_admitted')
            self.assertEqual(dispatched['case_id'], case['case_id'])
            self.remote_status = 'running'
            self.assertEqual(self.step(allow_dispatch=True)['event'], 'execution_in_progress')
            self.remote_status = 'completed'
            finished = self.step()
            self.assertEqual(finished['execution_id'], dispatched['execution_id'])
            self.assertEqual(finished['event'], 'terminal_execution_read_back')
        final = self.step(allow_dispatch=True)
        self.assertEqual(final['counts'], {'result_read_back': 111})
        self.assertTrue(final['execution_complete'])
        self.assertFalse(final['quality_complete'])
        self.assertEqual(len(self.started), 111)

    def test_unknown_submission_is_not_retried_and_blocks_next_case(self):
        driver.freeze(self.audit, self.state)
        self.assertEqual(self.step(allow_dispatch=True, submit=lambda *_: None)['event'],
                         'submission_unknown_no_retry')
        self.assertEqual(self.step(allow_dispatch=True)['event'], 'submission_unknown_no_retry')
        self.assertEqual(len(self.started), 0)
        self.assertEqual(driver.load(self.state)['cases'][1]['attempts'], 0)

    def test_targeted_step_tracks_multiple_exact_receipts_out_of_order(self):
        driver.freeze(self.audit, self.state)
        first = self.step(case_id='J2-01', allow_dispatch=True)
        second = self.step(case_id='J2-02', allow_dispatch=True)
        self.assertNotEqual(first['execution_id'], second['execution_id'])
        self.assertEqual(self.step(case_id='J2-02')['execution_id'], second['execution_id'])
        self.assertEqual(self.step(case_id='J2-01')['execution_id'], first['execution_id'])
        with self.assertRaisesRegex(ValueError, 'selected_case_not_actionable'):
            self.step(case_id='J2-01', allow_dispatch=True)
        self.assertEqual(len(self.started), 2)

    def test_resume_uses_fsynced_exact_receipt_and_does_not_resubmit(self):
        driver.freeze(self.audit, self.state, ['J2-01'])
        state = driver.load(self.state)
        row = state['cases'][0]
        row.update(state='submitting', attempts=1)
        driver.storage.write_json(self.state, state)
        response = self.submit(self.workspace, row['workflow_id'])
        driver.storage.write_json(self.state.with_suffix('.evidence') / 'J2-01' / 'submission-receipt.json', response)
        result = self.step(allow_dispatch=True)
        self.assertEqual(result['event'], 'terminal_execution_read_back')
        self.assertEqual(len(self.started), 1)

    def test_production_drift_before_and_after_admission_never_retries(self):
        driver.freeze(self.audit, self.state)
        self.read_version = 'v2'
        self.assertEqual(self.step(allow_dispatch=True)['event'], 'service_version_drift')
        self.assertEqual(len(self.started), 0)
        self.read_version = 'v1'
        self.assertEqual(self.step(allow_dispatch=True)['event'], 'one_execution_admitted')
        self.read_version = 'v2'
        self.assertEqual(self.step(allow_dispatch=True)['event'], 'service_version_drift')
        self.read_version = 'v1'
        self.assertEqual(self.step(allow_dispatch=True)['event'], 'recorded_result_requires_manual_review')
        self.assertEqual(len(self.started), 1)

    def test_runtime_scope_tampering_is_detected_before_any_write(self):
        driver.freeze(self.audit, self.state)
        state = driver.load(self.state)
        state['cases'][0]['automation_id'] = 'another'
        driver.storage.write_json(self.state, state)
        with self.assertRaisesRegex(ValueError, 'frozen_scope_modified'):
            self.step(allow_dispatch=True)
        self.assertFalse(self.started)


if __name__=='__main__':
    unittest.main()
