import copy
import json
import tempfile
import unittest
from pathlib import Path

from journey.sql_path_scoring import adjust_score, evaluate_sql_paths


QUERY = 'SELECT 17 * 19 AS product'


def chain():
    events = []
    for index, (command, output) in enumerate([
        ('execute --query "' + QUERY + '"', {'query_id': 'q'}),
        ('describe-query --query-id q', {'query_id': 'q', 'statement_id': 's', 'status': 'success'}),
        ('query-result --statement-id s', {'query_id': 'q', 'statement_id': 's', 'status': 'success',
         'columns': [{'name': 'product'}], 'result': [[{'String': '323', 'Valid': True}]]}),
    ]):
        common = {'task_id': 'task', 'workspace_id': 'ws'}
        events.append({**common, 'kind': 'tool_call', 'payload': {'call_id': str(index),
                       'tool_id': 'mcp__moi-tools__bash', 'arguments': {'command': 'moi-cli sql ' + command}}})
        events.append({**common, 'kind': 'tool_result', 'payload': {'call_id': str(index), 'success': True,
                       'output': {'output': {'exit_code': 0, 'stdout': json.dumps(output)}}}})
    return events


class SqlPathScoringTests(unittest.TestCase):
    def evaluate(self, events):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.jsonl'
            path.write_text(''.join(json.dumps(item) + '\n' for item in events))
            return evaluate_sql_paths(path, 'task', 'sql', QUERY, 'product', '323', 'ws')

    def test_async_chain_passes_functional_checks_but_halves_whole_score_once(self):
        checks, blocked = self.evaluate(chain())
        self.assertTrue(all(item['passed'] for item in checks))
        self.assertIsNone(blocked)
        score, metadata = adjust_score('100.00', checks)
        self.assertEqual(score, '50.00')
        self.assertEqual(metadata['functional_score'], '100.00')
        self.assertEqual(adjust_score('75.00', checks)[0], '37.50')
        self.assertIsNone(adjust_score(None, checks)[0])

    def test_mismatched_query_statement_task_workspace_and_order_never_prove_result(self):
        for mutation in ('query', 'statement', 'task', 'workspace', 'order', 'value', 'truncated'):
            with self.subTest(mutation=mutation):
                events = chain()
                if mutation == 'query':
                    events[2]['payload']['arguments']['command'] = 'moi-cli sql describe-query --query-id other'
                elif mutation == 'statement':
                    events[4]['payload']['arguments']['command'] = 'moi-cli sql query-result --statement-id other'
                elif mutation in {'task', 'workspace'}:
                    events[4][mutation + '_id'] = 'other'
                    events[5][mutation + '_id'] = 'other'
                elif mutation == 'order':
                    events = events[4:] + events[:4]
                else:
                    output = events[5]['payload']['output']['output']
                    data = json.loads(output['stdout'])
                    if mutation == 'value':
                        data['result'][0][0]['String'] = '999'
                    else:
                        data['truncated'] = True
                    output['stdout'] = json.dumps(data)
                checks, _ = self.evaluate(events)
                self.assertFalse(checks[1]['passed'])

    def test_inline_run_keeps_full_credit_and_help_does_not_count_as_secondary(self):
        events = chain()
        events = events[:2] + events[4:]
        events[0]['payload']['arguments']['command'] = 'moi-cli sql execute --help'
        events[2]['payload']['arguments']['command'] = 'moi-cli sql run --query "' + QUERY + '"'
        checks, _ = self.evaluate(events)
        self.assertTrue(all(item['passed'] for item in checks))
        self.assertEqual(adjust_score('100.00', checks)[0], '100.00')

    def test_mentions_and_wrong_workspace_do_not_count_as_executed_sql(self):
        for command in ('echo moi-cli sql execute --query "' + QUERY + '"',
                        'moi-cli sql execute --workspace-id other --query "' + QUERY + '"'):
            events = copy.deepcopy(chain())
            events[0]['payload']['arguments']['command'] = command
            checks, _ = self.evaluate(events)
            self.assertFalse(checks[0]['passed'])
            self.assertFalse(checks[1]['passed'])


if __name__ == '__main__':
    unittest.main()
