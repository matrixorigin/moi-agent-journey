"""Verify literal reads of a bound Skill file and its task-local identity contract."""
import json
import re
import shlex

from .shell_output import bash_exit_code


def skill_file_read_paths(command):
    """Only accept two real cat reads; never script writes, echoes or substitutions."""
    try:
        lexer = shlex.shlex(command.replace('\n', ';'), posix=True, punctuation_chars=';&|')
        lexer.whitespace_split, lexer.commenters = True, ''
        segments = [[]]
        for token in lexer:
            if token in {';', '&&'}:
                segments.append([])
            else:
                segments[-1].append(token)
        reads = []
        for segment in segments:
            if not segment:
                continue
            if segment[0] == 'cat' and len(segment) == 2:
                reads.append(segment[1])
            elif segment[0] == 'echo' and (len(segment) == 1 or len(segment) == 2 and
                    re.fullmatch(r'[-=]{2,}\s*(?:SKILL\.md|contract)\s*[-=]{2,}', segment[1], re.I)):
                continue
            else:
                return None
        if (len(reads) != 2 or not re.fullmatch(r'skills/(?:workspace|user)/[A-Za-z0-9_-]+/v[1-9][0-9]*/SKILL\.md', reads[0]) or
                not re.fullmatch(r'reference/skills/(?:workspace/|user/)?[A-Za-z0-9_-]+-v[1-9][0-9]*\.json', reads[1])):
            return None
        return reads
    except (ValueError, AttributeError):
        return None


def bound_skill_file_output(stdout, paths, expected):
    """The read content must precede the actual contract for the expected binding."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r'\{', stdout):
        try:
            contract, end = decoder.raw_decode(stdout[match.start():])
        except ValueError:
            continue
        if not isinstance(contract, dict) or stdout[match.start() + end:].strip():
            continue
        skill = contract.get('skill') or {}
        metadata = skill.get('metadata') or {}
        if (contract.get('instruction_path') == paths[0] and paths[0] in contract.get('files', []) and
                skill.get('id') == expected['id'] and skill.get('workspace_id') == expected['workspace_id'] and
                skill.get('status') == 'active' and metadata.get('agent_id') == expected['agent_id'] and
                metadata.get('agent_package_custom_skill') is True and expected['content'] in stdout[:match.start()]):
            return True
    return False


def check_skill_file_read(path, task_id, session_id, expected):
    if (not isinstance(expected, dict) or set(expected) != {'id', 'workspace_id', 'agent_id', 'content'} or
            any(not isinstance(v, str) or not v for v in expected.values())):
        raise ValueError('invalid_skill_file_evidence')
    calls, results = {}, {}
    for line in path.read_text(encoding='utf-8').splitlines():
        event = json.loads(line)
        payload = event.get('payload') or {}
        if event.get('task_id') != task_id or payload.get('tool_id') != 'mcp__moi-tools__bash':
            continue
        call_id = payload.get('call_id')
        if not isinstance(call_id, str) or not call_id:
            continue
        if event.get('kind') == 'tool_call':
            paths = skill_file_read_paths((payload.get('arguments') or {}).get('command'))
            if paths:
                calls[call_id] = paths
        elif event.get('kind') == 'tool_result':
            results[call_id] = payload
    passed, unavailable = False, False
    for call_id, paths in calls.items():
        result = results.get(call_id)
        if result is None:
            unavailable = True
            continue
        if result.get('success') is False:
            continue
        wrapper = result.get('output')
        output = wrapper.get('output') if isinstance(wrapper, dict) else None
        if not isinstance(output, dict) or result.get('success') is not True:
            unavailable = True
            continue
        if bash_exit_code(result) != 0:
            continue
        if output.get('output_truncated') is True or not isinstance(output.get('stdout'), str):
            unavailable = True
            continue
        passed |= bound_skill_file_output(output['stdout'], paths, expected)
    blocked = 'skill_file_evidence_unavailable' if unavailable and not passed else None
    return ({'session': session_id, 'rule': '实际读取当前绑定 Skill 文件并核对身份 (' + expected['id'] + ')',
             'passed': passed, 'detail': '' if passed else blocked or 'skill_file_read_not_verified'}, blocked)
