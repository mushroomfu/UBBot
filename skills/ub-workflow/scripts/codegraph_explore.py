#!/usr/bin/env python3
"""CodeGraph 探索辅助脚本。
在 explore mode 中可选启用，对内核源码进行代码图谱分析，
输出结构化探索数据到 exploration_notes.md 的代码结构段。

依赖：@colbymchenry/codegraph >= 0.9.0（已全局安装）
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

import yaml


def run_codegraph(args: List[str], cwd: Optional[Path] = None) -> Optional[str]:
    """运行 codegraph CLI；失败返回 None，成功返回 stdout。"""
    executable = shutil.which("codegraph")
    if not executable:
        print("[codegraph] ERROR: codegraph not found. Install: npm i -g @colbymchenry/codegraph", file=sys.stderr)
        return None
    try:
        result = subprocess.run(
            [executable] + args,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0:
            print(f"[codegraph] ERROR: {result.stderr.strip()}", file=sys.stderr)
            return None
        return result.stdout
    except subprocess.TimeoutExpired:
        print("[codegraph] ERROR: codegraph timed out (120s)", file=sys.stderr)
        return None


def init_index(code_root: Path, force: bool = False) -> bool:
    """初始化或更新 codegraph 索引。"""
    if not code_root.exists():
        print(f"[codegraph] code root does not exist: {code_root}", file=sys.stderr)
        return False

    # 检查是否已有索引
    cg_dir = code_root / ".codegraph"
    if cg_dir.exists() and not force:
        # 增量同步
        print(f"[codegraph] Syncing existing index at {code_root}")
        return run_codegraph(["sync", "--path", str(code_root)]) is not None
    else:
        print(f"[codegraph] Building index for {code_root}")
        return run_codegraph(["index", "--force", "--path", str(code_root)]) is not None


def analyze_callers(code_root: Path, symbol: str) -> List[str]:
    """查找符号的调用者。"""
    output = run_codegraph(["callers", "--path", str(code_root), "--json", symbol])
    if not output:
        return []
    try:
        return json.loads(output)
    except json.JSONDecodeError:
        return [line.strip() for line in output.strip().split("\n") if line.strip()]


def analyze_callees(code_root: Path, symbol: str) -> List[str]:
    """查找符号调用了什么。"""
    output = run_codegraph(["callees", "--path", str(code_root), "--json", symbol])
    if not output:
        return []
    try:
        return json.loads(output)
    except json.JSONDecodeError:
        return [line.strip() for line in output.strip().split("\n") if line.strip()]


def analyze_impact(code_root: Path, symbol: str) -> List[str]:
    """分析改变某个符号的影响面。"""
    output = run_codegraph(["impact", "--path", str(code_root), "--json", symbol])
    if not output:
        return []
    try:
        return json.loads(output)
    except json.JSONDecodeError:
        return [line.strip() for line in output.strip().split("\n") if line.strip()]


def get_file_structure(code_root: Path) -> str:
    """获取项目文件结构。"""
    return run_codegraph(["files", "--path", str(code_root)])


def _resolve_code_root(code_root: str, kernel_root: Optional[Path]) -> Path:
    """解析 code_root 为实际目录。

    manifest 的 code_roots 可能是相对当前目录（含 "kernel/" 前缀）或相对
    kernel_root 的路径；按存在性依次尝试，避免 kernel/kernel/... 重复拼接。
    """
    candidate = Path(code_root)
    if candidate.exists():
        return candidate
    if kernel_root:
        joined = kernel_root / code_root
        if joined.exists():
            return joined
        # code_root 自带 "kernel/" 前缀而 kernel_root 也以 kernel 结尾时去重
        parts = candidate.parts
        if parts and parts[0] == kernel_root.name:
            stripped = kernel_root.joinpath(*parts[1:])
            if stripped.exists():
                return stripped
    return candidate


def generate_explore_section(
    module: str,
    code_roots: List[str],
    kernel_root: Optional[Path] = None,
    target_symbols: Optional[List[str]] = None,
) -> str:
    """生成 exploration_notes.md 的代码结构段。

    Args:
        module: 模块 id
        code_roots: _manifest.code_roots 中声明的路径
        kernel_root: 内核源码根目录（默认从 code_roots 推断）
        target_symbols: 可选的要深入分析的符号列表
    """
    lines = [
        f"## Code Structure (codegraph)",
        f"",
        f"Module: `{module}`",
        f"Code roots: {', '.join(code_roots)}",
        f"",
    ]

    for cr in code_roots:
        full_path = _resolve_code_root(cr, kernel_root)

        if not full_path.exists():
            lines.append(f"### {cr} (not found)")
            lines.append("")
            continue

        lines.append(f"### {cr}")
        lines.append("")
        lines.append("```")
        lines.append(get_file_structure(full_path) or "[codegraph] unavailable")
        lines.append("```")
        lines.append("")

    # 目标符号分析（以第一个可解析的 code_root 为查询根）
    if target_symbols and code_roots:
        query_root = _resolve_code_root(code_roots[0], kernel_root)
        lines.append("## Symbol Analysis")
        lines.append("")
        for sym in target_symbols:
            lines.append(f"### `{sym}`")
            lines.append("")

            for label, results in (
                ("Callers", analyze_callers(query_root, sym)),
                ("Callees", analyze_callees(query_root, sym)),
                ("Impact", analyze_impact(query_root, sym)),
            ):
                if results:
                    lines.append(f"**{label}:**")
                    for c in results[:10]:
                        lines.append(f"- `{c}`")
                    lines.append("")

    return "\n".join(lines)


# ── CLI ───────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="CodeGraph 探索辅助脚本 — explore mode 代码图谱分析"
    )
    parser.add_argument("--module", required=True, help="目标模块 id")
    parser.add_argument("--manifest", required=True, help="_manifest.yaml 路径")
    parser.add_argument("--kernel-root", default=None, help="内核源码根目录")
    parser.add_argument("--symbols", nargs="*", default=None, help="要分析的符号列表")
    parser.add_argument("--output", default=None, help="输出文件路径（追加到 exploration_notes.md）")
    parser.add_argument("--json", action="store_true", help="JSON 格式输出")
    parser.add_argument("--init-index", action="store_true",
                        help="查询前先初始化/同步 codegraph 索引（耗时，按需启用）")
    parser.add_argument("--serve", action="store_true", help="仅输出 MCP server 启动命令")
    args = parser.parse_args()

    if args.serve:
        print("# Start codegraph MCP server for AI exploration:")
        print("codegraph serve --mcp --path <kernel_root>")
        print("# Then use codegraph tools in your AI agent for real-time code exploration.")
        return

    manifest_path = Path(args.manifest)
    if not manifest_path.exists():
        print(f"ERROR: manifest not found: {manifest_path}", file=sys.stderr)
        sys.exit(1)

    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    # safe_load returns None for an empty file (and a list for malformed
    # top-level YAML): .get on either crashes with a bare AttributeError.
    # The same guard exists in archive_spec.py — mirror it here.
    if not isinstance(manifest, dict):
        print(
            f"ERROR: manifest is empty or not a mapping: {manifest_path}",
            file=sys.stderr,
        )
        sys.exit(1)
    raw_roots = manifest.get("code_roots") or []
    if not isinstance(raw_roots, list) or not all(
        isinstance(item, str) for item in raw_roots
    ):
        print(
            f"ERROR: manifest code_roots must be a list of strings: {raw_roots!r}",
            file=sys.stderr,
        )
        sys.exit(1)
    code_roots = raw_roots
    kernel_root = Path(args.kernel_root) if args.kernel_root else None

    if args.init_index:
        index_ok = True
        for cr in code_roots:
            index_ok = init_index(_resolve_code_root(cr, kernel_root)) and index_ok
        if not index_ok:
            print("[codegraph] ERROR: index initialization failed", file=sys.stderr)
            sys.exit(1)

    section = generate_explore_section(
        module=args.module,
        code_roots=code_roots,
        kernel_root=kernel_root,
        target_symbols=args.symbols,
    )

    rendered = (
        json.dumps({"module": args.module, "code_structure": section}, indent=2)
        if args.json
        else section
    )

    if args.output:
        output_path = Path(args.output)
        # Atomic read-modify-write: a crash mid-write used to leave the notes
        # truncated (the whole exploration section lost).
        import os
        import tempfile

        if output_path.exists():
            existing = output_path.read_text(encoding="utf-8")
            payload = existing + "\n" + rendered
        else:
            payload = rendered
        output_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{output_path.name}.", suffix=".tmp", dir=output_path.parent
        )
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, output_path)
        finally:
            temporary_path.unlink(missing_ok=True)
        print(f"Appended codegraph section to {output_path}")
    else:
        print(rendered)


if __name__ == "__main__":
    main()
