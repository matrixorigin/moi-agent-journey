import copy
import json
import tempfile
import unittest
from pathlib import Path

from journey.skill_file_checks import check_skill_file_read, skill_file_read_paths


class SkillFileChecksTests(unittest.TestCase):
    def setUp(self):
        self.skill_path = 'skills/workspace/hash/v1/SKILL.md'
        self.contract_path = 'reference/skills/workspace/hash-v1.json'
        self.expected = {'id': 'skill-current', 'workspace_id': 'ws',
                         'agent_id': 'agent', 'content': 'PROJECT-CURRENT'}

    def contract(self):
        return {'instruction_path': self.skill_path, 'files': [self.skill_path],
                'skill': {'id': 'skill-current', 'workspace_id': 'ws', 'status': 'active',
                          'metadata': {'agent_id': 'agent', 'agent_package_custom_skill': True}}}

    def events(self, command=None, stdout=None):
        command = command or ('cat ' + self.skill_path + "; echo '--- contract ---'; cat " + self.contract_path)
        if stdout is None:
            stdout = 'The public project code is PROJECT-CURRENT.\n--- contract ---\n' + json.dumps(self.contract())
        return [
            {'task_id': 'task', 'kind': 'tool_call', 'payload': {'tool_id': 'mcp__moi-tools__bash',
             'call_id': 'read', 'arguments': {'command': command}}},
            {'task_id': 'task', 'kind': 'tool_result', 'payload': {'tool_id': 'mcp__moi-tools__bash',
             'call_id': 'read', 'success': True, 'output': {'output': {
                 'exit_code': 0, 'output_truncated': False, 'stdout': stdout}}}},
        ]

    def evaluate(self, events, expected=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.jsonl'
            path.write_text(''.join(json.dumps(event) + '\n' for event in events))
            return check_skill_file_read(path, 'task', 'embedded', expected or self.expected)

    def test_reads_current_skill_then_contract_and_verifies_identity(self):
        for contract_path in ('reference/skills/hash-v1.json', 'reference/skills/workspace/hash-v1.json',
                              'reference/skills/user/hash-v1.json'):
            with self.subTest(contract_path=contract_path):
                self.contract_path = contract_path
                check, blocked = self.evaluate(self.events())
                self.assertTrue(check['passed'])
                self.assertIsNone(blocked)

    def test_wrong_identity_status_content_task_and_legacy_tool_fail(self):
        for defect in ('id', 'workspace_id', 'agent_id', 'content', 'status', 'task', 'legacy_tool'):
            with self.subTest(defect=defect):
                events = self.events()
                expected = copy.deepcopy(self.expected)
                if defect in expected:
                    expected[defect] = 'wrong'
                elif defect == 'status':
                    contract = self.contract()
                    contract['skill']['status'] = 'archived'
                    events = self.events(stdout='PROJECT-CURRENT' + json.dumps(contract))
                elif defect == 'task':
                    events[0]['task_id'] = events[1]['task_id'] = 'other'
                else:
                    events = [{'task_id': 'task', 'kind': 'tool_result', 'payload': {
                        'tool_id': 'skill', 'call_id': 'old', 'success': True}}]
                check, blocked = self.evaluate(events, expected)
                self.assertFalse(check['passed'])
                self.assertIsNone(blocked)

    def test_unreadable_or_truncated_evidence_is_blocked_not_passed(self):
        events = self.events()[:1]
        check, blocked = self.evaluate(events)
        self.assertFalse(check['passed'])
        self.assertEqual(blocked, 'skill_file_evidence_unavailable')
        events = self.events()
        events[1]['payload']['output']['output']['output_truncated'] = True
        check, blocked = self.evaluate(events)
        self.assertFalse(check['passed'])
        self.assertEqual(blocked, 'skill_file_evidence_unavailable')

    def test_only_literal_workspace_relative_reads_are_accepted(self):
        valid = 'cat ' + self.skill_path + '; cat ' + self.contract_path
        self.assertEqual(skill_file_read_paths(valid), [self.skill_path, self.contract_path])
        for command in ('cd elsewhere; ' + valid,
                        'cat ' + self.contract_path + '; cat ' + self.skill_path,
                        'cat ' + self.skill_path,
                        'echo PROJECT-CURRENT; ' + valid,
                        'cat > script <<EOF\n' + valid + '\nEOF',
                        'cat /tmp/SKILL.md; cat ' + self.contract_path):
            with self.subTest(command=command):
                self.assertIsNone(skill_file_read_paths(command))


if __name__ == '__main__':
    unittest.main()
