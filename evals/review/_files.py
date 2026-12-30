"""Read a stationary, local evidence tree without following links."""
import json
from pathlib import Path
import re
import stat


def relative(name, *, single=False):
    """Check raw components before pathlib can normalize any of them."""
    if not isinstance(name, str) or (single and "/" in name):
        raise ValueError("invalid relative name")
    for part in name.split("/"):
        device = part.partition(".")[0].rstrip().upper()
        if (not part or part.endswith((" ", "."))
                or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]", device)
                or any(c in '\\:<>|"?*' or ord(c) < 32 for c in part)):
            raise ValueError("unsafe path component")
    return name


def plain(path, *, directory=False):
    # lstat parents first. resolve() or glob() up front would follow links.
    path = Path(path)
    if ".." in path.parts or path.drive.startswith("\\\\") or (path.drive and not path.root):
        raise ValueError("expected a local path without parent references")
    path = path.absolute()
    for entry in (*reversed(path.parents), path):
        info = entry.lstat()
        kind = stat.S_ISREG if entry == path and not directory else stat.S_ISDIR
        if (not kind(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("expected a plain file or directory")
    return path


def records(folder):
    for entry in sorted(plain(folder, directory=True).iterdir()):
        if entry.suffix == ".json":
            relative(entry.name, single=True)
            yield plain(entry)


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate JSON key")
    return data


def doc(path):
    data = json.loads(plain(path).read_bytes(), object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data
