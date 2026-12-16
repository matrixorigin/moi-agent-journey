"""Verify a specific web-open call and its returned content."""
import json
import re

from .search_checks import BLOCKED_CODES, SEARCH_TOOLS, URL_PATTERN, url_identity


def normalized_text(value):
    return re.sub(r'\s+', ' ', value).strip()


def evaluate_search_open(path, task_id, reply, session_id, expected_url, expected_content,
                         answer_contains, *, expected_tool='moi_web_search'):
    """Verify search followed by a real source read, citation and requested meaning."""
    target = url_identity(expected_url)
    if (not target or not isinstance(expected_content, str) or not expected_content or
            expected_tool not in SEARCH_TOOLS or not isinstance(answer_contains, list) or
            not answer_contains or any(not isinstance(item, str) or not item for item in answer_contains)):
        raise ValueError('invalid_search_open_assertion')
    search_positions, open_calls, open_results = [], {}, {}
    for position, line in enumerate(path.read_text(encoding='utf-8').splitlines()):
        event = json.loads(line)
        payload = event.get('payload')
        if event.get('task_id') != task_id or not isinstance(payload, dict):
            continue
        tool = payload.get('tool_id') or payload.get('tool')
        call_id = payload.get('call_id')
        if not isinstance(call_id, str) or not call_id:
            continue
        if tool == expected_tool and event.get('kind') == 'tool_call':
            search_positions.append(position)
        elif tool == 'moi_web_open':
            if event.get('kind') == 'tool_call':
                arguments = payload.get('arguments')
                if isinstance(arguments, dict) and url_identity(arguments.get('url')) == target:
                    open_calls[call_id] = position
            elif event.get('kind') == 'tool_result':
                open_results[call_id] = payload
    opened, content_ok, blocked = False, False, None
    for call_id, position in open_calls.items():
        if not search_positions or min(search_positions) >= position:
            continue
        payload = open_results.get(call_id)
        if not payload:
            blocked = blocked or 'open_result_unavailable'
            continue
        wrapper = payload.get('output')
        output = wrapper.get('output') if isinstance(wrapper, dict) else None
        if not isinstance(output, dict):
            blocked = blocked or 'open_result_unavailable'
            continue
        code = output.get('error_code')
        if isinstance(code, str) and code in BLOCKED_CODES:
            blocked = blocked or code
        if (payload.get('success') is True and output.get('ok') is True and
                url_identity(output.get('url')) == target and isinstance(output.get('content'), str)):
            opened = True
            if normalized_text(expected_content) in normalized_text(output['content']):
                content_ok = True
            elif wrapper.get('truncated') is True:
                blocked = blocked or 'open_content_truncated'
    answer_urls = {value for match in URL_PATTERN.findall(reply) if (value := url_identity(match))}
    answer_ok = all(marker in reply for marker in answer_contains)
    if content_ok:
        blocked = None
    checks = [
        {'session': session_id, 'rule': '调用联网搜索', 'passed': bool(search_positions),
         'detail': '' if search_positions else 'search_call_missing'},
        {'session': session_id, 'rule': '搜索后实际打开指定来源', 'passed': opened,
         'detail': '' if opened else 'open_call_missing_or_url_mismatch'},
        {'session': session_id, 'rule': '打开页面包含用途依据', 'passed': content_ok,
         'detail': '' if content_ok else blocked or 'open_content_mismatch_or_failed'},
        {'session': session_id, 'rule': '答复引用实际打开来源', 'passed': target in answer_urls,
         'detail': '' if target in answer_urls else 'opened_source_not_cited'},
        {'session': session_id, 'rule': '回答包含预期用途说明', 'passed': answer_ok,
         'detail': '' if answer_ok else 'answer_usage_mismatch'},
    ]
    return checks, blocked


def evaluate_open(path, task_id, session_id, expected_url, expected_content):
    target = url_identity(expected_url)
    if not target or not isinstance(expected_content, str) or not expected_content:
        raise ValueError('invalid_web_open_assertion')
    calls, results = set(), {}
    for line in path.read_text(encoding='utf-8').splitlines():
        event = json.loads(line)
        payload = event.get('payload')
        if event.get('task_id') != task_id or not isinstance(payload, dict) or payload.get('tool_id') != 'moi_web_open':
            continue
        call_id = payload.get('call_id')
        if not isinstance(call_id, str) or not call_id:
            continue
        if event.get('kind') == 'tool_call':
            args = payload.get('arguments')
            if isinstance(args, dict) and url_identity(args.get('url')) == target:
                calls.add(call_id)
        elif event.get('kind') == 'tool_result':
            results[call_id] = payload
    opened, blocked = False, None
    for call_id in calls:
        payload = results.get(call_id)
        if not payload:
            blocked = blocked or 'open_result_unavailable'
            continue
        wrapper = payload.get('output')
        output = wrapper.get('output') if isinstance(wrapper, dict) else None
        if not isinstance(output, dict):
            blocked = blocked or 'open_result_unavailable'
            continue
        code = output.get('error_code')
        if isinstance(code, str) and code in BLOCKED_CODES:
            blocked = blocked or code
        if (payload.get('success') is True and output.get('ok') is True and
                url_identity(output.get('url')) == target and isinstance(output.get('content'), str)):
            if expected_content in output['content']:
                opened = True
            elif wrapper.get('truncated') is True:
                blocked = blocked or 'open_content_truncated'
    if opened:
        blocked = None
    checks = [
        {'session': session_id, 'rule': '实际打开指定网页', 'passed': bool(calls),
         'detail': '' if calls else 'open_call_missing_or_url_mismatch'},
        {'session': session_id, 'rule': '网页返回预期内容', 'passed': opened,
         'detail': '' if opened else blocked or 'open_content_mismatch_or_failed'},
    ]
    return checks, blocked
