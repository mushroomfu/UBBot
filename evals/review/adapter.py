"""Resolve the original W03 adapter's workspace layout for a public checkout."""
import hashlib
import importlib.util
from pathlib import Path
import tempfile

if __package__:
    from ._files import plain
else:
    from _files import plain


HERE = Path(__file__).resolve().parent
WITNESS_SHA256 = "c32706be239a5e08704b83056d7f710641e052ffc44914e21bf92af576b1d93a"
_REFERENCE = ("package.json", "engines/recheck_component.py", "engines/recheck_sources.py",
              "evals/linkage_runner.py")


def issue(task_root, installed_payload, out_dir, recheck_session_id, reads, *,
          product_root=HERE.parents[1], scratch=None):
    """Run the byte-identical witness against a trusted install and product checkout."""
    original = plain(HERE / "witness.py").read_bytes()
    if hashlib.sha256(original).hexdigest() != WITNESS_SHA256:
        raise RuntimeError("witness source mismatch")
    # The isolated interpreter evaluates __file__ again. Recreate the original
    # relative layout in private scratch without changing the install or manifest.
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        root = Path(tmp)
        script = root / "adapter" / "src" / "witness.py"
        script.parent.mkdir(parents=True)
        script.write_bytes(original)
        for name in _REFERENCE:
            target = root / "UBBot-github" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(plain(Path(product_root) / name).read_bytes())
        spec = importlib.util.spec_from_file_location("review_witness", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.issue(task_root, installed_payload, out_dir, recheck_session_id, reads)
