"""Versioned SQL route evidence and the user-approved asynchronous-route discount."""
import argparse
import copy
import hashlib
import json
import re
import shlex
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .shell_output import strip_exit_echo
from .sql_checks import (cli_output, evaluate_sql, is_output_limit_tail,
                         strip_diagnostic_replay, strip_directory_setup)


POLICY = 'sql-path-score-v1'
SECONDARY_FACTOR = Decimal('0.5')


def enabled(case):
    policy = case.get('sql_path_scoring')
    if policy is None:
        return False
    if policy != POLICY or case.get('id') != 'J2-13':
        raise ValueError('unsupported_sql_path_scoring_policy')
    return True


def parse_command(command, workspace_id):
    """Accept one literal CLI operation, never a mention inside unrelated shell text."""
    if not isinstance(command, str):
        return None
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=';')
        lexer.whitespace_split, lexer.commenters = True, ''
        parts, capture = strip_exit_echo(list(lexer))
        parts, diagnostic = strip_diagnostic_replay(parts)
        capture = diagnostic or capture
        parts = strip_directory_setup(parts)
    except (ValueError, TypeError):
        return None
    if not parts or parts[0] != 'moi-cli':
        return None
    index, options = 1, {}
    while index < len(parts) and parts[index] != 'sql':
        flag = parts[index]
        if flag in {'-o', '-no-interactive'}:
            index += 1
        elif flag in {'--workspace-id', '-workspace-id'} and index + 1 < len(parts):
            options['workspace-id'] = parts[index + 1]
            index += 2
        else:
            return None
    if parts[index:index + 1] != ['sql'] or index + 1 >= len(parts):
        return None
    operation, index = parts[index + 1], index + 2
    allowed = {'execute': {'query', 'db', 'limit', 'workspace-id'},
               'describe-query': {'query-id', 'workspace-id'},
               'query-result': {'statement-id', 'limit', 'offset', 'workspace-id'}}
    if operation not in allowed:
        return None
    while index < len(parts):
        if is_output_limit_tail(parts[index:]):
            break
        flag = parts[index].lstrip('-')
        if not parts[index].startswith('-') or flag not in allowed[operation] or index + 1 >= len(parts):
            return None
        if flag in options:
            return None
        options[flag] = parts[index + 1]
        index += 2
    if options.get('workspace-id', workspace_id) != workspace_id:
        return None
    return operation, options, capture


def response(payload, capture):
    if not isinstance(payload, dict) or payload.get('success') is not True:
        return None
    wrapper = payload.get('output')
    output = wrapper.get('output') if isinstance(wrapper, dict) else None
    if not isinstance(output, dict) or output.get('output_truncated') is True:
        return None
    text, exit_code = cli_output(output, capture)
    if output.get('exit_code') != 0 or exit_code != 0:
        return None
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def normalized(query):
    return re.sub(r'\s+', '', query).rstrip(';').casefold()


def evaluate_sql_paths(path, task_id, session_id, query, column, value, workspace_id):
    checks, blocked = evaluate_sql(path, task_id, session_id, query, column, value, workspace_id)
    # Preserve event ordering, deduplicate mirrored events, and never join across tasks/workspaces.
    operations, results, seen = [], {}, set()
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        event = json.loads(line)
        if event.get('task_id') != task_id or event.get('workspace_id', workspace_id) != workspace_id:
            continue
        payload = event.get('payload') or {}
        call_id = payload.get('call_id')
        key = (event.get('kind'), call_id)
        if not call_id or key in seen:
            continue
        seen.add(key)
        if event.get('kind') == 'tool_result':
            results[call_id] = (len(seen), payload)
        elif event.get('kind') == 'tool_call' and payload.get('tool_id') == 'mcp__moi-tools__bash':
            parsed = parse_command((payload.get('arguments') or {}).get('command'), workspace_id)
            if parsed:
                operations.append((len(seen), call_id, *parsed))

    starts, descriptions, reads = [], [], []
    used_secondary = False
    for order, call_id, operation, options, capture in operations:
        recorded = results.get(call_id)
        output = response(recorded[1], capture) if recorded and recorded[0] > order else None
        if output and output.get('workspace_id', workspace_id) != workspace_id:
            output = None
        if operation == 'execute' and normalized(options.get('query', '')) == normalized(query):
            used_secondary = True
            if output and isinstance(output.get('query_id'), str) and output['query_id']:
                starts.append((recorded[0], call_id, output['query_id']))
        elif operation == 'describe-query' and output and output.get('status') == 'success':
            if (output.get('query_id') == options.get('query-id') and
                    isinstance(output.get('statement_id'), str) and output['statement_id']):
                descriptions.append((order, recorded[0], call_id, output['query_id'], output['statement_id']))
        elif operation == 'query-result' and output:
            reads.append((order, call_id, options.get('statement-id'), output))

    evidence = []
    for start_order, start_id, query_id in starts:
        for describe_order, end_order, describe_id, described_query, statement_id in descriptions:
            if describe_order <= start_order or described_query != query_id:
                continue
            for read_order, read_id, requested_statement, output in reads:
                if (read_order <= end_order or requested_statement != statement_id or
                        output.get('query_id') != query_id or output.get('statement_id') != statement_id or
                        output.get('status') != 'success' or output.get('truncated') is True):
                    continue
                columns, rows = output.get('columns', []), output.get('result', [])
                if not isinstance(columns, list) or not isinstance(rows, list):
                    continue
                positions = [i for i, item in enumerate(columns) if isinstance(item, dict) and item.get('name') == column]
                if len(positions) != 1 or len(rows) != 1 or not isinstance(rows[0], list):
                    continue
                index = positions[0]
                cell = rows[0][index] if index < len(rows[0]) else None
                if isinstance(cell, dict) and cell.get('Valid') is True and str(cell.get('String')) == value:
                    evidence = [start_id, describe_id, read_id]
                    break
    if starts:
        checks[0].update(passed=True, detail='')
    if evidence:
        checks[1].update(passed=True, detail='')
        blocked = None
    elif used_secondary and not checks[1]['passed']:
        checks[1]['detail'] = 'sql_async_chain_not_verified'
    metadata = {'policy': POLICY, 'path': 'secondary_async' if used_secondary else 'primary_or_unobserved',
                'factor': '0.50' if used_secondary else '1.00', 'task_id': task_id,
                'verified_async_call_ids': evidence}
    for check in checks:
        check['sql_path_scoring'] = copy.deepcopy(metadata)
    return checks, blocked


def adjust_score(functional_score, checks):
    """Discount the whole case once; the four functional checks remain equal-weight."""
    paths = [item['sql_path_scoring'] for item in checks if item.get('sql_path_scoring')]
    if not paths:
        return functional_score, {}
    if any(item.get('policy') != POLICY for item in paths):
        raise ValueError('unsupported_sql_path_scoring_policy')
    secondary = any(item['path'] == 'secondary_async' for item in paths)
    factor = SECONDARY_FACTOR if secondary else Decimal(1)
    score = (format((Decimal(functional_score) * factor).quantize(Decimal('.01'), rounding=ROUND_HALF_UP), '.2f')
             if functional_score is not None else None)
    return score, {'scoring_policy': POLICY, 'functional_score': functional_score,
                   'path_classification': 'secondary_async' if secondary else 'primary_or_unobserved',
                   'path_factor': format(factor, '.2f')}


def main():
    parser = argparse.ArgumentParser(description='Derive a versioned SQL score from saved evidence only.')
    parser.add_argument('--result', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    source = Path(args.result).resolve()
    result = json.loads(source.read_text())
    if result.get('case_id') != 'J2-13':
        raise ValueError('sql_path_policy_only_supports_J2-13')
    checks = copy.deepcopy(result['validation']['checks'])
    tasks = [item for item in result['tasks'] if item.get('phase') == 'sql:query']
    if not tasks:
        raise ValueError('sql_task_missing')
    sql_checks, _ = evaluate_sql_paths(source.parent / 'events.jsonl', tasks[-1]['task_id'], 'sql',
                                      'SELECT 17 * 19 AS product', 'product', '323', result['target_workspace_id'])
    replacements = {(item['session'], item['rule']): item for item in sql_checks}
    checks = [replacements.get((item.get('session'), item['rule']), item) for item in checks]
    if len(checks) != 4:
        raise ValueError('sql_path_policy_requires_four_checks')
    unscored = result.get('blocked') or result.get('harness_errors') or result.get('status') in {'error', 'blocked', 'not_run'}
    functional = None if unscored else format(Decimal(sum(item['passed'] for item in checks)) * 25, '.2f')
    score, metadata = adjust_score(functional, checks)
    report = {'case_id': 'J2-13', 'source': str(source),
              'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
              'historical_score': (result.get('always_assert') or {}).get('score'),
              **metadata, 'score': score, 'checks': checks, 'production_rerun': False}
    with Path(args.output).open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: report[key] for key in ('case_id', 'functional_score', 'path_factor', 'score')}))


if __name__ == '__main__':
    main()
