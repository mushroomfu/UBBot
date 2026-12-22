"""Freeze the bytes a native runner executes and bind them to its receipt.

The generic receipt binding identifies the reviewed commit and patch series.
Native adapters additionally consume LLT projects, plans and upload trees; these
inputs must be checked before execution and again when a receipt is consumed.
"""
from __future__ import annotations

import hashlib
import json
import fnmatch
import os
from pathlib import Path
import re
import shutil
import subprocess

import yaml

from patch_series import ordered_patches

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = 'execution_inputs.json'
EXCLUDED = {'.git', '__pycache__', 'ut_state', 'ut_logs'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.PIPE).strip().decode()


def source_exclusions(repo, workspace, root=ROOT):
    """Exact workflow artifacts only; these exclusions never apply to tracked files."""
    if not workspace:
        return []
    repo, workspace = Path(repo).resolve(), Path(workspace).resolve()
    if not workspace.is_relative_to(repo):
        return []
    contract = yaml.safe_load((root / 'references/_shared/catalog.yaml').read_text(encoding='utf-8'))
    prefix = workspace.relative_to(repo).as_posix()
    prefix = '' if prefix == '.' else prefix + '/'
    paths = list(contract['artifact_files'].values())
    paths += ['.verification/', '.integrity/']
    if 'patch' in contract['artifacts']:
        paths += ['patch/*.patch', 'patch/series']
    if 'delta_spec' in contract['artifacts']:
        paths.append('delta/**/spec.md')
    paths += contract.get('workspace_artifact_globs', [])
    for path in paths:
        if not isinstance(path, str) or not path or Path(path).is_absolute() or '..' in Path(path).parts or '\\' in path or ':' in path:
            raise ValueError('unsafe workflow artifact exclusion')
    return sorted(set(prefix + path for path in paths))


def _excluded_untracked(path, exclusions):
    def matches(parts, patterns):
        if not patterns:
            return not parts
        if patterns[0] == '**':
            return any(matches(parts[index:], patterns[1:]) for index in range(len(parts) + 1))
        return bool(parts) and fnmatch.fnmatchcase(parts[0], patterns[0]) and matches(parts[1:], patterns[1:])

    for value in exclusions:
        if value.endswith('/'):
            if path.startswith(value):
                return True
        elif matches(path.split('/'), value.split('/')):
            return True
    return False


def git_identity(repo, exclude=()):
    repo = Path(repo)
    # Preserve canonical Git cleanliness while binding the raw checkout bytes:
    # core.autocrlf may legitimately differ from object bytes at the first run,
    # but a later LF/CRLF rewrite must still invalidate the receipt.
    if git(repo, 'diff', '--cached', '--name-only', '--no-renames') or git(repo, 'diff', '--name-only', '--no-renames'):
        raise ValueError('source repository must match the reviewed clean HEAD: ' + str(repo))
    untracked = subprocess.check_output(['git', '-C', str(repo), 'ls-files', '--others', '--exclude-standard', '-z'])
    for name in filter(None, untracked.split(b'\0')):
        if not _excluded_untracked(os.fsdecode(name), exclude):
            raise ValueError('untracked source outside controlled workflow artifacts: ' + os.fsdecode(name))
    raw = subprocess.check_output(['git', '-C', str(repo), 'ls-files', '-v', '-z'])
    tracked = []
    for record in filter(None, raw.split(b'\0')):
        flag, name = chr(record[0]), os.fsdecode(record[2:])
        # Skip-worktree / assume-unchanged can conceal tracked source edits.
        if flag != 'H':
            raise ValueError('source index hides or conflicts with tracked input: ' + name)
        path = repo / name
        if path.is_symlink():
            if not path.resolve().is_relative_to(repo.resolve()):
                raise ValueError('tracked source symlink escapes source repository: ' + name)
            tracked.append([name, 'symlink', os.readlink(path)])
        elif path.is_file():
            tracked.append([name, digest(path.read_bytes()), path.stat().st_mode & 0o111])
        else:
            raise ValueError('missing/non-file tracked source: ' + name)
    return digest(encoded({'head': git(repo, 'rev-parse', 'HEAD'), 'tracked': tracked}))


def series_identity(directory):
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir() or (directory / 'series').is_symlink():
        raise ValueError('patch series source must be a regular directory/file')
    patches = ordered_patches(directory)
    series = directory / 'series'
    return digest(encoded({'patches': [[path.name, digest(path.read_bytes())] for path in patches],
                           'series': digest(series.read_bytes()) if series.is_file() else None}))


def tree_entries(path, exclude=(), destination=None):
    """Read once, hash those bytes and optionally copy exactly those bytes."""
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        raise ValueError('input tree is not a regular directory: ' + str(path))
    excluded = set(exclude)
    entries = []
    for base, directories, files in os.walk(path, followlinks=False):
        base = Path(base)
        directories[:] = sorted(d for d in directories if d not in EXCLUDED
                                 and (base / d).relative_to(path).as_posix() not in excluded)
        for name in [*directories, *sorted(files)]:
            source = base / name
            relative = source.relative_to(path).as_posix()
            if name in EXCLUDED or relative in excluded:
                continue
            if source.is_symlink():
                raise ValueError('symlink inputs must be materialized before verification: ' + str(source))
            if source.is_dir():
                entries.append([relative, 'directory'])
                if destination:
                    (destination / relative).mkdir(parents=True, exist_ok=True)
            elif source.is_file():
                content = source.read_bytes()
                entries.append([relative, digest(content), source.stat().st_mode & 0o111])
                if destination:
                    target = destination / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
                    shutil.copymode(source, target)
            else:
                raise ValueError('input is not a regular file: ' + str(source))
    if destination:
        destination.mkdir(parents=True, exist_ok=True)
    return digest(encoded(sorted(entries)))


def fingerprint(record):
    path = Path(record['path'])
    if not path.is_absolute() or path.is_symlink():
        raise ValueError('native input path must be absolute and not a symlink')
    if record['kind'] == 'git':
        return git_identity(path, record['exclude'])
    if record['kind'] == 'series':
        return series_identity(path)
    if record['kind'] == 'tree':
        return tree_entries(path, record['exclude'])
    if record['kind'] == 'file' and path.is_file():
        return digest(path.read_bytes())
    raise ValueError('missing/invalid native input: ' + str(path))


def validate_inputs(manifest):
    if (not isinstance(manifest, dict) or set(manifest) != {'version', 'records'}
            or type(manifest['version']) is not int or manifest['version'] != 1
            or not isinstance(manifest['records'], list) or not manifest['records']):
        raise ValueError('invalid native input manifest')
    for record in manifest['records']:
        if (not isinstance(record, dict) or set(record) != {'kind', 'path', 'sha256', 'exclude'}
                or record['kind'] not in {'file', 'tree', 'git', 'series'}
                or not isinstance(record['path'], str)
                or not isinstance(record['sha256'], str) or not re.fullmatch(r'[0-9a-f]{64}', record['sha256'])
                or not isinstance(record['exclude'], list)
                or any(not isinstance(value, str) for value in record['exclude'])
                or (record['kind'] not in {'tree', 'git'} and record['exclude'])):
            raise ValueError('invalid native input record')
        if fingerprint(record) != record['sha256']:
            raise ValueError('STALE: native input changed: ' + record['path'])
    return manifest


def option(args, name, *, default=None):
    """Accept one spelling/value only, so the checked input is the executed one."""
    values, remaining = [], []
    cursor = 0
    while cursor < len(args):
        item = args[cursor]
        if item == name:
            cursor += 1
            if cursor == len(args) or args[cursor].startswith('--'):
                raise ValueError('missing value for ' + name)
            values.append(args[cursor])
        elif item.startswith(name + '='):
            values.append(item[len(name) + 1:])
        else:
            remaining.append(item)
        cursor += 1
    if len(values) > 1 or (values and not values[0]):
        raise ValueError('ambiguous/empty input option: ' + name)
    return (values[0] if values else default), remaining


class Inputs:
    def __init__(self, directory):
        self.directory = directory / 'inputs'
        self.directory.mkdir(parents=True)
        self.records = []

    def record(self, kind, path, value, exclude=()):
        self.records.append(dict(kind=kind, path=str(path.resolve()), sha256=value, exclude=list(exclude)))

    def file(self, source, destination, content=None):
        source = Path(source)
        if source.is_symlink() or not source.is_file():
            raise ValueError('input file not found or not regular: ' + str(source))
        content = source.read_bytes() if content is None else content
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        self.record('file', source, digest(content))
        self.record('file', destination, digest(content))
        return destination

    def tree(self, source, destination, exclude=()):
        value = tree_entries(source, exclude, destination)
        self.record('tree', source, value, exclude)
        self.record('tree', destination, value, exclude)
        return value

    def manifest(self):
        return validate_inputs({'version': 1, 'records': self.records})


def kernel_root(binding, exclude=()):
    source = Path(binding['source_repo']).resolve()
    if git(source, 'rev-parse', 'HEAD') != binding['source_base']:
        raise ValueError('source HEAD differs from receipt binding')
    git_identity(source, exclude)
    return source / 'kernel' if (source / 'kernel').is_dir() else source


def freeze_patches(inputs, args, binding, runner, env):
    directory, remaining = option(args, '--patch-dir', default=env.get('UB_PATCH_DIR') if runner == 'ut' else None)
    positional = [arg for arg in remaining if not arg.startswith('-')] if runner == 'kernel' else []
    if directory and positional:
        raise ValueError('use patch-file or --patch-dir, not both')
    if directory:
        patches = ordered_patches(Path(directory))
        inputs.record('series', Path(directory), series_identity(directory))
        series = Path(directory) / 'series'
        if series.exists():
            inputs.file(series, inputs.directory / 'original-series')
    elif len(positional) == 1:
        patch = Path(positional[0])
        if not patch.is_file():
            raise ValueError('Patch file not found: ' + str(patch))
        patches = [patch]
        remaining.remove(positional[0])
    else:
        raise ValueError('one patch file or an ordered --patch-dir is required')
    contents = [p.read_bytes() for p in patches]
    actual = [{'path': p.name, 'sha256': digest(data)} for p, data in zip(patches, contents)]
    if binding and actual != binding['patch_series']:
        raise ValueError('executed patch series differs from receipt input binding')
    destination = inputs.directory / 'patch'
    for patch, data in zip(patches, contents):
        inputs.file(patch, destination / patch.name, data)
    (destination / 'series').write_text(''.join(p.name + '\n' for p in patches), encoding='utf-8')
    inputs.record('tree', destination, tree_entries(destination))
    return [*remaining, '--patch-dir=' + destination.as_posix()]


def module_ut_entry(module, root=ROOT, *, artifact='test_report'):
    """Resolve a module's script runner manifest entry (path + interface).

    Per-module runners (references/<module>/scripts/ut_workflow.sh) replaced
    the single legacy skills/ub-UT runner; the manifest is the source of
    truth for which script produces a module's UT report and which input
    interface the unified adapter has to satisfy:
    ``remote-llt`` (default) speaks the legacy INI + UB_UT_* + patch-dir
    contract, ``local-env`` is driven entirely by <env_prefix>_* variables
    against the bound source repository (e.g. UMMU_*).
    """
    if not isinstance(module, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', module):
        raise ValueError('invalid UT module')
    manifest = yaml.safe_load((Path(root) / 'references' / module / '_manifest.yaml').read_text(encoding='utf-8'))
    runners = [entry.get('runner') for entry in (manifest or {}).get('verification', [])
               if isinstance(entry, dict) and isinstance(entry.get('runner'), dict)
               and entry['runner'].get('kind') == 'script'
               and artifact in entry.get('expected_artifacts', [])]
    if len(runners) != 1 or not isinstance(runners[0].get('path'), str) or not runners[0]['path']:
        raise ValueError('module must declare exactly one script runner for '
                         + artifact + ': ' + str(module))
    return runners[0]


def module_ut_runner(module, root=ROOT, *, artifact='test_report'):
    """Resolve a module's own script runner path from its manifest."""
    declared = module_ut_entry(module, root, artifact=artifact)['path']
    path = Path(declared)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('unsafe module runner path: ' + declared)
    return path.as_posix()


def module_code_roots(module, root=ROOT):
    """Resolve the manifest's declared code_roots (the module's tested roots)."""
    if not isinstance(module, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', module):
        raise ValueError('invalid UT module')
    manifest = yaml.safe_load((Path(root) / 'references' / module / '_manifest.yaml').read_text(encoding='utf-8'))
    roots = (manifest or {}).get('code_roots') or []
    if not isinstance(roots, list) or not roots or any(not isinstance(value, str) or not value for value in roots):
        raise ValueError('module must declare non-empty code_roots: ' + str(module))
    return roots


UT_INTERFACES = {'remote-llt', 'local-env'}


def _local_env_runner_inputs(entry, binding, report_dir, env, code_roots=None):
    """Freeze the inputs of an env-driven local runner (e.g. UMMU_*).

    The tested source is the bound repository itself (its git identity is
    already recorded); configuration passes through caller-set
    <prefix>_* variables untouched. Report and build directories default
    INTO the receipt generation: the runner's own default build location is
    inside its source directory, and building there would dirty the bound
    repository and invalidate the receipt at consumption time.

    The actually tested directory must be one of the module's declared
    source roots (the runner's own source_root or a manifest code_root).
    Being merely inside the bound repository is not an identity: building
    an unrelated same-repo project must never satisfy this module's check.
    Returns (env, actual) so the caller can freeze the tested directory in
    the receipt input binding.
    """
    prefix = entry.get('env_prefix')
    source_root = entry.get('source_root')
    if not isinstance(prefix, str) or not re.fullmatch(r'[A-Z][A-Z0-9_]*', prefix):
        raise ValueError('local-env runner must declare env_prefix ([A-Z][A-Z0-9_]*)')
    # code_roots style keeps a trailing slash; normalize before validating.
    if not isinstance(source_root, str):
        raise ValueError('local-env runner must declare a safe relative source_root')
    source_root = source_root.rstrip('/')
    if (not source_root or Path(source_root).is_absolute() or '..' in Path(source_root).parts
            or Path(source_root).as_posix() != source_root):
        raise ValueError('local-env runner must declare a safe relative source_root')
    allowed = [source_root]
    for candidate in (code_roots or []):
        candidate = candidate.rstrip('/')
        if (not candidate or Path(candidate).is_absolute() or '..' in Path(candidate).parts
                or Path(candidate).as_posix() != candidate):
            raise ValueError('local-env manifest declares an unsafe code_root: ' + candidate)
        # lint already requires source_root in code_roots; avoid duplicates in
        # the allowlist and in the rejection message.
        if candidate not in allowed:
            allowed.append(candidate)
    repository = Path(binding['source_repo']).resolve()
    allowed_dirs = [(repository / value).resolve() for value in allowed]
    requested = env.get(f'{prefix}_SOURCE_DIR')
    actual = Path(requested).resolve() if requested is not None else (repository / source_root).resolve()
    if not actual.is_relative_to(repository):
        raise ValueError(f'{prefix}_SOURCE_DIR must stay inside the bound source repository: ' + str(actual))
    if not any(actual == root_dir for root_dir in allowed_dirs):
        raise ValueError(f'{prefix}_SOURCE_DIR is not one of the module\'s declared '
                         'source roots (' + ', '.join(allowed) + '): ' + str(actual))
    if not actual.is_dir():
        if requested is not None:
            raise ValueError(f'{prefix}_SOURCE_DIR does not exist: ' + str(actual))
        raise ValueError('local-env source_root is not a directory in the bound '
                         'repository: ' + source_root)
    env[f'{prefix}_SOURCE_DIR'] = actual.as_posix()
    env.setdefault(f'{prefix}_REPORT_DIR', (report_dir / (prefix.lower() + '-native')).as_posix())
    env.setdefault(f'{prefix}_BUILD_DIR', (report_dir / (prefix.lower() + '-build')).as_posix())
    return env, actual


def prepare(runner, args, binding, report_dir, env, *, root=ROOT):
    """Return rewritten argv/env and a manifest; no remote work is done here."""
    # Compare the declared plan and bundle root in the same canonical namespace
    # (not a resolved long path against a Windows 8.3 or relative root).
    root = Path(root).resolve()
    inputs = Inputs(report_dir)
    env = dict(env)
    exclusions = source_exclusions(Path(binding['source_repo']), env.get('UB_VERIFICATION_WORKSPACE'), root) if binding else []
    source = kernel_root(binding, exclusions) if binding else None
    if binding:
        repository = Path(binding['source_repo']).resolve()
        inputs.record('git', repository, git_identity(repository, exclusions), exclusions)
        tree_ref = 'HEAD:kernel' if source != repository else 'HEAD^{tree}'
        env['UB_EXPECTED_KERNEL_TREE'] = git(repository, 'rev-parse', tree_ref)
    if runner in {'kernel', 'ut'}:
        args = freeze_patches(inputs, args, binding, runner, env)
    if runner == 'ut':
        desktop = Path(env.get('UB_DESKTOP', str(root))).resolve()
        module = binding.get('module') if binding else None
        entry = module_ut_entry(module, root) if module else None
        # Standalone runs (no module binding) fall back to the legacy central
        # runner, which speaks the remote-LLT contract.
        interface = (entry or {}).get('interface', 'remote-llt')
        if interface not in UT_INTERFACES:
            raise ValueError('unknown UT runner interface: ' + str(interface))
        if interface == 'local-env':
            code_roots = module_code_roots(module, root)
            env, local_source = _local_env_runner_inputs(entry, binding, report_dir, env, code_roots)
            # The actually tested directory joins the frozen inputs: the
            # receipt records which declared root was verified and its
            # content digest, so a changed or forged selection invalidates
            # the receipt at consumption time. The same controlled workflow
            # exclusions as the git identity keep a root-level code_root
            # from capturing the growing workspace artifacts.
            inputs.record('tree', local_source, tree_entries(local_source, exclusions), exclusions)
        else:
            # Config selection mirrors the runner's own resolution order
            # (UB_UT_CONFIG > ut_test_config.local.ini > ut_test_config.ini
            # template); hard-selecting the template here used to silently
            # bypass a runner-local configuration override.
            runner_dir = Path(module_ut_runner(module, root)).parent if module \
                else Path('references/ubase/scripts')
            local_config = root / runner_dir / 'ut_test_config.local.ini'
            template_config = root / runner_dir / 'ut_test_config.ini'
            config = Path(env.get('UB_UT_CONFIG')
                          or (str(local_config) if local_config.is_file() else str(template_config)))
            if not config.is_file():
                raise ValueError('missing config: ' + str(config))
            frozen_config = inputs.file(config, inputs.directory / 'ut_config.ini')
            values = dict(re.findall(r'^\s*([a-z_]+)\s*=\s*(.*?)\s*$', frozen_config.read_text(encoding='utf-8-sig'), re.M))
            remote = values.get('remote_ut_path', '').rstrip('/')
            if not re.fullmatch(r'/[A-Za-z0-9_./-]+', remote) or '..' in Path(remote).parts:
                raise ValueError('remote_ut_path must be a safe absolute path')
            actual_source = Path(env.get('UB_UT_KERNEL_LOCAL', str(desktop / 'kernel'))).resolve()
            if source and actual_source != source:
                raise ValueError('UT kernel source differs from receipt source_repo')
            llt = Path(env.get('UB_UT_LLT_LOCAL', str(desktop / 'llt'))).resolve()
            inputs.tree(llt, inputs.directory / 'llt')
            env.update(UB_UT_LLT_LOCAL=(inputs.directory / 'llt').as_posix(),
                       UB_UT_KERNEL_LOCAL=actual_source.as_posix(), UB_UT_CONFIG=frozen_config.as_posix(),
                       UB_UT_REMOTE_DIR=remote + '.runs/' + report_dir.parent.name + '/llt')
    if runner == 'remote':
        plan_name, args = option(args, '--plan')
        if not plan_name:
            raise ValueError('--plan is required')
        plan_path = Path(plan_name).resolve()
        plan_content = plan_path.read_bytes()
        plan = yaml.safe_load(plan_content)
        # Use the same structural contract as the native adapter before freezing.
        import sys
        sys.path.insert(0, str(root / 'skills/ub-compile/scripts'))
        from remote_verify import validate_plan
        validate_plan(plan)
        manifest = yaml.safe_load((root / 'references' / binding['module'] / '_manifest.yaml').read_text(encoding='utf-8')) if binding else {}
        if binding:
            entry_id = env.get('UB_VERIFICATION_ENTRY')
            declared = [e['runner'].get('plan') for e in manifest.get('verification', [])
                        if e.get('id') == entry_id and isinstance(e.get('runner'), dict)]
            if not declared or declared != [plan_path.relative_to(root).as_posix()]:
                raise ValueError('remote plan does not match the declared verification entry')
        frozen_plan = inputs.file(plan_path, inputs.directory / 'plan.yaml', plan_content)
        workspace_name, args = option(args, '--workspace', default=str(Path.cwd()))
        workspace = Path(workspace_name).resolve()
        frozen_workspace = inputs.directory / 'remote-workspace'
        for upload in plan['uploads']:
            relative = Path(upload['local'])
            local = workspace / relative
            if not local.resolve().is_relative_to(workspace):
                raise ValueError('upload escapes workspace')
            if not local.is_dir():
                raise ValueError('verification uploads must be directories: ' + str(local))
            exclude = [Path(a['local']).relative_to(relative).as_posix() for a in plan['artifacts']
                       if Path(a['local']).is_relative_to(relative)]
            value = inputs.tree(local, frozen_workspace / relative, exclude)
            if source and relative.parts[0] == 'kernel':
                expected = source.joinpath(*relative.parts[1:])
                if tree_entries(expected, exclude) != value:
                    raise ValueError('uploaded source differs from receipt source_repo: ' + str(relative))
                inputs.record('tree', expected, value, exclude)
        if binding and any(not any(Path(code).is_relative_to(Path(u['local'])) for u in plan['uploads'])
                           for code in manifest.get('code_roots', [])):
            raise ValueError('remote plan does not upload the bound module source')
        args = [*args, '--plan', str(frozen_plan), '--workspace', str(frozen_workspace)]
    return args, env, inputs.manifest()
