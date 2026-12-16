import json
import tempfile
import unittest
from pathlib import Path

from journey.web_open_checks import evaluate_open, evaluate_search_open


class WebOpenChecksTests(unittest.TestCase):
    def evaluate(self, events):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'events.jsonl'
            path.write_text(''.join(json.dumps(event) + '\n' for event in events))
            return evaluate_open(path, 'task', 'open', 'https://example.org/file', 'unique-value')

    def call(self, url='https://example.org/file', task='task'):
        return {'kind': 'tool_call', 'task_id': task, 'payload': {'tool_id': 'moi_web_open',
                'call_id': 'call', 'arguments': {'url': url}}}

    def result(self, output, *, success=True):
        return {'kind': 'tool_result', 'task_id': 'task', 'payload': {'tool_id': 'moi_web_open',
                'call_id': 'call', 'success': success, 'output': output}}

    def test_open_must_target_url_and_return_expected_content(self):
        result = self.result({'output': {'ok': True, 'url': 'https://example.org/file', 'content': 'unique-value'}})
        checks, blocked = self.evaluate([self.call(), result])
        self.assertTrue(all(check['passed'] for check in checks))
        self.assertIsNone(blocked)
        for events in ([result], [self.call('https://example.org/other'), result], [self.call(task='other'), result]):
            checks, _ = self.evaluate(events)
            self.assertFalse(any(check['passed'] for check in checks))
        wrong = self.result({'output': {'ok': True, 'url': 'https://example.org/file', 'content': 'wrong'}})
        checks, blocked = self.evaluate([self.call(), wrong])
        self.assertTrue(checks[0]['passed'])
        self.assertFalse(checks[1]['passed'])
        self.assertIsNone(blocked)

    def test_environment_failure_and_truncated_output_are_blocked(self):
        quota = self.result({'output': {'ok': False, 'error_code': 'WEB_UNAVAILABLE'}})
        checks, blocked = self.evaluate([self.call(), quota])
        self.assertEqual(blocked, 'WEB_UNAVAILABLE')
        self.assertFalse(checks[1]['passed'])
        truncated = self.result({'truncated': True, 'output': {'ok': True, 'url': 'https://example.org/file', 'content': 'partial'}})
        _, blocked = self.evaluate([self.call(), truncated])
        self.assertEqual(blocked, 'open_content_truncated')
        _, blocked = self.evaluate([self.call()])
        self.assertEqual(blocked, 'open_result_unavailable')

    def search_open_events(self, *, search_first=True, content='maintained for documentation purposes',
                           open_success=True, error_code=None):
        search_call = {'task_id': 'task', 'kind': 'tool_call',
                       'payload': {'tool_id': 'moi_web_search', 'call_id': 'search'}}
        search_result = {'task_id': 'task', 'kind': 'tool_result', 'payload': {
            'tool_id': 'moi_web_search', 'call_id': 'search', 'success': True,
            'output': {'type': 'astra.external_tool_result_summary.v1', 'truncated': True,
                       'preview': 'long content without URL'}}}
        open_call = {'task_id': 'task', 'kind': 'tool_call', 'payload': {
            'tool_id': 'moi_web_open', 'call_id': 'open',
            'arguments': {'url': 'https://www.iana.org/help/example-domains'}}}
        output = {'ok': open_success, 'url': 'https://www.iana.org/help/example-domains',
                  'content': content}
        if error_code:
            output['error_code'] = error_code
        open_result = {'task_id': 'task', 'kind': 'tool_result', 'payload': {
            'tool_id': 'moi_web_open', 'call_id': 'open', 'success': True,
            'output': {'output': output}}}
        ordered = [search_call, search_result, open_call, open_result]
        return ordered if search_first else [open_call, open_result, search_call, search_result]

    def evaluate_search_open(self, events, reply='用于文档示例，来源：https://www.iana.org/help/example-domains'):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'events.jsonl'
            path.write_text(''.join(json.dumps(event) + '\n' for event in events))
            return evaluate_search_open(path, 'task', reply, 'search_agent',
                                        'https://www.iana.org/help/example-domains',
                                        'maintained for documentation purposes', ['文档', '示例'])

    def test_search_then_open_accepts_real_source_despite_truncated_search_summary(self):
        checks, blocked = self.evaluate_search_open(self.search_open_events())
        self.assertTrue(all(check['passed'] for check in checks))
        self.assertIsNone(blocked)
        checks, blocked = self.evaluate_search_open(self.search_open_events(
            content='maintained\nfor documentation purposes'))
        self.assertTrue(all(check['passed'] for check in checks))
        self.assertIsNone(blocked)

    def test_search_open_requires_open_order_content_citation_and_usage(self):
        checks, blocked = self.evaluate_search_open(self.search_open_events(search_first=False))
        self.assertFalse(checks[1]['passed'])
        self.assertIsNone(blocked)
        checks, blocked = self.evaluate_search_open(self.search_open_events(content='wrong'))
        self.assertTrue(checks[1]['passed'])
        self.assertFalse(checks[2]['passed'])
        self.assertIsNone(blocked)
        checks, _ = self.evaluate_search_open(self.search_open_events(), reply='没有链接也没有用途')
        self.assertFalse(checks[3]['passed'])
        self.assertFalse(checks[4]['passed'])

    def test_search_open_requires_search_and_readable_source(self):
        events = self.search_open_events()[2:]
        checks, _ = self.evaluate_search_open(events)
        self.assertFalse(checks[0]['passed'])
        self.assertFalse(checks[1]['passed'])
        checks, blocked = self.evaluate_search_open(self.search_open_events(
            open_success=False, error_code='WEB_UNAVAILABLE'))
        self.assertFalse(checks[1]['passed'])
        self.assertEqual(blocked, 'WEB_UNAVAILABLE')
        checks, blocked = self.evaluate_search_open(self.search_open_events()[:2])
        self.assertFalse(checks[1]['passed'])
        self.assertIsNone(blocked)


if __name__ == '__main__':
    unittest.main()
