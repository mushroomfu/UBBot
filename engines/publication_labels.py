# SPDX-License-Identifier: MulanPSL-2.0
"""Match legacy project labels without including their private names in public files."""
from __future__ import annotations

import hashlib

# A prefix limits the candidates. Check a fixed-width slice so labels are
# recognized even when a patch appends a component or a revision to the tag.
_LABELS = {
    "[": (10, "9b1cd8a981885b65e0d741c205735069e5570fbd9005823863f9d9abbc91e279"),
    "Team:": (12, "7437c31caf391821868635782bee421e831169797049d6264e002c193abec387"),
}


def has_internal_label(text: str) -> bool:
    for prefix, (width, digest) in _LABELS.items():
        offset = text.find(prefix)
        while offset >= 0:
            candidate = text[offset:offset + width]
            if len(candidate) == width and hashlib.sha256(candidate.encode()).hexdigest() == digest:
                return True
            offset = text.find(prefix, offset + 1)
    return False
