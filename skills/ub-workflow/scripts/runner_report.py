#!/usr/bin/env python3
"""Adapt the repository's real legacy runners to structured receipt reports.

This produces a report, not a receipt. verification_contract.run owns the
generation, input binding, history and final publication. Native stdout/stderr
is preserved without replacing a runner's other durable artifacts.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import yaml

from verification_contract import ROOT, artifact_path, atomic_bytes, atomic_json, canonical, markdown_status, read_json, sha
from runner_inputs import MANIFEST, module_ut_runner, prepare, validate_inputs

RUNNERS = {
    'kernel': ('bash', 'skills/ub-compile/scripts/verify_patch_optimized.sh'),
    # Fallback only: with a module binding, resolve_runner prefers the
    # module manifest's runner.path (per-module layout, e.g.
    # references/ubase/scripts/ut_workflow.sh).
    'ut': ('bash', 'references/ubase/scripts/ut_workflow.sh'),
    'remote': (sys.executable, 'skills/ub-compile/scripts/remote_verify.py'),
}


def resolve_runner(name, binding, root=ROOT):
    """The module manifest's runner.path outranks the static fallback table."""
    if name != 'ut' or not isinstance(binding, dict) or not binding.get('module'):
        return RUNNERS[name]
    return RUNNERS[name][0], module_ut_runner(binding['module'], root)


def shell_executable(env, platform=None):
    if (os.name if platform is None else platform) != 'nt':
        return 'bash'
    # Reuse the host check's Git Bash discovery, which excludes the WSL stub.
    discovery = dict(env, UB_BASH_DISCOVERY=str(ROOT / 'references/_shared/Find-GitBash.ps1'))
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
        '[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new(); '
        '. $env:UB_BASH_DISCOVERY; $bash = Find-GitBash; '
        'if (-not $bash) { exit 1 }; [Console]::Write($bash)'],
        env=discovery, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode or not result.stdout.strip():
        raise ValueError('Git Bash was not found by Find-GitBash.ps1')
    return result.stdout.decode('utf-8-sig').strip()


def validate_remote_result(output, artifact_id, process_code):
    result = json.loads(output)
    if type(result.get('exit_code')) is not int or result['exit_code'] != process_code:
        raise ValueError('native remote exit_code contradicts process exit')
    if process_code == 0 and (result.get('failed_stage') or result.get('errors')):
        raise ValueError('native remote result contains a failed stage or errors')
    reports = []
    # Native identity is independent of the catalog's display filename.
    for artifact in result['artifacts']:
        path = Path(artifact['local'])
        try:
            body = path.read_text(encoding='utf-8')
        except UnicodeError:
            continue
        identities = re.findall(r'^[ ]{0,3}(?:[-*][ ]+)?artifact_id:\s*([^\r\n]*)$', body, re.M | re.I)
        if artifact_id in [value.strip() for value in identities]:
            reports.append(path)
    if len(reports) != 1:
        raise ValueError('native remote result must contain exactly one report for ' + artifact_id)
    status, report_code = markdown_status(reports[0], artifact_id)
    if process_code == 0 and (status != 'PASS' or report_code != 0):
        raise ValueError('native report failure contradicts successful remote process')
    if process_code != 0 and status == 'PASS':
        raise ValueError('native report PASS contradicts failed remote process')


def archive_remote_outputs(output, report_dir):
    """Keep native downloads in this generation, even if the next run reuses paths."""
    result = json.loads(output)
    artifacts = result['artifacts']
    if not isinstance(artifacts, list) or (result['exit_code'] == 0 and not artifacts):
        raise ValueError('remote result has no durable artifacts')
    sections = []
    for index, artifact in enumerate(artifacts):
        original = Path(artifact['local'])
        if original.is_symlink() or not original.is_file():
            raise ValueError('remote artifact is not a regular file: ' + str(original))
        content = original.read_bytes()
        if not content or sha(content) != artifact['sha256']:
            raise ValueError('remote artifact digest changed: ' + str(original))
        saved = report_dir / 'native' / f'{index:03d}-{original.name}'
        atomic_bytes(saved, content)
        section = f'### {original.name}\n\nSource: {original}\n\nSaved: {saved}\n\nSHA256: {sha(content)}\n'
        if original.suffix.lower() in {'.md', '.txt', '.log', '.json', '.xml', '.yaml', '.yml'}:
            section += '\n' + '\n'.join('    ' + line for line in content.decode('utf-8', 'replace').splitlines()) + '\n'
        sections.append(section)
    return '\n'.join(sections)


def argument_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runner', choices=RUNNERS, required=True)
    parser.add_argument('--artifact-id', choices=['compile_report', 'test_report'], required=True)
    parser.add_argument('--report-dir', required=True, type=Path)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    return parser


def prepare_command(command, binding, report_dir, env):
    """Freeze native inputs in the receipt owner before launching the adapter.

    Generic commands still work, but cannot introduce a native manifest after
    execution and have it trusted as a pre-execution baseline.
    """
    env = dict(env)
    env.pop('UB_PREPARED_NATIVE_INPUTS_SHA256', None)
    env.pop('UB_NATIVE_PREPARATION_ERROR', None)
    if len(command) < 2 or Path(command[1]).resolve() != Path(__file__).resolve():
        return command, env, None
    args = argument_parser().parse_args(command[2:])
    if args.report_dir.resolve() != report_dir.resolve():
        raise ValueError('native report directory differs from generation output')
    native_args = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not native_args or any(arg in {'--help', '-h', '--dry-run', '--cleanup'} for arg in native_args):
        raise ValueError('a verification invocation is required')
    env['PYTHON'] = Path(sys.executable).as_posix()
    try:
        native_args, env, manifest = prepare(args.runner, native_args, binding, report_dir, env)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, yaml.YAMLError) as exc:
        # Keep the adapter's existing durable FAIL report for invalid inputs,
        # without retrying preparation or executing the native runner.
        env['UB_NATIVE_PREPARATION_ERROR'] = str(exc) or type(exc).__name__
        return command, env, None
    atomic_json(report_dir / MANIFEST, manifest)
    env['UB_PREPARED_NATIVE_INPUTS_SHA256'] = sha(canonical(manifest))
    prepared = [*command[:2], '--runner', args.runner, '--artifact-id', args.artifact_id,
                '--report-dir', str(report_dir), '--', *native_args]
    return prepared, env, manifest


def main(argv=None):
    parser = argument_parser()
    args = parser.parse_args(argv)
    command_args = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command_args or any(arg in {'--help', '-h', '--dry-run', '--cleanup'} for arg in command_args):
        parser.error('a verification invocation is required; help/dry-run/cleanup are not execution evidence')
    expected = {'kernel': 'compile_report', 'ut': 'test_report'}.get(args.runner)
    if expected and args.artifact_id != expected:
        parser.error('runner does not produce the requested artifact')
    report = artifact_path(args.report_dir.resolve(), args.artifact_id)
    if report.exists() or report.is_symlink():
        parser.error('report destination must be new; use a generation output directory')
    inputs_path = os.environ.get('UB_VERIFICATION_INPUTS')
    binding = read_json(inputs_path) if inputs_path else None
    executable, relative = resolve_runner(args.runner, binding)
    command = [executable, str(ROOT / relative), *command_args]
    env = dict(os.environ, PYTHON=Path(sys.executable).as_posix())
    native_inputs = None
    try:
        if env.get('UB_NATIVE_PREPARATION_ERROR'):
            raise ValueError(env['UB_NATIVE_PREPARATION_ERROR'])
        prepared_digest = env.get('UB_PREPARED_NATIVE_INPUTS_SHA256')
        if prepared_digest:
            native_inputs = read_json(args.report_dir.resolve() / MANIFEST)
            if sha(canonical(native_inputs)) != prepared_digest:
                raise ValueError('runner changed the prepared input manifest')
            validate_inputs(native_inputs)
        else:
            command_args, env, native_inputs = prepare(args.runner, command_args, binding, args.report_dir.resolve(), env)
            atomic_json(args.report_dir.resolve() / MANIFEST, native_inputs)
        if executable == 'bash':
            executable = shell_executable(env)
        command = [executable, (ROOT / relative).as_posix(), *command_args]
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
        code = result.returncode if result.returncode >= 0 else 128 - result.returncode
        output = result.stdout
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, yaml.YAMLError) as exc:
        code, output = 1, (str(exc) + '\n').encode()
    native_artifacts = ''
    if args.runner == 'remote':
        try:
            native_artifacts = archive_remote_outputs(output, report.parent)
            validate_remote_result(output, args.artifact_id, code)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # A native setup exception may emit a traceback rather than JSON.
            # It remains a failure; successful runs must archive all downloads.
            code = code or 1
            native_artifacts += '\nNative result rejected: ' + str(exc) + '\n'
    if native_inputs:
        try:
            if read_json(args.report_dir.resolve() / MANIFEST) != native_inputs:
                raise ValueError('runner changed the prepared input manifest')
            validate_inputs(native_inputs)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            code = code or 1
            output += ('\nInput validation failed: ' + str(exc) + '\n').encode()
    status = 'PASS' if code == 0 else 'FAIL'
    log_path = report.with_suffix('.log')
    atomic_bytes(log_path, output)
    # Indentation prevents tool output that resembles metadata from changing
    # the top-level status or being mistaken for the report's own contract.
    body = '\n'.join('    ' + line for line in output.decode('utf-8', 'replace').splitlines())
    inputs = {'binding': binding or 'standalone; no receipt', 'native_inputs': native_inputs}
    input_text = '\n'.join('    ' + line for line in json.dumps(inputs, ensure_ascii=False, indent=2).splitlines())
    data = (
        f'# {args.artifact_id}\nStatus: {status}\nexit_code: {code}\n'
        f'artifact_id: {args.artifact_id}\n\n'
        f'## Execution\n\nRunner: {relative}\n\n'
        f'Command: {command!r}\n\nWorking directory: {Path.cwd()}\n\n'
        f'## Input binding\n\n{input_text}\n\n'
        f'## Complete native output\n\n{body}\n'
        f'\n## Native artifacts\n\n{native_artifacts}'
    ).encode('utf-8')
    atomic_bytes(report, data)
    sys.stdout.buffer.write(output)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
