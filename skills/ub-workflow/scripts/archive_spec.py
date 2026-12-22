#!/usr/bin/env python3
"""Delta spec → behavior spec 事务式归档引擎。

在 closeout.archive 子步骤调用，将 change 的 delta spec 合并回 references/<module>/behavior/。

Double Checkpoint（skills/ub-workflow/change-workspace.md）：
  1. ub-design 在 design 阶段产出 delta/<domain>/spec.md
  2. closeout.archive 将 delta 合并回行为规格

设计原则（WF-03/WF-04）：
  - dry-run 与真实归档共享同一 planner：--dry-run 的冲突/错误预测与真实执行完全一致，
    并把计划 receipt 写入 <workspace>/.archive/plan-*.json。
  - 以 Requirement ID 为粒度判定：ADDED 要求 pre-archive 基线不存在（内容相同的重放
    视为可验证 no-op；内容不同 → CONFLICT）；MODIFIED/REMOVED 要求基线存在，
    MODIFIED 绝不静默降级为 ADDED。
  - plan-then-commit：全部操作计划成功（零 CONFLICT/ERROR）后才写正式目标；
    任何一项冲突/错误 → 零正式修改（不产生部分归档）。
  - 同域多条 ADDED 在内存中一次合并、单文件落盘。
  - 未知 delta 操作（如 MODIFED 拼写错误）与"非空但零有效操作"的 delta 都是解析错误。
  - 写入前备份 spec.md.bak-<date>，事务记录写 <workspace>/.archive/tx-*.json；
    提交中任何写入失败自动回滚已应用写入；--rollback-tx 支持手工恢复。
  - --plan-file 提交前校验计划完整指纹（目标/动作/旧摘要/待写入正文摘要/
    改名目标）：目标被其他运行修改或 delta 被改动 → 拒绝过期计划。

操作语义：
  ADDED    → 新增 Requirement；目标文件不存在则创建（一次可含多条）
  MODIFIED → 按 Requirement 替换（保留未变更条目）；基线缺失 → ERROR（禁止降级）
  REMOVED  → 按 Requirement 删除；全部删除后重命名 spec.md.archived-<date>
  IMPLEMENTATION-ONLY → 跳过（无行为变更）

退出码：0 成功（或 dry-run 无冲突计划）；1 解析/计划/写入错误（写入失败已自动回滚）；
        2 CONFLICT 待人工裁决（未写任何正式 spec）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Dict, List, Optional, Tuple

import yaml
from spec_contract import _validate_spec_text, visible_structure

# ── 常量 ──────────────────────────────────────────────────
OP_ADDED = "ADDED"
OP_MODIFIED = "MODIFIED"
OP_REMOVED = "REMOVED"
OP_IMPL_ONLY = "IMPLEMENTATION-ONLY"
VALID_OPS = {OP_ADDED, OP_MODIFIED, OP_REMOVED, OP_IMPL_ONLY}

# 匹配 Requirement/Scenario 标题
RE_REQUIREMENT = re.compile(r"^##[ \t]+(?:(?:ADDED|MODIFIED|REMOVED)[ \t]+)?Requirement:[ \t]*(.+?)[ \t]*$", re.MULTILINE)
RE_SCENARIO = re.compile(r"^###[ \t]+Scenario:[ \t]*(.+?)[ \t]*$", re.MULTILINE)
RE_OP_HEADER = re.compile(r"^##[ \t]+(ADDED|MODIFIED|REMOVED|IMPLEMENTATION-ONLY)\b", re.MULTILINE)
RE_H2 = re.compile(r"^##[ \t]+(.*?)[ \t]*$", re.MULTILINE)
# 操作词形态的 H2 首词（全大写，后接 Requirement）：
# 捕获 MODIFED/REMOVE/RENAMED 等拼错或未知操作，同时不误伤普通 prose 标题。
RE_OP_LIKE = re.compile(r"^([A-Z][A-Z0-9_-]+)[ \t]+Requirement\b")

ARCHIVE_DIR_NAME = ".archive"


class ArchiveError(Exception):
    """提交阶段可回滚错误。"""


# ── 数据模型 ──────────────────────────────────────────────

class Requirement:
    """单个行为需求。"""
    def __init__(self, name: str, body: str, scenarios: List[Tuple[str, str]]):
        self.name = name.strip()
        self.body = body.strip()  # Requirement 标题到下一个 Requirement 或区段末尾（原始文本）
        # scenarios: [(name, body), ...]
        self.scenarios: List[Tuple[str, str]] = scenarios

    def clean_body(self) -> str:
        """去掉可能的操作前缀 (ADDED/MODIFIED/REMOVED)，用于写入正式 spec。"""
        cleaned = self.body
        for op in VALID_OPS:
            cleaned = re.sub(rf"^##\s+{op}\s+Requirement:", "## Requirement:",
                             cleaned, count=1)
        return cleaned

    def normalized(self) -> str:
        """规范化正文用于内容等价比较（重放 no-op 判定）。"""
        lines = [ln.rstrip() for ln in self.clean_body().splitlines()]
        out: List[str] = []
        for ln in lines:
            if not ln.strip() and (not out or not out[-1].strip()):
                continue
            out.append(ln)
        while out and not out[-1].strip():
            out.pop()
        return "\n".join(out).strip()


class DeltaSpec:
    """单个 delta 档的解析结果。"""
    def __init__(self, domain: str, path: Path):
        self.domain = domain
        self.path = path
        self.ops: Dict[str, List[Requirement]] = {
            OP_ADDED: [], OP_MODIFIED: [], OP_REMOVED: [], OP_IMPL_ONLY: []
        }

    def add(self, op: str, req: Requirement):
        self.ops[op].append(req)


class ArchiveReport:
    """archive 操作记录。"""
    def __init__(self, module: str, change_id: str):
        self.module = module
        self.change_id = change_id
        self.entries: List[Dict] = []  # [{op, domain, requirement, result, detail, op_id}]

    def log(self, op: str, domain: str, req_name: str, result: str,
            detail: str = "", op_id: str = ""):
        self.entries.append({
            "op": op, "domain": domain, "requirement": req_name,
            "result": result, "detail": detail, "op_id": op_id
        })

    def has_result(self, *results: str) -> bool:
        return any(e["result"] in results for e in self.entries)

    def count_result(self, *results: str) -> int:
        return sum(1 for e in self.entries if e["result"] in results)

    def to_markdown(self) -> str:
        lines = [
            f"# Archive Report: {self.change_id}",
            f"",
            f"Module: `{self.module}`",
            f"Date: {date.today().isoformat()}",
            f"",
            f"## Operations",
            f"",
            f"| # | Operation | Domain | Requirement | Result | Detail |",
            f"|---|-----------|--------|-------------|--------|--------|",
        ]
        for i, e in enumerate(self.entries, 1):
            lines.append(
                f"| {i} | {e['op']} | {e['domain']} | {e['requirement']} | "
                f"{e['result']} | {e['detail']} |"
            )
        return "\n".join(lines)


class DomainState:
    """单个 domain 的 pre-archive 基线 + 内存合并计划。"""
    def __init__(self, domain: str, target: Path):
        self.domain = domain
        self.target = target
        self.exists = target.is_file()
        try:
            self.original_text = target.read_text(encoding="utf-8") if self.exists else ""
        except UnicodeError as exc:
            raise ArchiveError(f"baseline spec must be UTF-8: {target}") from exc
        self.sha256 = _sha256_text(self.original_text) if self.exists else None
        self.baseline: Dict[str, Requirement] = parse_behavior_spec(target) or {}
        self.planned: Dict[str, Requirement] = dict(self.baseline)
        self.touched: Dict[str, str] = {}  # requirement name → op_id（同轮碰撞检测）
        self.changed = False
        self.conflicts: List[Requirement] = []


class WriteSpec:
    """一条计划写入（提交阶段按事务执行）。"""
    def __init__(self, domain: str, target: Path, action: str,
                 content: str = "", old_sha256: Optional[str] = None,
                 rename_to: Optional[Path] = None,
                 new_sha256: Optional[str] = None):
        assert action in ("create", "rewrite", "rename")
        self.domain = domain
        self.target = target
        self.action = action
        self.content = content
        self.old_sha256 = old_sha256
        self.rename_to = rename_to
        # 本事务写入后的目标摘要（rollback_tx 从事务记录还原）：回滚前核对
        # 当前摘要，识别"已被后续事务/外部修改"的目标并拒绝破坏（R4-1）。
        self.new_sha256 = new_sha256
        self.backup: Optional[Path] = None
        # pending | applying（守卫+备份已落盘，正式改动可能未发生/已发生）
        # | applied | rolled-back | rollback-failed: <reason>
        self.state = "pending"

    def to_dict(self) -> Dict:
        if self.action == "rename":
            new_digest = None
        elif self.new_sha256 is not None:
            new_digest = self.new_sha256
        else:
            new_digest = _sha256_text(self.content)
        return {
            "domain": self.domain,
            "target": str(self.target),
            "action": self.action,
            "old_sha256": self.old_sha256,
            "new_sha256": new_digest,
            "rename_to": str(self.rename_to) if self.rename_to else None,
            "backup": str(self.backup) if self.backup else None,
            "state": self.state,
        }


# ── 工具 ──────────────────────────────────────────────────

def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    return _sha256_text(path.read_text(encoding="utf-8"))


def _slug(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower()
    return slug or "requirement"


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _name_fingerprint(req_name: str) -> str:
    """无损标识片段：不同 Requirement 名绝不共享指纹。"""
    return hashlib.sha256(req_name.encode("utf-8")).hexdigest()[:12]


def _op_id(domain: str, op: str, req_name: str) -> str:
    # slug 便于人读但有损（foo.bar 与 foo_bar 同为 foo-bar；纯中文名统一塌缩为
    # requirement），单靠 slug 会把不同需求误认成幂等重放；追加名称指纹杜绝碰撞。
    return f"{domain}:{op}:{_slug(req_name)}-{_name_fingerprint(req_name)}"


def _unique_sibling(directory: Path, base: str) -> Path:
    """目录内去重命名。

    序号插在字母类扩展名之前（tx-<ts>-2.json / plan-<ts>-2.json），绝不追加在
    扩展名之后（tx-<ts>.json-2 会躲开 scan_committed_ops 的 tx-*.json glob）；
    非字母类后缀的 base（如 spec.md.bak-<date>）序号追加在末尾，保持
    spec.md.bak-* glob 前缀不变。
    """
    candidate = directory / base
    stem, suffix = os.path.splitext(base)
    serial = 1
    while candidate.exists():
        serial += 1
        if suffix and re.fullmatch(r"\.[A-Za-z]+", suffix):
            candidate = directory / f"{stem}-{serial}{suffix}"
        else:
            candidate = directory / f"{base}-{serial}"
    return candidate


# ── 解析 ──────────────────────────────────────────────────


def parse_delta_spec(filepath: Path) -> Tuple[Optional[DeltaSpec], List[str]]:
    """解析 delta spec 文件，提取所有操作和需求。

    返回 (delta, errors)。errors 非空时 delta 不得进入计划：
      - 未知操作词（如 MODIFED）→ 解析错误，不再静默跳过
      - 操作区段内无 Requirement 条目 → 解析错误
      - 非空文件但零有效操作区段 → 解析错误
    """
    if not filepath.exists():
        return None, [f"delta spec not found: {filepath}"]

    try:
        text = filepath.read_text(encoding="utf-8-sig")
    except UnicodeError as exc:
        return None, [f"delta spec must be UTF-8: {filepath}"]
    # 从路径提取 domain 名：delta/<domain>/spec.md
    domain = filepath.parent.name if filepath.parent.name != "delta" else "root"

    delta = DeltaSpec(domain, filepath)
    visible, errors = visible_structure(text)

    # 未知操作检测：操作词形态的 H2 首词不在 VALID_OPS → 拒绝（如 MODIFED）
    for m in RE_H2.finditer(visible):
        heading = m.group(1)
        word = RE_OP_LIKE.match(heading)
        if word and word.group(1) not in VALID_OPS:
            errors.append(
                f"unknown delta op {word.group(1)!r} in heading '## {heading}' "
                f"(valid ops: {', '.join(sorted(VALID_OPS))})"
            )

    # Structural offsets come from the SAME fence-aware view as validation.
    op_matches = list(RE_OP_HEADER.finditer(visible))
    op_sections = len(op_matches)
    assigned_requirements = set()
    for op_index, op_match in enumerate(op_matches):
        start = op_match.start()
        end = op_matches[op_index + 1].start() if op_index + 1 < len(op_matches) else len(text)
        section = text[start:end]
        section_visible = visible[start:end]
        op = op_match.group(1)

        if op == OP_IMPL_ONLY:
            # IMPLEMENTATION-ONLY 无需求，记录一个虚条目
            delta.add(op, Requirement("(no behavior change)", section.strip(), []))
            continue

        # 提取该 op 区段下的所有 Requirement（含 '## <OP> Requirement: <name>' 单行式）
        req_matches = list(RE_REQUIREMENT.finditer(section_visible))
        if not req_matches:
            errors.append(
                f"operation section '{op}' contains no '## Requirement:' entry"
            )
            continue
        for i, rm in enumerate(req_matches):
            assigned_requirements.add(start + rm.start())
            req_name = rm.group(1).strip()
            req_start = rm.start()
            # 该 requirement 的终止位置：下一个 requirement 或 section 末尾
            if i + 1 < len(req_matches):
                req_end = req_matches[i + 1].start()
            else:
                req_end = len(section)
            req_body = section[req_start:req_end].strip()
            scenarios = [(s.group(1).strip(), "") for s in RE_SCENARIO.finditer(section_visible[req_start:req_end])]
            req = Requirement(req_name, req_body, scenarios)
            if op in (OP_ADDED, OP_MODIFIED):
                problems = _validate_spec_text("# Delta\n## Purpose\nChange\n" + req.clean_body())
                errors.extend("invalid requirement: " + repr(problem).encode("ascii", "backslashreplace").decode() for problem in problems)
            delta.add(op, req)

    for match in RE_REQUIREMENT.finditer(visible):
        if match.start() not in assigned_requirements:
            errors.append("Requirement outside a behavior operation: " + ascii(match.group(1)))
    if not errors and op_sections == 0:
        errors.append(
            "delta spec contains no valid operation section "
            "(expected at least one of: ADDED / MODIFIED / REMOVED / IMPLEMENTATION-ONLY)"
        )

    return delta, errors


def parse_behavior_spec(filepath: Path) -> Optional[Dict[str, Requirement]]:
    """解析既有行为规格，按 Requirement 名建立有序索引。"""
    if not filepath.exists():
        return None

    try:
        text = filepath.read_text(encoding="utf-8-sig")
    except UnicodeError as exc:
        raise ArchiveError(f"spec must be UTF-8: {filepath}") from exc
    visible, errors = visible_structure(text)
    canonical_visible = re.sub(r"^##[ \t]+(?:ADDED|MODIFIED|REMOVED)[ \t]+Requirement:", "## Requirement:", visible, flags=re.MULTILINE)
    errors.extend(_validate_spec_text(canonical_visible))
    if errors:
        raise ArchiveError("invalid baseline: " + ascii("; ".join(errors)))
    req_map: Dict[str, Requirement] = {}

    # 容忍历史污染：正式 spec 中残留的操作前缀也参与匹配，
    # 渲染时由 clean_body 归一化，避免重写时静默丢失条款。
    req_matches = list(RE_REQUIREMENT.finditer(visible))

    for i, rm in enumerate(req_matches):
        req_name = rm.group(1).strip()
        req_start = rm.start()
        next_heading = RE_H2.search(visible, rm.end())
        req_end = next_heading.start() if next_heading else len(text)
        req_body = text[req_start:req_end].strip()
        scenarios = [(s.group(1).strip(), "") for s in RE_SCENARIO.finditer(visible[req_start:req_end])]
        req_map[req_name] = Requirement(req_name, req_body, scenarios)

    return req_map


def _extract_purpose(text: str) -> str:
    """从既有 spec 中提取 Purpose 段。"""
    visible, _errors = visible_structure(text)
    headings = list(RE_H2.finditer(visible))
    for index, heading in enumerate(headings):
        if heading.group(1).strip().lower() == "purpose":
            end = headings[index+1].start() if index+1 < len(headings) else len(text)
            return text[heading.end():end].strip()
    return ""


def _extract_title(text: str) -> str:
    """从既有 spec 中提取标题行。"""
    visible, _errors = visible_structure(text)
    match = re.search(r"^#[ \t]+([^\r\n]+)$", visible, re.MULTILINE)
    if match:
        return match.group(1).strip()
    return ""


def render_spec(state: DomainState) -> str:
    """从计划状态渲染完整 spec 文本（保留原 title/Purpose）。"""
    if state.exists:
        visible, _ = visible_structure(state.original_text)
        chunks, cursor, original_names = [], 0, set()
        for match in RE_REQUIREMENT.finditer(visible):
            name = match.group(1).strip()
            original_names.add(name)
            next_heading = RE_H2.search(visible, match.end())
            end = next_heading.start() if next_heading else len(visible)
            chunks.append(state.original_text[cursor:match.start()])
            if name in state.planned:
                chunks.append(state.planned[name].clean_body() + "\n\n")
            cursor = end
        chunks.append(state.original_text[cursor:])
        additions = [req.clean_body() for name, req in state.planned.items() if name not in original_names]
        body = "".join(chunks)
        return body.rstrip() + ("\n\n" + "\n\n".join(additions) if additions else "") + "\n"
    sections = [f"# {state.domain.capitalize()} Behavior", "## Purpose",
                f"Behavior contract for {state.domain} domain."]
    sections.extend(req.clean_body() for req in state.planned.values())
    return "\n\n".join(sections) + "\n"


# ── 计划（dry-run 与真实归档共用）─────────────────────────

def scan_committed_ops(workspace: Path) -> set:
    """扫描历史事务记录，返回已提交操作 id 集合（用于重放 no-op 判定）。"""
    committed = set()
    archive_dir = workspace / ARCHIVE_DIR_NAME
    if not archive_dir.is_dir():
        return committed
    for tx_file in sorted(archive_dir.glob("tx-*.json")):
        try:
            tx = json.loads(tx_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if tx.get("status") != "committed":
            continue
        for entry in tx.get("operations", []):
            if entry.get("result") in ("add", "modify", "remove") and entry.get("op_id"):
                committed.add(entry["op_id"])
    return committed


def plan_archive(deltas: List[Tuple[DeltaSpec, List[str]]], module_refs: Path,
                 behavior_root: str, report: ArchiveReport,
                 committed_ops: set) -> Dict[str, DomainState]:
    """把所有 delta 计划到内存状态；所有判定（含冲突）在此完成，不做任何写入。

    判定基准是 pre-archive 基线（磁盘现状）；同一轮内两个操作触碰同一
    Requirement → ERROR。CONFLICT/ERROR 只记录到 report，由调用方决定零写入。
    """
    states: Dict[str, DomainState] = {}

    def get_state(domain: str) -> DomainState:
        if domain not in states:
            target = module_refs / behavior_root / domain / "spec.md"
            states[domain] = DomainState(domain, target)
        return states[domain]

    for delta, errors in deltas:
        domain = delta.domain if delta is not None else "-"
        for err in errors:
            report.log("ERROR", domain, "-", "parse_error", err)
        if errors or delta is None:
            continue
        try:
            state = get_state(delta.domain)
        except ArchiveError as exc:
            report.log("ERROR", domain, "-", "parse_error", str(exc))
            continue

        # 重复操作检测由 _claim 统一负责：同一轮（跨 delta 文件）任何两个操作
        # 触碰同一 Requirement 都记 ERROR，不做部分合并。

        for req in delta.ops[OP_REMOVED]:
            _plan_removed(state, req, report, committed_ops)
        for req in delta.ops[OP_ADDED]:
            _plan_added(state, req, report)
        for req in delta.ops[OP_MODIFIED]:
            _plan_modified(state, req, report)
        for req in delta.ops[OP_IMPL_ONLY]:
            report.log(OP_IMPL_ONLY, state.domain, req.name, "skipped",
                       "No behavior change")

    return states


def _claim(state: DomainState, req: Requirement, op: str,
           report: ArchiveReport) -> Optional[str]:
    """同轮碰撞检测 + op_id 生成。返回 None 表示该操作已记 ERROR。"""
    oid = _op_id(state.domain, op, req.name)
    prev = state.touched.get(req.name)
    if prev:
        report.log(op, state.domain, req.name, "ERROR",
                   f"requirement touched twice in one archive run (previous op: {prev})",
                   op_id=oid)
        return None
    state.touched[req.name] = oid
    return oid


def _plan_added(state: DomainState, req: Requirement, report: ArchiveReport):
    oid = _claim(state, req, OP_ADDED, report)
    if oid is None:
        return
    existing = state.baseline.get(req.name)
    if existing is not None:
        if existing.normalized() == req.normalized():
            report.log(OP_ADDED, state.domain, req.name, "no-op",
                       f"replay: identical requirement already present in baseline",
                       op_id=oid)
            return
        state.conflicts.append(req)
        report.log(OP_ADDED, state.domain, req.name, "CONFLICT",
                   f"requirement already exists with different content; "
                   f"manual resolution required", op_id=oid)
        return
    state.planned[req.name] = req
    state.changed = True
    report.log(OP_ADDED, state.domain, req.name, "add", "planned add", op_id=oid)


def _plan_modified(state: DomainState, req: Requirement, report: ArchiveReport):
    oid = _claim(state, req, OP_MODIFIED, report)
    if oid is None:
        return
    existing = state.baseline.get(req.name)
    if not state.exists or existing is None:
        report.log(
            OP_MODIFIED, state.domain, req.name, "ERROR",
            "MODIFIED target requirement not found in pre-archive baseline; "
            "silent ADDED fallback is forbidden - use an explicit ADDED operation",
            op_id=oid)
        return
    if existing.normalized() == req.normalized():
        report.log(OP_MODIFIED, state.domain, req.name, "no-op",
                   "replay: baseline already matches delta content", op_id=oid)
        return
    state.planned[req.name] = req
    state.changed = True
    report.log(OP_MODIFIED, state.domain, req.name, "modify",
               "planned replace (unchanged requirements preserved)", op_id=oid)


def _plan_removed(state: DomainState, req: Requirement, report: ArchiveReport,
                  committed_ops: set):
    oid = _claim(state, req, OP_REMOVED, report)
    if oid is None:
        return
    if not state.exists or req.name not in state.baseline:
        if oid in committed_ops:
            report.log(OP_REMOVED, state.domain, req.name, "no-op",
                       "replay: already removed by a committed transaction",
                       op_id=oid)
            return
        report.log(OP_REMOVED, state.domain, req.name, "ERROR",
                   "REMOVED target requirement not found in pre-archive baseline",
                   op_id=oid)
        return
    if req.name in state.planned:
        del state.planned[req.name]
    state.changed = True
    report.log(OP_REMOVED, state.domain, req.name, "remove",
               "planned remove", op_id=oid)


def build_writes(states: Dict[str, DomainState]) -> List[WriteSpec]:
    """把计划状态转换为写入清单（只在计划零 CONFLICT/ERROR 时调用）。"""
    writes: List[WriteSpec] = []
    today = date.today().isoformat()
    for domain in sorted(states):
        state = states[domain]
        if not state.changed:
            continue
        if not state.exists:
            writes.append(WriteSpec(domain, state.target, "create",
                                    content=render_spec(state)))
        elif not state.planned:
            rename_to = _unique_sibling(state.target.parent,
                                        f"spec.md.archived-{today}")
            writes.append(WriteSpec(domain, state.target, "rename",
                                    old_sha256=state.sha256, rename_to=rename_to))
        else:
            writes.append(WriteSpec(domain, state.target, "rewrite",
                                    content=render_spec(state),
                                    old_sha256=state.sha256))
    return writes


# ── 冲突标记（人工裁决入口，不属于正式 spec 修改）──────────

def _write_conflict_marker(target: Path, delta_domain: str, req: Requirement) -> Path:
    """写冲突标记文件，供人工裁决。返回标记文件路径。"""
    base = f"spec.md.CONFLICT-{date.today().isoformat()}-{_slug(req.name)}"
    conflict_path = _unique_sibling(target.parent, base)
    existing_text = (target.read_text(encoding="utf-8")
                     if target.is_file() else "(target spec.md does not exist)")
    lines = [
        f"# CONFLICT: {req.name}",
        f"",
        f"Delta domain: `{delta_domain}`",
        f"Operation: ADDED",
        f"Date: {date.today().isoformat()}",
        f"",
        f"## Delta content (what was being added)",
        f"{req.body}",
        f"",
        f"## Existing spec (what already exists)",
        f"```",
        f"{existing_text}",
        f"```",
        f"",
        f"## Resolution",
        f"Choose one:",
        f"1. Merge the delta content into the existing spec → delete this file and re-run archive",
        f"2. Reject the delta → delete this file and the delta spec",
        f"3. Replace existing spec → move spec.md to spec.md.backup, then re-run archive",
    ]
    target.parent.mkdir(parents=True, exist_ok=True)
    conflict_path.write_text("\n".join(lines), encoding="utf-8")
    return conflict_path


# ── 事务提交与回滚 ────────────────────────────────────────

def _atomic_write(target: Path, content: str):
    fd, temporary = tempfile.mkstemp(prefix=target.name + ".tmp-archive-", dir=target.parent)
    try:
        # newline="\n" 使写入行尾与平台无关（哈希链建立在规范化文本上，
        # 写入端确定性是 read-back 校验成立的前提）；fsync 落盘后再 replace。
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _create_backup(target: Path) -> Path:
    """MODIFIED/REMOVED 前备份原文件为 spec.md.bak-<date>（archive-protocol.md 承诺）。"""
    backup = _unique_sibling(target.parent, f"{target.name}.bak-{date.today().isoformat()}")
    shutil.copy2(target, backup)
    return backup


def _prepare_write(write: WriteSpec):
    """守卫校验 + 备份物理落盘；不触碰正式目标。

    必须在正式改动与 applying 状态持久化之前完成：进程在任意时点被中断
    （kill/断电/崩溃），--rollback-tx 都能凭事务记录中的 backup 路径与
    old_sha256 完整还原（R3-1）。
    """
    # 提交时点重新校验计划前提：目标在 plan 与 commit 之间被其他运行改动
    # → 拒绝过期计划（stale plan），交由上层回滚。
    if write.action == "create":
        if write.target.exists():
            raise ArchiveError(
                f"target appeared between plan and commit (stale plan): {write.target}"
            )
        return
    current = _sha256_file(write.target)
    if current != write.old_sha256:
        raise ArchiveError(
            f"target changed between plan and commit (stale plan): {write.target}"
        )
    if write.action == "rename" and write.rename_to.exists():
        raise ArchiveError(
            f"rename destination appeared between plan and commit: {write.rename_to}"
        )
    write.backup = _create_backup(write.target)


def _execute_write(write: WriteSpec):
    """正式修改目标文件；仅允许在 applying 状态已持久化之后调用。"""
    if write.action == "create":
        write.target.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(write.target, write.content)
    elif write.action == "rewrite":
        _atomic_write(write.target, write.content)
    elif write.action == "rename":
        write.target.rename(write.rename_to)


def _verify_restored(write: WriteSpec):
    """恢复后严格校验：目标必须回到原始摘要，rename 目标必须消失。"""
    current = _sha256_file(write.target)
    if current != write.old_sha256:
        raise ArchiveError(
            f"restore verification failed for {write.target}: expected digest "
            f"{write.old_sha256}, found {current}")
    if write.action == "rename" and write.rename_to and write.rename_to.exists():
        raise ArchiveError(
            f"rename destination still present after rollback: {write.rename_to}")


def _expected_new_digest(write: WriteSpec) -> Optional[str]:
    """本事务写入后目标应有的摘要（记录缺失时退回 content 计算）。"""
    if write.new_sha256 is not None:
        return write.new_sha256
    if write.action != "rename" and write.content:
        return _sha256_text(write.content)
    return None


def _revert_write(write: WriteSpec):
    """恢复正式目标并严格校验结果；严禁静默跳过（R3-2）。

    备份缺失、备份内容与原始摘要不符、恢复后摘要不匹配 → ArchiveError，
    由调用方置 rollback-failed 并以非零码退出（虚报 rolled-back 会让已被
    修改的正式文件永久失守）。

    删除/覆盖前先核对目标当前摘要（R4-1）：事务 A 回滚时，若目标已被后续
    事务 B（或外部编辑）修改，无条件删除/用旧备份覆盖会销毁 B 的数据 ——
    必须拒绝并置 rollback-failed。
    """
    if write.action == "create":
        current = _sha256_file(write.target)
        expected_new = _expected_new_digest(write)
        if (current is not None and expected_new is not None
                and current != expected_new):
            raise ArchiveError(
                f"target modified after transaction ({write.target}): "
                f"expected digest {expected_new}, found {current}; "
                "refusing to delete modified file")
        # A blocked parent means this create never produced a target.
        # On POSIX unlink(child-of-file) raises ENOTDIR even with missing_ok.
        if current is None and not write.target.exists() and not write.target.is_symlink():
            return
        write.target.unlink(missing_ok=True)
        if write.target.exists():
            raise ArchiveError(
                f"cannot remove created target during rollback: {write.target}")
        return
    if write.action == "rewrite":
        current = _sha256_file(write.target)
        expected_new = _expected_new_digest(write)
        if (current is not None and current != expected_new
                and current != write.old_sha256):
            raise ArchiveError(
                f"target modified after transaction ({write.target}): "
                f"expected digest {expected_new} or {write.old_sha256}, "
                f"found {current}; refusing to overwrite subsequent "
                "modifications")
        if not write.backup or not write.backup.is_file():
            raise ArchiveError(
                f"backup missing, cannot restore {write.target}: {write.backup}")
        if _sha256_file(write.backup) != write.old_sha256:
            raise ArchiveError(
                f"backup content does not match the recorded original digest "
                f"({write.backup}); refusing to restore unverified content")
        fd, tmp_name = tempfile.mkstemp(prefix=write.target.name + ".rollback.", dir=write.target.parent)
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            shutil.copy2(write.backup, tmp)
            if _sha256_file(tmp) != write.old_sha256:
                raise ArchiveError("restoration temporary file digest mismatch")
            if _sha256_file(write.target) != current:
                raise ArchiveError("target changed during rollback; refusing overwrite")
            os.replace(tmp, write.target)
        finally:
            tmp.unlink(missing_ok=True)
    elif write.action == "rename":
        if write.rename_to and write.rename_to.exists():
            if _sha256_file(write.rename_to) != write.old_sha256:
                raise ArchiveError(
                    f"renamed-away file does not match the recorded original "
                    f"digest ({write.rename_to}); refusing to restore "
                    "unverified content")
            if write.target.exists():
                raise ArchiveError(
                    f"cannot rename back, target already exists: {write.target}")
            write.rename_to.rename(write.target)
        # rename_to 缺失：要么先前已还原（下面校验通过），要么文件丢失（下面报错）。
    _verify_restored(write)


def _persist_tx(tx_path: Path, tx: Dict):
    tx_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tx_path.with_name(tx_path.name + ".tmp")
    tmp.write_text(json.dumps(tx, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, tx_path)


def commit_writes(writes: List[WriteSpec], tx_path: Path, report: ArchiveReport) -> bool:
    """按事务执行写入清单；任何失败自动回滚已应用写入。返回是否全部提交成功。"""
    tx = {
        "tx_id": f"{tx_path.stem}-{_utc_stamp()}",
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "operations": list(report.entries),
        "writes": [w.to_dict() for w in writes],
    }
    # 恢复信息先落盘：事务记录本身写不出去（磁盘满/权限）时禁止任何正式写入，
    # 否则失败后既无法自动回滚、也无法 --rollback-tx 恢复。
    try:
        _persist_tx(tx_path, tx)
    except OSError as exc:
        report.log("ERROR", "-", "-", "tx_init_failed",
                   f"cannot initialize transaction record {tx_path}: {exc}; "
                   "no formal file was written")
        return False

    engaged: List[WriteSpec] = []  # applying 或 applied：需参与回滚的写入
    failure: Optional[str] = None
    for write, tx_entry in zip(writes, tx["writes"]):
        try:
            # 守卫 + 备份物理落盘（不触碰正式文件）。
            _prepare_write(write)
            # applying + backup 路径先持久化、后改正式文件：进程在任意点被
            # 中断（kill/断电），--rollback-tx 都能识别并完整还原（R3-1）。
            write.state = "applying"
            engaged.append(write)
            tx_entry.update(write.to_dict())
            _persist_tx(tx_path, tx)
            _execute_write(write)
            # applied 记账先于事务落盘：_persist_tx 失败时当前 write 一并回滚
            # （正式文件已改而记录缺失是最危险的组合，绝不允许）。
            write.state = "applied"
            tx_entry.update(write.to_dict())
            _persist_tx(tx_path, tx)
        except (OSError, ArchiveError) as exc:
            failure = f"{type(exc).__name__}: {exc}"
            break

    if failure is not None:
        rollback_failures = 0
        for write in reversed(engaged):
            try:
                _revert_write(write)
                write.state = "rolled-back"
            except (OSError, ArchiveError) as exc:
                rollback_failures += 1
                write.state = f"rollback-failed: {exc}"
        # 任一恢复失败 → 事务整体 rollback-failed（--rollback-tx 可重试）；
        # 全部成功才允许 rolled-back，绝不虚报恢复完成。
        tx["status"] = "rolled-back" if rollback_failures == 0 else "rollback-failed"
        tx["writes"] = [w.to_dict() for w in writes]
        tx["failure"] = failure
        try:
            _persist_tx(tx_path, tx)
        except OSError as exc:
            print(f"WARNING: cannot update transaction record {tx_path}: {exc}; "
                  f"run --rollback-tx {tx_path} to retry recovery", file=sys.stderr)
        detail = (f"commit failed, {len(engaged)} engaged write(s) reverted "
                  f"(applied or in-flight): {failure}; "
                  f"transaction record: {tx_path}")
        if rollback_failures:
            detail += (f"; {rollback_failures} write(s) FAILED to revert, transaction "
                       f"status=rollback-failed, retry with: --rollback-tx {tx_path}")
        report.log("ERROR", "-", "-", "rolled_back", detail)
        return False

    tx["status"] = "committed"
    tx["writes"] = [w.to_dict() for w in writes]
    try:
        _persist_tx(tx_path, tx)
    except OSError as exc:
        # 正式归档已全部成功，仅状态戳写失败：磁盘记录停留在 pending/applied，
        # --rollback-tx 仍可完整撤销；不得谎报归档失败。
        print(f"WARNING: archive applied but cannot finalize transaction record "
              f"{tx_path}: {exc}", file=sys.stderr)
        report.log("WARNING", "-", "-", "tx_finalize_failed",
                   f"all writes committed but transaction record could not be "
                   f"finalized: {exc}; record stays pending, --rollback-tx {tx_path} "
                   "can still revert")
    return True


def rollback_tx(tx_path: Path) -> int:
    """--rollback-tx：按事务记录反向恢复（中断恢复入口）。"""
    try:
        tx = json.loads(tx_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"ERROR: cannot read transaction record {tx_path}: {exc}", file=sys.stderr)
        return 1
    if tx.get("status") == "rolled-back":
        print(f"Transaction already rolled back: {tx.get('tx_id')}")
        return 0
    reverted = 0
    failures = []
    for entry in reversed(tx.get("writes", [])):
        state = str(entry.get("state", ""))
        # applying = 执行中被中断（备份已落盘、正式改动可能发生也可能未发生）
        #   → 必须还原并严格校验（R3-1）；
        # rollback-failed 条目必须重试（文件占用/权限失败常是暂时的）；
        # 只跳过 pending（从未进入执行）与 rolled-back（已恢复并校验）。
        if (state not in ("applied", "applying")
                and not state.startswith("rollback-failed")):
            continue
        write = WriteSpec(
            entry.get("domain", ""), Path(entry["target"]), entry["action"],
            old_sha256=entry.get("old_sha256"),
            rename_to=Path(entry["rename_to"]) if entry.get("rename_to") else None,
            new_sha256=entry.get("new_sha256"),
        )
        write.backup = Path(entry["backup"]) if entry.get("backup") else None
        try:
            _revert_write(write)
            entry["state"] = "rolled-back"
            reverted += 1
        except (OSError, ArchiveError) as exc:
            entry["state"] = f"rollback-failed: {exc}"
            failures.append(f"{write.target}: {exc}")
    tx["status"] = "rolled-back" if not failures else "rollback-failed"
    try:
        _persist_tx(tx_path, tx)
    except OSError as exc:
        print(f"ERROR: cannot update transaction record: {exc}", file=sys.stderr)
        return 1
    print(f"Rolled back {reverted} write(s) from {tx.get('tx_id')}.")
    for item in failures:
        print(f"  FAILED: {item}", file=sys.stderr)
    return 1 if failures else 0


def verify_plan_file(plan_path: Path, writes: List[WriteSpec],
                     report: ArchiveReport) -> bool:
    """--plan-file：提交前校验 receipt 完整指纹；目标或计划正文不符 → 拒绝过期计划。

    校验元组绑定 (target, action, old_sha256, new_sha256, rename_to)（R5-2）：
    仅核对前三项时，dry-run 后篡改 delta（同一目标的 rewrite、旧摘要未变）
    即可让旧回执放行完全不同的归档内容（如把 REMOVED alpha 换成 REMOVED
    beta）；new_sha256 把校验绑定到待写入正文，rename_to 绑定到改名目标。
    """
    try:
        receipt = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        report.log("ERROR", "-", "-", "ERROR", f"cannot read plan receipt: {exc}")
        return False
    expected = {
        (w.get("target"), w.get("action"), w.get("old_sha256"),
         w.get("new_sha256"), w.get("rename_to"))
        for w in receipt.get("writes", [])
    }
    # to_dict() 与 receipt 落盘时执行完全相同的归一化：new_sha256 取待写入
    # 正文摘要（rename 动作恒为 None），rename_to 取字符串规范化路径。
    actual = {
        (d["target"], d["action"], d["old_sha256"],
         d["new_sha256"], d["rename_to"])
        for d in (w.to_dict() for w in writes)
    }
    if expected != actual:
        report.log(
            "ERROR", "-", "-", "ERROR",
            "stale plan: planned contents or targets changed since plan "
            f"receipt was written ({plan_path}); re-run --dry-run to produce "
            "a fresh plan")
        return False
    return True


# ── CLI ───────────────────────────────────────────────────

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Delta spec → behavior spec 事务式归档引擎"
    )
    parser.add_argument(
        "--workspace",
        help="change 运行时工作区根目录 (ub-workspace/changes/<change-id>/)"
    )
    parser.add_argument(
        "--module",
        help="目标模块 id"
    )
    parser.add_argument(
        "--refs-root", default=None,
        help="模块 references 根目录 (默认: <bundle>/references/)"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="只计划不写入正式目标；计划 receipt 写入 <workspace>/.archive/"
    )
    parser.add_argument(
        "--plan-file", default=None,
        help="提交前校验此前 --dry-run 产生的计划 receipt；目标或待写入正文指纹不符则拒绝过期计划"
    )
    parser.add_argument(
        "--rollback-tx", default=None, metavar="TX_JSON",
        help="按事务记录反向恢复（中断恢复入口），不执行归档"
    )
    parser.add_argument(
        "--report-out", default=None,
        help="archive_report.md 输出路径（默认 <workspace>/archive_report.md）"
    )
    parser.add_argument(
        "--json", action="store_true",
        help="以 JSON 格式输出报告"
    )
    args = parser.parse_args(argv)

    if args.rollback_tx:
        return rollback_tx(Path(args.rollback_tx))

    if not args.workspace or not args.module:
        print("ERROR: --workspace and --module are required for archiving",
              file=sys.stderr)
        return 1

    workspace = Path(args.workspace).resolve()
    module = args.module

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", module):
        print(f"ERROR: unsafe module id: {module!r}", file=sys.stderr)
        return 1

    if args.refs_root:
        refs_root = Path(args.refs_root).resolve()
    else:
        # 三级推断：显式 --refs-root > 环境变量 UB_BUNDLE_ROOT > __file__ 上溯兜底
        # （安装态/源码仓内直跑两种场景下均正确）
        env_bundle = os.environ.get("UB_BUNDLE_ROOT")
        if env_bundle:
            refs_root = Path(env_bundle).resolve() / "references"
        else:
            # 自动推断：scripts/.. → ub-workflow/.. → skills/.. → bundle root
            refs_root = Path(__file__).resolve().parents[3] / "references"

    module_refs = refs_root / module
    try:
        module_refs.resolve().relative_to(refs_root.resolve())
    except ValueError:
        print(f"ERROR: module references escape refs root: {module_refs}",
              file=sys.stderr)
        return 1
    if not module_refs.is_dir():
        print(f"ERROR: module references not found: {module_refs}", file=sys.stderr)
        return 1

    # 加载 _manifest.yaml 确认 behavior_root（合并目标目录，默认 behavior/）
    manifest_path = module_refs / "_manifest.yaml"
    behavior_root = "behavior"
    if manifest_path.exists():
        # safe_load 对空文件返回 None；GBK 解码失败 (⊂ UnicodeError ⊂ ValueError)
        # 不能以裸 traceback 退出而丢掉部分报告。
        try:
            manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            print(f"ERROR: cannot read/parse {manifest_path}: {exc}", file=sys.stderr)
            return 1
        if not isinstance(manifest, dict):
            print(f"ERROR: malformed _manifest.yaml (not a mapping): {manifest_path}",
                  file=sys.stderr)
            return 1
        if manifest.get("module") != module:
            print(f"ERROR: manifest module mismatch: expected {module!r}, "
                  f"got {manifest.get('module')!r}", file=sys.stderr)
            return 1
        declared = manifest.get("behavior_root")
        if isinstance(declared, str) and declared.strip():
            declared = declared.strip().rstrip("/")
            if (
                declared.startswith("/")
                or "\\" in declared
                or re.match(r"^[A-Za-z]:", declared) is not None
                or PureWindowsPath(declared).is_absolute()
                or ".." in Path(declared).parts
                or ".." in PureWindowsPath(declared).parts
            ):
                print(f"ERROR: unsafe behavior_root in manifest: {declared!r}",
                      file=sys.stderr)
                return 1
            behavior_root = declared

    delta_dir = workspace / "delta"
    if not delta_dir.is_dir():
        print(f"No delta directory found at {delta_dir}", file=sys.stderr)
        return 1

    change_id = workspace.name
    report = ArchiveReport(module, change_id)

    delta_files = sorted(delta_dir.glob("**/spec.md"))
    if not delta_files:
        print("No delta spec files found", file=sys.stderr)
        return 1

    # ── 计划（dry-run 与真实归档共用同一 planner）──
    deltas = [parse_delta_spec(f) for f in delta_files]
    committed_ops = scan_committed_ops(workspace)
    states = plan_archive(
        [(d, errs) for d, errs in deltas if d is not None or errs],
        module_refs, behavior_root, report, committed_ops,
    )
    for state in states.values():
        if state.planned:
            for problem in _validate_spec_text(render_spec(state)):
                report.log("ERROR", state.domain, "-", "parse_error", ascii(problem))
    has_conflict = report.count_result("CONFLICT") > 0
    has_error = report.count_result("ERROR", "parse_error") > 0
    writes = build_writes(states) if not (has_conflict or has_error) else []

    archive_dir = workspace / ARCHIVE_DIR_NAME
    archive_dir.mkdir(parents=True, exist_ok=True)

    if args.dry_run:
        receipt_path = _unique_sibling(archive_dir, f"plan-{_utc_stamp()}.json")
        receipt = {
            "plan_id": receipt_path.stem,
            "module": module,
            "change_id": change_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "operations": list(report.entries),
            "writes": [w.to_dict() for w in writes],
            "blocked": bool(has_conflict or has_error),
        }
        _persist_tx(receipt_path, receipt)
        _emit(report, args.json)
        print(f"\nDry-run plan receipt: {receipt_path}", file=sys.stderr)
        if has_conflict:
            print(f"WARNING: {report.count_result('CONFLICT')} conflict(s) predicted; "
                  f"real run will refuse to write formal specs.", file=sys.stderr)
            return 2
        if has_error:
            print(f"WARNING: {report.count_result('ERROR', 'parse_error')} error(s) predicted; "
                  f"real run will refuse to write formal specs.", file=sys.stderr)
            return 1
        return 0

    # ── 真实归档 ──
    if has_conflict:
        markers = []
        for state in states.values():
            for req in state.conflicts:
                markers.append(_write_conflict_marker(state.target, state.domain, req))
        _write_report_file(report, args, workspace)
        _emit(report, args.json)
        print(f"\nWARNING: {len(markers)} conflict(s) require manual resolution; "
              f"no formal spec was modified.", file=sys.stderr)
        return 2

    if has_error:
        _write_report_file(report, args, workspace)
        _emit(report, args.json)
        print(f"\nWARNING: {report.count_result('ERROR', 'parse_error')} error(s) during "
              f"planning; no formal spec was modified.", file=sys.stderr)
        return 1

    if args.plan_file and not verify_plan_file(Path(args.plan_file), writes, report):
        _write_report_file(report, args, workspace)
        _emit(report, args.json)
        return 1

    if writes:
        tx_path = _unique_sibling(archive_dir, f"tx-{_utc_stamp()}.json")
        if not commit_writes(writes, tx_path, report):
            _write_report_file(report, args, workspace)
            _emit(report, args.json)
            print("\nWARNING: archive commit failed; applied writes were rolled back.",
                  file=sys.stderr)
            return 1
        print(f"Transaction record: {tx_path}", file=sys.stderr)
    else:
        report.log("-", "-", "-", "no-op",
                   "plan produced no formal writes (replay or implementation-only)")

    _write_report_file(report, args, workspace)
    _emit(report, args.json)
    return 0


def _write_report_file(report: ArchiveReport, args, workspace: Path):
    out = Path(args.report_out) if args.report_out else workspace / "archive_report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report.to_markdown() + "\n", encoding="utf-8")


def _emit(report: ArchiveReport, as_json: bool):
    # Do not fail after a successful commit solely because the host uses GBK.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    if as_json:
        print(json.dumps(report.entries, indent=2, ensure_ascii=True))
    else:
        print(report.to_markdown())


if __name__ == "__main__":
    raise SystemExit(main())
