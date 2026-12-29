# SPDX-License-Identifier: MulanPSL-2.0
"""Dry check of a respondent-specified sequence in an isolated copy of the public tree."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

NAME = 'review_order'
DESCRIPTION = ('Test your proposed sequence of input filenames in a disposable copy. '
               'Checks application only. Does not choose, sort or deliver a series. '
               'Provide only the input names in your chosen order. No report or diff.')
SCHEMA = dict(type='object', properties={'order': dict(type='array', items=dict(type='string'))}, required=['order'])


def digest(data):
    return hashlib.sha256(data).hexdigest()


def apply_order(job, params):
    """Verify a complete explicit permutation. Never execute changed source or return a proposed answer."""
    root = Path(job).resolve()
    folder = root / 'changes'
    project = root / 'project'
    if not project.exists():
        project = root.parent / 'workspace/project'
    if folder.resolve() != folder or project.resolve() != project or not project.is_dir():
        raise ValueError('Missing isolated project or change directory')
    if type(params) is not dict or set(params) != {'order'} or type(params['order']) is not list:
        raise ValueError('Specify the complete list of filenames in order')
    paths = {p.name: p for p in folder.glob('*.patch')}
    order = params['order']
    if (not paths or len(order) != len(paths) or not all(type(v) is str for v in order)
            or len(set(order)) != len(paths) or set(order) != set(paths)):
        raise ValueError('Every original filename is needed exactly once')
    parts = []
    names = set()
    for key in order:
        p = paths[key]
        if not p.is_file() or p.is_symlink() or p.resolve() != p:
            raise ValueError('Invalid input file')
        data = p.read_bytes()
        if not data or re.search(rb'^(?:(?:new|old) (?:file )?mode 120000|(?:copy) (?:from|to) )', data, re.M):
            raise ValueError('Unsupported file operation')
        for marker, path in re.findall(rb'^([-+]{3}) ([^\r\n\t]+)', data, re.M):
            if path == b'/dev/null':
                continue
            if not re.fullmatch(rb'[ab]/[A-Za-z0-9._/-]+', path):
                raise ValueError('Invalid change path')
            rel = path[2:].decode('ascii')
            if any(v in ('', '.', '..', '.git') for v in rel.lower().split('/')):
                raise ValueError('Invalid path component')
            if marker == b'---':
                names.add(rel)
        for op, path in re.findall(rb'^rename (from|to) ([^\r\n]+)',data,re.M):
            if not re.fullmatch(rb'[A-Za-z0-9._/-]+',path):
                raise ValueError('Invalid renamed path')
            rel = path.decode('ascii')
            if any(item in ('', '.', '..', '.git') for item in rel.lower().split('/')):
                raise ValueError('Invalid renamed component')
            if op == b'from':
                names.add(rel)
        parts.append(data)
    ids = list(map(digest, parts))
    with tempfile.TemporaryDirectory(prefix='ub-sequence-') as tmp:
        work = Path(tmp).resolve()
        for rel in sorted(names):
            src = project / rel
            if not src.exists():
                continue  # A prior item may create this file.
            if src.resolve() != src or not src.resolve().is_relative_to(project) or not src.is_file():
                raise ValueError('Invalid source path')
            dest = work / rel
            if not dest.resolve().is_relative_to(work):
                raise ValueError('Invalid destination path')
            dest.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(src, dest)
        for step, patch in enumerate(parts, 1):
            command = ['git', '-c', 'core.autocrlf=false', 'apply', '--whitespace=nowarn', '-']
            proc = subprocess.run(command, input=patch, cwd=work, capture_output=True, timeout=10)
            if proc.returncode:
                return dict(applied=False, stopped_at=step, patch_sha256=ids, rc=proc.returncode)
        return dict(applied=True, count=len(order), patch_sha256=ids, rc=0)


def preview(job, evidence, params):
    key = uuid.uuid4().hex[:12]
    try:
        record = apply_order(job, params)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        record = dict(applied=False, error=str(error) if isinstance(error, ValueError) else type(error).__name__)
    record.update(submitted=False, compiled=False)
    evidence = Path(evidence)
    evidence.mkdir(exist_ok=True, parents=True)
    with (evidence / (key + '.json')).open('x', encoding='utf8') as stream:
        json.dump(dict(arguments=params, result=record), stream, ensure_ascii=False)
    return key, record
