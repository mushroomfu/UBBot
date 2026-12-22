"""Versioned execution receipts and catalog paths shared by producers/closeout.

`init` establishes an explicit workflow context. `run` captures inputs BEFORE
execution and seals command output afterwards only if those inputs stayed equal.
Standalone legacy reports remain readable but are not closeout evidence.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import errno
import uuid
from contextlib import contextmanager
import yaml
from patch_series import ordered_patches

ROOT = Path(__file__).resolve().parents[3]
VERSION = 1
RECEIPT_VERSION = 3
CONTEXT = '.verification/context.json'
REPORTS = {'patch_report', 'pre_review_report', 'compile_report', 'test_report', 'module_review_report', 'deploy_report', 'stc_exec_report'}
STATUSES = {'PASS', 'FAIL', 'BLOCKED', 'ABORTED', 'DEFERRED'}

def sha(data):
    return hashlib.sha256(data).hexdigest()

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()

def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate JSON key: ' + key)
            result[key] = value
        return result
    return json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=unique)

def catalog(root=ROOT):
    return yaml.safe_load((root / 'references/_shared/catalog.yaml').read_text(encoding='utf-8'))

def artifact_path(workspace, aid, root=ROOT):
    value = catalog(root)['artifact_files'][aid]
    path = Path(value)
    if path.is_absolute() or '..' in path.parts or ':' in value or '\\' in value:
        raise ValueError('unsafe artifact mapping')
    result = Path(workspace) / path
    if not result.resolve().is_relative_to(Path(workspace).resolve()):
        raise ValueError('artifact escapes workspace')
    return result

def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name+'.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(value, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)

def binding(workspace, module, root=ROOT):
    workspace = Path(workspace)
    context = read_json(workspace / CONTEXT)
    keys = {'workflow_id', 'run_id', 'attempt', 'source_repo', 'source_base', 'module', 'version'}
    if set(context) != keys or type(context['version']) is not int or context['version'] != VERSION or type(context['attempt']) is not int or context['attempt'] < 1:
        raise ValueError('invalid workflow context schema')
    if context['module'] != module or any(not isinstance(context[k], str) or not context[k] for k in keys - {'version', 'attempt'}):
        raise ValueError('invalid workflow identity')
    actual_base = subprocess.check_output(['git', '-C', context['source_repo'], 'rev-parse', 'HEAD'], text=True).strip()
    if context['source_base'] != actual_base:
        raise ValueError('source baseline changed; initialize new attempt')
    patches = workspace / 'patch'
    names = [path.name for path in ordered_patches(patches)]
    result = dict(context)
    result.update(patch_series=[{'path': name, 'sha256': sha((patches / name).read_bytes())} for name in names],
                  profile_sha256=sha((root / 'references' / module / '_manifest.yaml').read_bytes()),
                  contract_sha256=sha((root / 'references/_shared/catalog.yaml').read_bytes()), receipt_version=RECEIPT_VERSION)
    return result

def markdown_status(path, aid):
    text = path.read_text(encoding='utf-8')
    values = {}
    for key in ('Status', 'exit_code', 'artifact_id'):
        matches = re.findall(r'^[ ]{0,3}(?:[-*][ ]+)?' + key + r':[ \t]*([^\r\n]*)$', text, re.M | re.I)
        if len(matches) != 1:
            raise ValueError('result schema invalid: expected exactly one ' + key)
        values[key] = matches[0].strip()
    if values['Status'] not in STATUSES or values['artifact_id'] != aid or not re.fullmatch(r'0|[1-9][0-9]*', values['exit_code']):
        raise ValueError('result schema invalid: status/identity/exit_code')
    code = int(values['exit_code'])
    if (values['Status'] == 'PASS') != (code == 0):
        raise ValueError('result schema invalid: status contradicts exit_code')
    return values['Status'], code

def receipt_path(workspace, aid, entry):
    if aid not in REPORTS or not re.fullmatch(r'[A-Za-z0-9_.-]+', entry) or entry in ('.', '..'):
        raise ValueError('invalid artifact/verification id')
    return Path(workspace) / '.verification/results' / aid / (entry + '.json')


@contextmanager
def artifact_lock(workspace, aid, entry):
    """OS lock is released on process exit; never a stale lock-file sentinel."""
    path = receipt_path(workspace, aid, entry).parent / '.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        handle.seek(0, os.SEEK_END)
        if not handle.tell():
            handle.write(b'0'); handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            deadline = time.monotonic() + 300
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    if time.monotonic() >= deadline:
                        raise ValueError('verification lock busy for 300 seconds') from exc
                    time.sleep(0.1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def atomic_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name+'.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data); handle.flush(); os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def history_dir(workspace, aid, entry, generation):
    if not isinstance(generation, str) or not re.fullmatch(r'[0-9a-f]{32}', generation):
        raise ValueError('invalid generation token')
    return receipt_path(workspace, aid, entry).with_suffix('.history') / generation


def execution_state(workspace, aid, entry, *, accept_legacy=False):
    state = read_json(receipt_path(workspace, aid, entry).with_suffix('.state'))
    keys = {'version', 'artifact_id', 'verification_id', 'generation', 'attempt', 'phase', 'binding', 'detail'}
    if (not isinstance(state, dict) or set(state) != keys or type(state['version']) is not int
            or state['version'] not in ({2, RECEIPT_VERSION} if accept_legacy else {RECEIPT_VERSION}) or state['artifact_id'] != aid
            or state['verification_id'] != entry or type(state['attempt']) is not int
            or state['attempt'] < 1 or state['phase'] not in {'pending', 'running', 'terminal', 'failed'}
            or not isinstance(state['binding'], dict) or not isinstance(state['detail'], str)):
        raise ValueError('invalid current execution state')
    history_dir(workspace, aid, entry, state['generation'])
    return state


def _save_state(workspace, aid, entry, state):
    # The current pointer is authoritative. A crash before terminal publication
    # leaves pending/running/failed, so it can never fall back to an older PASS.
    current = receipt_path(workspace, aid, entry).with_suffix('.state')
    history = history_dir(workspace, aid, entry, state['generation']) / 'state.json'
    if state['phase'] == 'terminal':
        atomic_json(history, state)
        atomic_json(current, state)
    else:
        atomic_json(current, state)
        atomic_json(history, state)


def begin_execution(workspace, module, aid, entry, root=ROOT, *, phase='pending'):
    if phase not in {'pending', 'running'}:
        raise ValueError('invalid initial execution phase')
    initial = binding(workspace, module, root)
    with artifact_lock(workspace, aid, entry):
        path = receipt_path(workspace, aid, entry)
        old = execution_state(workspace, aid, entry, accept_legacy=True) if path.with_suffix('.state').exists() else None
        state = dict(version=RECEIPT_VERSION, artifact_id=aid, verification_id=entry,
                     generation=uuid.uuid4().hex, attempt=old['attempt']+1 if old else 1,
                     phase=phase, binding=initial, detail='')
        # Persist invalidation BEFORE invoking a command or returning dispatch.
        _save_state(workspace, aid, entry, state)
        atomic_json(path.with_suffix('.pending'), state)
        return state


def fail_execution(workspace, aid, entry, generation, detail):
    with artifact_lock(workspace, aid, entry):
        state = execution_state(workspace, aid, entry)
        if state['generation'] != generation or state['phase'] == 'terminal':
            return  # a late old process cannot invalidate a newer generation
        state.update(phase='failed', detail=str(detail))
        _save_state(workspace, aid, entry, state)
        receipt_path(workspace, aid, entry).with_suffix('.pending').unlink(missing_ok=True)


def seal(workspace, module, aid, entry, initial, status, code, evidence, root=ROOT,
         *, generation, report_bytes=None, native_inputs=None):
    """Publish only the CURRENT pending/running generation, preserving history."""
    with artifact_lock(workspace, aid, entry):
        state = execution_state(workspace, aid, entry)
        if state['generation'] != generation or state['phase'] not in {'pending', 'running'}:
            raise ValueError('stale generation or execution already finished')
        pending = read_json(receipt_path(workspace, aid, entry).with_suffix('.pending'))
        if canonical(pending) != canonical(state):
            raise ValueError('pending execution identity mismatch')
        if canonical(state['binding']) != canonical(initial) or canonical(binding(workspace, module, root)) != canonical(initial):
            raise ValueError('inputs changed during execution; result discarded')
        path = artifact_path(workspace, aid, root)
        data = path.read_bytes() if report_bytes is None else report_bytes
        if (type(code) is not int or code < 0 or status not in STATUSES
                or (status == 'PASS') != (code == 0) or not isinstance(evidence, list)
                or not evidence or any(not isinstance(x, str) or not x for x in evidence)):
            raise ValueError('invalid execution result/evidence')
        archive = history_dir(workspace, aid, entry, generation)
        staged = archive / 'candidate.md'
        atomic_bytes(staged, data)
        if markdown_status(staged, aid) != (status, code):
            raise ValueError('report status/exit contradicts execution')
        receipt = dict(version=RECEIPT_VERSION, artifact_id=aid, verification_id=entry,
                       generation=generation, attempt=state['attempt'], status=status, exit_code=code,
                       binding=initial, report_sha256=sha(data), evidence=evidence)
        if native_inputs is not None:
            from runner_inputs import validate_inputs
            receipt['native_inputs'] = validate_inputs(native_inputs)
        atomic_bytes(archive / 'report.md', data)
        atomic_json(archive / 'result.json', receipt)
        rp = receipt_path(workspace, aid, entry)
        atomic_bytes(rp.with_suffix('.md'), data)
        atomic_json(rp, receipt)
        atomic_bytes(path, data)
        # Terminal is last: interrupted publication cannot certify completion.
        receipt_path(workspace, aid, entry).with_suffix('.pending').unlink()
        state.update(phase='terminal', detail='')
        staged.unlink(missing_ok=True)
        _save_state(workspace, aid, entry, state)
        return receipt


RECEIPT_KEYS = {'version', 'artifact_id', 'verification_id', 'generation', 'attempt',
                'status', 'exit_code', 'binding', 'report_sha256', 'evidence'}


def _current_receipt(workspace, module, aid, entry, current):
    state = execution_state(workspace, aid, entry)
    if state['phase'] != 'terminal' or receipt_path(workspace, aid, entry).with_suffix('.pending').exists():
        raise ValueError('latest execution is not complete: ' + state['phase'])
    receipt = read_json(receipt_path(workspace, aid, entry))
    if (not isinstance(receipt, dict) or set(receipt) not in (RECEIPT_KEYS, RECEIPT_KEYS | {'native_inputs'})
            or type(receipt['version']) is not int or receipt['version'] != RECEIPT_VERSION
            or receipt['artifact_id'] != aid or receipt['verification_id'] != entry
            or receipt['generation'] != state['generation'] or type(receipt['attempt']) is not int
            or receipt['attempt'] != state['attempt']):
        raise ValueError('invalid result receipt schema/version/identity/generation')
    if type(receipt['exit_code']) is not int or receipt['status'] not in STATUSES or receipt['exit_code'] < 0 or ((receipt['status'] == 'PASS') != (receipt['exit_code'] == 0)):
        raise ValueError('invalid result status/exit code')
    if not isinstance(receipt['evidence'], list) or not receipt['evidence'] or any(not isinstance(x, str) or not x for x in receipt['evidence']):
        raise ValueError('missing execution evidence')
    if canonical(receipt['binding']) != canonical(current) or canonical(state['binding']) != canonical(current):
        raise ValueError('STALE: receipt input/version binding mismatch')
    if 'native_inputs' in receipt:
        from runner_inputs import validate_inputs
        validate_inputs(receipt['native_inputs'])
    archive = history_dir(workspace, aid, entry, receipt['generation'])
    if canonical(read_json(archive / 'result.json')) != canonical(receipt):
        raise ValueError('current receipt differs from generation history')
    saved = archive / 'report.md'
    if markdown_status(saved, aid) != (receipt['status'], receipt['exit_code']) or receipt['report_sha256'] != sha(saved.read_bytes()):
        raise ValueError('entry report content/status mismatch')
    if sha(receipt_path(workspace, aid, entry).with_suffix('.md').read_bytes()) != receipt['report_sha256']:
        raise ValueError('current report projection mismatch')
    return receipt


def validate(workspace, module, aid, entry, root=ROOT):
    with artifact_lock(workspace, aid, entry):
        current = binding(workspace, module, root)
        receipt = _current_receipt(workspace, module, aid, entry, current)
        path = artifact_path(workspace, aid, root)
        markdown_status(path, aid)
        display_digest = sha(path.read_bytes())
        known = []
        # Shared display may reflect another independently completed entry.
        for p in receipt_path(workspace, aid, entry).parent.glob('*.json'):
            try:
                candidate = _current_receipt(workspace, module, aid, p.stem, current)
            except (OSError, ValueError, KeyError):
                continue
            known.append(candidate['report_sha256'])
        if display_digest not in known:
            raise ValueError('report content changed since execution')
        return receipt


def _run_command(args, ws):
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command:
        raise ValueError('run requires a command')
    state = begin_execution(ws, args.module, args.artifact_id, args.verification_id, phase='running')
    generation = state['generation']
    try:
        directory = history_dir(ws, args.artifact_id, args.verification_id, generation)
        output_dir = directory / 'output'
        output_dir.mkdir()  # unique, initially EMPTY; never reuse old output
        report_path = artifact_path(output_dir, args.artifact_id)
        command = [arg.replace('{report_dir}', str(output_dir)).replace('{report_path}', str(report_path)) for arg in command]
        inputs_path = directory / 'inputs.json'
        atomic_json(inputs_path, state['binding'])
        env = os.environ.copy()
        env.update(UB_VERIFICATION_REPORT_DIR=str(output_dir), UB_COMPILE_REPORT_DIR=str(output_dir),
                   UB_VERIFICATION_INPUTS=str(inputs_path), UB_VERIFICATION_ENTRY=args.verification_id,
                   UB_VERIFICATION_WORKSPACE=str(ws))
        from runner_report import prepare_command
        from runner_inputs import MANIFEST
        command, env, native_inputs = prepare_command(command, state['binding'], output_dir, env)
        native_manifest = output_dir / MANIFEST
        native_identity = native_manifest.stat() if native_inputs is not None else None
        proc = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        atomic_bytes(directory / 'execution.log', proc.stdout)
        code = proc.returncode if proc.returncode >= 0 else 128-proc.returncode
        if env.get('UB_NATIVE_PREPARATION_ERROR') and code == 0:
            raise ValueError('native input preparation failed; successful result discarded')
        evidence = ['command: '+repr(command), 'output-sha256: '+sha(proc.stdout)]
        if args.report_mode == 'structured':
            if not report_path.is_file() or report_path.is_symlink():
                raise ValueError('structured runner did not create a new report in its generation output directory')
            status, report_code = markdown_status(report_path, args.artifact_id)
            if report_code != code:
                raise ValueError('runner report exit_code contradicts process exit')
            data = report_path.read_bytes()
            evidence.append('runner-report-sha256: '+sha(data))
        else:
            status = 'PASS' if code == 0 else 'FAIL'
            body = '\n'.join('    '+line for line in proc.stdout.decode('utf-8', 'replace').splitlines())
            data = f'# Execution report\nStatus: {status}\nexit_code: {code}\nartifact_id: {args.artifact_id}\n\n{body}'.encode()
        if native_inputs is not None:
            if (native_manifest.is_symlink() or not native_manifest.is_file()
                    or (native_manifest.stat().st_dev, native_manifest.stat().st_ino)
                       != (native_identity.st_dev, native_identity.st_ino)
                    or canonical(read_json(native_manifest)) != canonical(native_inputs)):
                raise ValueError('runner changed the prepared input manifest')
        elif native_manifest.exists() or native_manifest.is_symlink():
            raise ValueError('native input manifest was not prepared before execution')
        seal(ws, args.module, args.artifact_id, args.verification_id, state['binding'], status, code,
             evidence, generation=generation, report_bytes=data, native_inputs=native_inputs)
        return code
    except BaseException as exc:
        fail_execution(ws, args.artifact_id, args.verification_id, generation, type(exc).__name__ + ': ' + str(exc))
        raise


def check_timing(module, timing, root=ROOT):
    manifest = yaml.safe_load((root / 'references' / module / '_manifest.yaml').read_text(encoding='utf-8'))
    if timing not in manifest.get('execution_policy', {}).get('test_timing', []):
        raise ValueError('test timing is not enabled by the current profile: ' + timing)
    if timing == 'pre-dev':
        entries = [e for e in manifest.get('verification', [])
                   if e.get('required') and 'test_report' in e.get('expected_artifacts', [])]
        if not entries or any(e.get('verification_level') == 'deferred'
                              or e.get('runner', {}).get('supports_baseline') is not True for e in entries):
            raise ValueError('BLOCKED: pre-dev requires real baseline-capable test runners; deferred is not RED')
    return manifest


def main():
    p = argparse.ArgumentParser()
    p.add_argument('action', choices=['init', 'path', 'run', 'begin', 'complete', 'check-timing'])
    p.add_argument('--workspace', required=True)
    p.add_argument('--module')
    p.add_argument('--timing', choices=['pre-dev', 'post-dev', 'regression'])
    p.add_argument('--artifact-id')
    p.add_argument('--verification-id')
    p.add_argument('--generation')
    p.add_argument('--report-mode', choices=['command', 'structured'], default='command')
    p.add_argument('--body-file')
    p.add_argument('--status', choices=sorted(STATUSES))
    p.add_argument('--exit-code', type=int)
    p.add_argument('--evidence', action='append')
    p.add_argument('--source-repo')
    p.add_argument('--workflow-id')
    p.add_argument('--run-id')
    p.add_argument('--attempt', type=int, default=1)
    argv = sys.argv[1:]
    if '--' in argv:
        boundary = argv.index('--')
        args = p.parse_args(argv[:boundary])
        args.command = argv[boundary + 1:]
    else:
        args = p.parse_args(argv)
        args.command = []
    if args.action == 'run' and not args.command:
        raise ValueError('run requires -- followed by the command')
    ws = Path(args.workspace).resolve()
    if args.action == 'check-timing':
        if not args.module or not args.timing:
            raise ValueError('check-timing requires module/timing')
        check_timing(args.module, args.timing)
        print('Timing capability available; actual execution evidence still required')
        return 0
    if args.action == 'path':
        print(artifact_path(ws, args.artifact_id)); return 0
    if args.action == 'init':
        if not all((args.module, args.source_repo, args.workflow_id, args.run_id)):
            raise ValueError('init requires module/source-repo/workflow-id/run-id')
        base = subprocess.check_output(['git', '-C', args.source_repo, 'rev-parse', 'HEAD'], text=True).strip()
        if args.attempt < 1:
            raise ValueError('attempt must be positive')
        context = dict(version=VERSION, module=args.module, source_repo=str(Path(args.source_repo).resolve()), source_base=base,
                       workflow_id=args.workflow_id, run_id=args.run_id, attempt=args.attempt)
        from red_gate import require_red
        require_red(ws, args.module, ROOT, source_repo=args.source_repo,
                    workflow_id=args.workflow_id, run_id=args.run_id)
        # source_base is the reviewed source HEAD, never the change's patch origin.
        with artifact_lock(ws, 'patch_report', 'context'):
            if (ws / CONTEXT).exists():
                old = read_json(ws / CONTEXT)
                if any(old.get(k) != context[k] for k in ('workflow_id', 'module', 'source_repo')):
                    raise ValueError('workspace identity cannot change; use a new workspace')
                if context == old:
                    return 0
                if args.attempt <= old['attempt']:
                    raise ValueError('changed context requires a strictly increasing attempt')
            atomic_json(ws / CONTEXT, context)
        return 0
    if not args.verification_id or args.artifact_id not in REPORTS:
        raise ValueError('execution requires artifact/verification id')
    if args.action == 'begin':
        state = begin_execution(ws, args.module, args.artifact_id, args.verification_id)
        print(state['generation'])
        return 0
    if args.action == 'complete':
        if not args.generation:
            raise ValueError('complete requires the --generation returned by begin')
        state = execution_state(ws, args.artifact_id, args.verification_id)
        if state['generation'] != args.generation or state['phase'] != 'pending':
            raise ValueError('stale generation or execution is not pending')
        try:
            if not args.body_file or not args.status or args.exit_code is None or not args.evidence:
                raise ValueError('complete requires body-file/status/exit-code/evidence from executed verification')
            body = Path(args.body_file).read_text(encoding='utf-8')
            data = f'# Execution report\nStatus: {args.status}\nexit_code: {args.exit_code}\nartifact_id: {args.artifact_id}\n\n{body}'.encode()
            seal(ws, args.module, args.artifact_id, args.verification_id, state['binding'], args.status,
                 args.exit_code, args.evidence, generation=args.generation, report_bytes=data)
            return args.exit_code
        except BaseException as exc:
            fail_execution(ws, args.artifact_id, args.verification_id, args.generation, str(exc))
            raise
    return _run_command(args, ws)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        print('RECEIPT FAIL: ' + str(exc), file=sys.stderr)
        raise SystemExit(1)
