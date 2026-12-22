#!/usr/bin/env python3
"""Pre-development RED evidence, independent of post-development patch receipts.

Only ``run`` produces evidence. A reviewed manifest baseline_argv must execute
on an isolated checkout and report actual assertion failures; PASS/exit 0 and
environment failures cannot satisfy RED. Latest-generation state is fail-closed.
These are controlled execution records, not signatures against workspace owners.
Commands run from the baseline root; use {bundle_root} for plugin tool paths.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

import yaml

from verification_contract import (ROOT, artifact_lock, atomic_bytes, atomic_json,
                                   canonical, catalog, read_json, sha)

VERSION = 1
DIRECTORY = '.verification/red'
CONTEXT = '.verification/context.json'


def _profile(module, root):
    if not isinstance(module, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', module):
        raise ValueError('invalid RED module')
    profile = yaml.safe_load((Path(root) / 'references' / module / '_manifest.yaml').read_text(encoding='utf-8'))
    if not isinstance(profile, dict) or profile.get('module') != module:
        raise ValueError('invalid RED profile')
    return profile


def requires_red(profile):
    return 'pre-dev' in profile.get('execution_policy', {}).get('test_timing', [])


def baseline_entries(profile):
    """Capability is separate from proof; every required test entry needs RED."""
    entries = [entry for entry in profile.get('verification', [])
               if entry.get('required') and 'test_report' in entry.get('expected_artifacts', [])]
    if not entries:
        raise ValueError('BLOCKED: pre-dev requires real baseline-capable test runners; deferred is not RED')
    seen = set()
    for entry in entries:
        eid = entry.get('id')
        runner = entry.get('runner', {})
        command = runner.get('baseline_argv')
        if (not isinstance(eid, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', eid)
                or eid in {'.', '..'} or eid in seen):
            raise ValueError('invalid/duplicate RED verification id')
        seen.add(eid)
        if (entry.get('verification_level') == 'deferred'
                or runner.get('supports_baseline') is not True
                or not isinstance(command, list) or not command
                or any(not isinstance(arg, str) or not arg for arg in command)):
            raise ValueError('BLOCKED: baseline runner requires supports_baseline and baseline_argv: ' + eid)
    return entries


def _git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.PIPE).decode('utf-8').strip()


def _path(workspace, relative):
    if not isinstance(relative, str) or not relative:
        raise ValueError('RED input must be a workspace-relative file')
    raw = Path(relative)
    if raw.is_absolute() or '..' in raw.parts or '\\' in relative or ':' in relative:
        raise ValueError('unsafe RED input path: ' + relative)
    path = workspace / raw
    if path.is_symlink() or not path.resolve().is_relative_to(workspace.resolve()) or not path.is_file():
        raise ValueError('missing/unsafe RED input file: ' + relative)
    if path.stat().st_size == 0:
        raise ValueError('empty RED input file: ' + relative)
    return path


def _design_inputs(workspace, root):
    contract = catalog(root)
    dependencies = contract.get('test_artifact_dependencies', {}).get('pre-dev')
    if not isinstance(dependencies, list) or not dependencies:
        raise ValueError('missing pre-dev dependency contract')
    files = []
    for aid in dependencies:
        if aid == 'delta_spec':
            matches = sorted((workspace / 'delta').glob('**/spec.md'))
            if not matches:
                raise ValueError('missing RED dependency: delta_spec')
            files.extend(path.relative_to(workspace).as_posix() for path in matches)
        else:
            files.append(contract['artifact_files'][aid])
    return {name: sha(_path(workspace, name).read_bytes()) for name in sorted(set(files))}


def _plan(workspace, plan_path, entries):
    raw = read_json(_path(workspace, plan_path))
    if not isinstance(raw, dict) or set(raw) != {'version', 'entries'} or type(raw['version']) is not int or raw['version'] != VERSION:
        raise ValueError('invalid RED plan schema')
    rows = raw['entries']
    if not isinstance(rows, list):
        raise ValueError('RED plan entries must be a list')
    result = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'verification_id', 'test_inputs', 'expected_cases'}:
            raise ValueError('invalid RED plan entry')
        eid = row['verification_id']
        if not isinstance(eid, str) or eid in result:
            raise ValueError('invalid/duplicate RED plan id')
        for key in ('test_inputs', 'expected_cases'):
            values = row[key]
            if (not isinstance(values, list) or not values
                    or any(not isinstance(value, str) or not value.strip() for value in values)
                    or len(values) != len(set(values))):
                raise ValueError('invalid RED plan ' + key)
        result[eid] = row
    if set(result) != {entry['id'] for entry in entries}:
        raise ValueError('RED plan must cover every required baseline entry exactly once')
    return result


def _binding(workspace, module, identity, run_id, plan_path, entries, root):
    plan = _plan(workspace, plan_path, entries)
    inputs = sorted({name for row in plan.values() for name in row['test_inputs']})
    return dict(version=VERSION, identity=identity, run_id=run_id,
                profile_sha256=sha((Path(root) / 'references' / module / '_manifest.yaml').read_bytes()),
                contract_sha256=sha((Path(root) / 'references/_shared/catalog.yaml').read_bytes()),
                design_inputs=_design_inputs(workspace, root), plan_path=plan_path,
                plan_sha256=sha(_path(workspace, plan_path).read_bytes()),
                test_inputs={name: sha(_path(workspace, name).read_bytes()) for name in inputs})


def _tracked_digest(repo):
    """Raw bytes detect normalization changes that git diff may hide."""
    names = subprocess.check_output(['git', '-C', str(repo), 'ls-files', '-z']).split(b'\0')
    records = []
    for raw in names:
        if not raw:
            continue
        name = os.fsdecode(raw)
        path = repo / name
        if path.is_symlink():
            if not path.resolve().is_relative_to(repo.resolve()):
                raise ValueError('source symlink points outside isolated baseline: ' + name)
            record = [name, 'symlink', os.readlink(path)]
        elif path.is_file():
            record = [name, 'file', sha(path.read_bytes()), path.stat().st_mode & 0o777]
        else:
            raise ValueError('baseline tracked file disappeared: ' + name)
        records.append(record)
    return sha(canonical(records))


def _validate_case_result(result, exit_code, output, baseline, expected):
    if type(exit_code) is not int or exit_code <= 0 or 129 <= exit_code <= 192:
        raise ValueError('RED requires an actual assertion-failure exit, not PASS or signal termination')
    if (not isinstance(result, dict) or set(result) != {'version', 'baseline_commit', 'cases'}
            or type(result['version']) is not int or result['version'] != VERSION
            or result['baseline_commit'] != baseline or not isinstance(result['cases'], list)):
        raise ValueError('invalid baseline result schema/identity')
    seen = set()
    log = output.decode('utf-8', 'replace')
    for case in result['cases']:
        if (not isinstance(case, dict) or set(case) != {'id', 'outcome', 'evidence'}
                or not isinstance(case['id'], str) or case['id'] in seen
                or case['id'] not in expected or case['outcome'] != 'assertion_failed'
                or not isinstance(case['evidence'], str) or not case['evidence'].strip()
                or case['evidence'] not in log):
            raise ValueError('RED needs each expected assertion failure and its original log evidence')
        seen.add(case['id'])
    if seen != set(expected):
        raise ValueError('missing expected RED case results')


def _state_path(workspace):
    return workspace / DIRECTORY / 'current.json'


def _publish_state(workspace, generation, phase, detail='', receipt=None):
    with artifact_lock(workspace, 'test_report', 'red-gate'):
        path = _state_path(workspace)
        if phase != 'running':
            current = read_json(path)
            if not isinstance(current, dict) or current.get('generation') != generation:
                raise ValueError('stale or invalid RED generation')
        state = dict(version=VERSION, generation=generation, phase=phase, detail=detail,
                     receipt_sha256=sha(canonical(receipt)) if receipt is not None else None)
        atomic_json(workspace / DIRECTORY / 'history' / generation / 'state.json', state)
        atomic_json(path, state)


def run_red(workspace, module, source_repo, workflow_id, run_id, plan_path, root=ROOT):
    """Execute all baseline entries; never depends on the post-dev context/patch."""
    workspace, source_repo, root = Path(workspace).resolve(), Path(source_repo).resolve(), Path(root).resolve()
    generation = uuid.uuid4().hex
    _publish_state(workspace, generation, 'running')  # invalidate old RED before any preflight
    directory = workspace / DIRECTORY / 'history' / generation
    try:
        profile = _profile(module, root)
        if not requires_red(profile):
            raise ValueError('pre-dev is not enabled by the current profile')
        entries = baseline_entries(profile)
        if not all(isinstance(value, str) and value.strip() for value in (workflow_id, run_id)):
            raise ValueError('RED requires workflow-id/run-id')
        identity_path = workspace / DIRECTORY / 'identity.json'
        with artifact_lock(workspace, 'test_report', 'red-gate'):
            if identity_path.exists():
                identity = read_json(identity_path)
                if any(identity.get(key) != value for key, value in
                       [('module', module), ('source_repo', str(source_repo)), ('workflow_id', workflow_id)]):
                    raise ValueError('RED baseline identity cannot change within a workspace')
            else:
                if (workspace / CONTEXT).exists():
                    raise ValueError('RED must establish its baseline before post-development context initialization')
                identity = dict(version=VERSION, module=module, source_repo=str(source_repo),
                                workflow_id=workflow_id, baseline_commit=_git(source_repo, 'rev-parse', 'HEAD'))
                atomic_json(identity_path, identity)
        baseline = identity['baseline_commit']
        original_head = _git(source_repo, 'rev-parse', 'HEAD')
        if subprocess.run(['git', '-C', str(source_repo), 'merge-base', '--is-ancestor', baseline, original_head],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode != 0:
            raise ValueError('RED baseline is not an ancestor of the source HEAD')
        initial = _binding(workspace, module, identity, run_id, plan_path, entries, root)
        atomic_json(directory / 'inputs.json', initial)
        plan = _plan(workspace, plan_path, entries)
        baseline_repo = directory / 'baseline'
        # --local plus a validated local directory prevents network access.
        subprocess.run(['git', 'clone', '--local', '--no-hardlinks', '--no-checkout', '--', str(source_repo), str(baseline_repo)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run(['git', '-C', str(baseline_repo), 'checkout', '--detach', baseline],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        baseline_digest = _tracked_digest(baseline_repo)
        results = {}
        for entry in entries:
            eid = entry['id']
            execution = directory / eid
            execution.mkdir()
            tests = []
            for name in plan[eid]['test_inputs']:
                saved = execution / 'test-inputs' / name
                atomic_bytes(saved, _path(workspace, name).read_bytes())
                tests.append(str(saved))
            tests_json, cases_json = execution / 'test-inputs.json', execution / 'expected-cases.json'
            atomic_json(tests_json, tests)
            atomic_json(cases_json, plan[eid]['expected_cases'])
            result_path = execution / 'result.json'
            substitutions = dict(baseline_repo=str(baseline_repo), baseline_commit=baseline,
                                 bundle_root=str(root),
                                 result_json=str(result_path), test_inputs_json=str(tests_json),
                                 expected_cases_json=str(cases_json))
            command = list(entry['runner']['baseline_argv'])
            for key, value in substitutions.items():
                command = [arg.replace('{' + key + '}', value) for arg in command]
            env = dict(os.environ)
            env.update({'UB_RED_' + key.upper(): value for key, value in substitutions.items()})
            proc = subprocess.run(command, cwd=baseline_repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            atomic_bytes(execution / 'execution.log', proc.stdout)
            atomic_json(execution / 'command.json', command)
            result = read_json(result_path)
            _validate_case_result(result, proc.returncode, proc.stdout, baseline, plan[eid]['expected_cases'])
            if (_git(baseline_repo, 'rev-parse', 'HEAD') != baseline
                    or _tracked_digest(baseline_repo) != baseline_digest):
                raise ValueError('baseline runner changed the tested source')
            for name in plan[eid]['test_inputs']:
                if sha((execution / 'test-inputs' / name).read_bytes()) != initial['test_inputs'][name]:
                    raise ValueError('baseline runner changed a frozen test input')
            results[eid] = dict(exit_code=proc.returncode, result_sha256=sha(result_path.read_bytes()),
                                log_sha256=sha(proc.stdout), command_sha256=sha(canonical(command)))
        if (canonical(_binding(workspace, module, identity, run_id, plan_path, entries, root)) != canonical(initial)
                or _git(source_repo, 'rev-parse', 'HEAD') != original_head):
            raise ValueError('RED inputs changed during execution')
        receipt = dict(version=VERSION, generation=generation, outcome='RED', binding=initial,
                       baseline_digest=baseline_digest, results=results)
        atomic_json(directory / 'receipt.json', receipt)
        _publish_state(workspace, generation, 'terminal', receipt=receipt)
        return receipt
    except BaseException as exc:
        try:
            _publish_state(workspace, generation, 'blocked', str(exc))
        except (OSError, ValueError, KeyError):
            pass  # an old process must not invalidate a newer generation
        raise


def require_red(workspace, module, root=ROOT, *, source_repo=None, workflow_id=None, run_id=None):
    """Require current RED before develop and closeout; post-dev HEAD may advance."""
    workspace, root = Path(workspace).resolve(), Path(root).resolve()
    profile = _profile(module, root)
    if not requires_red(profile):
        return []
    entries = baseline_entries(profile)
    with artifact_lock(workspace, 'test_report', 'red-gate'):
        state = read_json(_state_path(workspace))
        if (not isinstance(state, dict) or set(state) != {'version', 'generation', 'phase', 'detail', 'receipt_sha256'}
                or type(state['version']) is not int or state['version'] != VERSION
                or state['phase'] != 'terminal' or not isinstance(state['generation'], str)
                or not re.fullmatch(r'[0-9a-f]{32}', state['generation'])):
            raise ValueError('RED gate missing, blocked, or latest execution not terminal')
        directory = workspace / DIRECTORY / 'history' / state['generation']
        receipt = read_json(directory / 'receipt.json')
        if (not isinstance(receipt, dict) or set(receipt) != {'version', 'generation', 'outcome', 'binding', 'baseline_digest', 'results'}
                or type(receipt['version']) is not int or receipt['version'] != VERSION
                or receipt['outcome'] != 'RED' or receipt['generation'] != state['generation']
                or sha(canonical(receipt)) != state['receipt_sha256']
                or canonical(read_json(directory / 'state.json')) != canonical(state)):
            raise ValueError('invalid or modified RED execution receipt')
        identity = read_json(workspace / DIRECTORY / 'identity.json')
        context = read_json(workspace / CONTEXT) if (workspace / CONTEXT).exists() else {}
        expected_source = str(Path(source_repo).resolve()) if source_repo is not None else context.get('source_repo', identity.get('source_repo'))
        expected_workflow = workflow_id if workflow_id is not None else context.get('workflow_id', identity.get('workflow_id'))
        expected_run = run_id if run_id is not None else context.get('run_id', receipt['binding'].get('run_id'))
        if (not isinstance(identity, dict) or set(identity) != {'version', 'module', 'source_repo', 'workflow_id', 'baseline_commit'}
                or type(identity['version']) is not int or identity['version'] != VERSION
                or identity['module'] != module or identity['source_repo'] != expected_source
                or identity['workflow_id'] != expected_workflow):
            raise ValueError('RED workflow/source baseline identity mismatch')
        current = _binding(workspace, module, identity, expected_run, receipt['binding']['plan_path'], entries, root)
        if canonical(current) != canonical(receipt['binding']) or canonical(read_json(directory / 'inputs.json')) != canonical(current):
            raise ValueError('STALE: RED design/test/profile/run binding mismatch')
        if subprocess.run(['git', '-C', expected_source, 'merge-base', '--is-ancestor', identity['baseline_commit'], 'HEAD'],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode != 0:
            raise ValueError('STALE: source HEAD no longer descends from the RED baseline')
        if (_git(directory / 'baseline', 'rev-parse', 'HEAD') != identity['baseline_commit']
                or _tracked_digest(directory / 'baseline') != receipt['baseline_digest']):
            raise ValueError('RED frozen baseline evidence changed')
        plan = _plan(workspace, current['plan_path'], entries)
        if not isinstance(receipt['results'], dict) or set(receipt['results']) != set(plan):
            raise ValueError('RED receipt does not cover every required baseline entry')
        for eid, row in plan.items():
            execution = directory / eid
            saved = receipt['results'][eid]
            output = (execution / 'execution.log').read_bytes()
            result_path = execution / 'result.json'
            if (not isinstance(saved, dict) or set(saved) != {'exit_code', 'result_sha256', 'log_sha256', 'command_sha256'}
                    or sha(output) != saved['log_sha256'] or sha(result_path.read_bytes()) != saved['result_sha256']
                    or sha(canonical(read_json(execution / 'command.json'))) != saved['command_sha256']):
                raise ValueError('RED raw execution evidence changed')
            _validate_case_result(read_json(result_path), saved['exit_code'], output,
                                  identity['baseline_commit'], row['expected_cases'])
            for name in row['test_inputs']:
                if sha((execution / 'test-inputs' / name).read_bytes()) != current['test_inputs'][name]:
                    raise ValueError('RED frozen test evidence changed')
        return [receipt]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['run', 'require'])
    parser.add_argument('--workspace', required=True, type=Path)
    parser.add_argument('--module', required=True)
    parser.add_argument('--source-repo', type=Path)
    parser.add_argument('--workflow-id')
    parser.add_argument('--run-id')
    parser.add_argument('--plan', help='workspace-relative RED plan JSON (run only)')
    args = parser.parse_args(argv)
    if args.action == 'run':
        if not all((args.source_repo, args.workflow_id, args.run_id, args.plan)):
            raise ValueError('RED run requires source-repo/workflow-id/run-id/plan')
        run_red(args.workspace, args.module, args.source_repo, args.workflow_id, args.run_id, args.plan)
    else:
        require_red(args.workspace, args.module, source_repo=args.source_repo,
                    workflow_id=args.workflow_id, run_id=args.run_id)
    print('RED gate satisfied' if requires_red(_profile(args.module, ROOT)) else 'RED not applicable: profile has no pre-dev obligation')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print('RED BLOCKED: ' + str(exc), file=sys.stderr)
        raise SystemExit(1)
