#!/usr/bin/env python3
"""One ordered patch manifest for receipt binding and real runners."""
from __future__ import annotations

import argparse
import re
from pathlib import Path
import sys


def ordered_patches(directory):
    directory = Path(directory)
    available = sorted(p.name for p in directory.glob('*.patch') if p.is_file() or p.is_symlink())
    series = directory / 'series'
    names = ([line.strip() for line in series.read_text(encoding='utf-8').splitlines()
              if line.strip() and not line.lstrip().startswith('#')]
             if series.exists() else sorted(available))
    if not series.exists():
        def numeric_key(name):
            return tuple((1, int(part)) if part.isdigit() else (0, part)
                         for part in re.split(r'(\d+)', name))
        natural = sorted(available, key=numeric_key)
        # Equal numeric keys with different spelling (p01/p1) are ambiguous
        # even when stable sorting happens to preserve lexicographic order.
        if names != natural or len({numeric_key(name) for name in available}) != len(available):
            raise ValueError('ambiguous numeric patch order; provide an explicit series file')
    if not names or len(names) != len(set(names)) or set(names) != set(available):
        raise ValueError('patch series must list every patch exactly once')
    result = []
    for name in names:
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError('patch must be a regular non-symlink file: ' + name)
        result.append(path)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', required=True, type=Path)
    parser.add_argument('--nul', action='store_true')
    args = parser.parse_args()
    try:
        paths = ordered_patches(args.directory.resolve())
    except (OSError, ValueError) as exc:
        print('PATCH SERIES FAIL: ' + str(exc), file=sys.stderr)
        return 1
    separator = '\0' if args.nul else '\n'
    # Git Bash consumes forward slashes and UTF-8 even on a Windows host.
    sys.stdout.buffer.write((separator.join(path.as_posix() for path in paths) + separator).encode('utf-8'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
