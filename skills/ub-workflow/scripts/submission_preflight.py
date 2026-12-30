# SPDX-License-Identifier: MulanPSL-2.0
"""Read-only submission checks. Inputs are public task files and local tool receipts."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

MAX_DRAFT = 256 * 1024


def decode(text):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate property")
            result[key] = value
        return result

    def invalid(_):
        raise ValueError("invalid number")

    return json.loads(text, object_pairs_hook=unique, parse_constant=invalid)


def obj(value):
    return value if type(value) is dict else {}


def array(value):
    return value if type(value) is list else []


def text(value):
    return value.strip() if type(value) is str else ""


def _outer_condition(lines, a, b):
    """The primary excerpt spans a branch end and its successor, but omits the condition."""
    if a <= 1 or b-a < 2 or b-a >= 24:
        return False
    before = lines[a-2].split("//", 1)[0].strip()
    if not re.fullmatch(r"(?:else\s+)?if\s*\([^;{}]+\)\s*\{", before):
        return False
    excerpt = "\n".join(lines[a-1:b])
    # Ignore braces in comments and quoted data. Ambiguous excerpts need no advice.
    if '/*' in excerpt or '*/' in excerpt or '\\\n' in excerpt:
        return False
    code = re.sub(r'''(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//[^\n]*)''', ' ', excerpt)
    depth = 0
    for brace in re.finditer(r"[{}]", code):
        if brace[0] == '{':
            depth += 1
        elif depth:
            depth -= 1
        else:
            return bool(re.search(r"\w", code[:brace.start()]) and
                        re.search(r"\w", code[brace.end():]))
    return False


class Review:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        self.issues = []

    def issue(self, path, code, message, level="error"):
        self.issues.append(dict(path=path, code=code, level=level, message=message))

    def require(self, condition, path, message, code="contract"):
        if not condition:
            self.issue(path, code, message)
        return bool(condition)

    def file(self, relative):
        p = (self.root / relative).resolve()
        if not p.is_relative_to(self.root) or not p.is_file():
            raise ValueError("unavailable public file")
        return p

    def load(self, relative):
        return decode(self.file(relative).read_text(encoding="utf-8-sig"))

    def lab(self, order=None):
        receipt = "lab/last.json"
        if order and all(type(item) is str for item in order):
            label = json.dumps(order, ensure_ascii=True, separators=(",", ":")).encode("ascii")
            path = "lab/replays/" + hashlib.sha256(label).hexdigest() + ".json"
            if (self.root / path).is_file():
                receipt = path
        if not (self.root / receipt).exists():
            self.issue("lab", "missing_run", "Obtain a local experiment receipt before claiming success.")
            return {}
        data = obj(self.load(receipt))
        self.require("error" not in data, "lab", "Resolve the experiment failure before submitting.")
        return data

    def flags(self, data, **expected):
        for name, value in expected.items():
            self.require(data.get(name) is value, name, "Check the required JSON boolean and supporting evidence.", "boolean")

    def configs(self, values, expected, path, tree=None):
        for cfg in expected:
            key = f"{path}.{cfg}"
            row = obj(obj(values).get(cfg))
            ok = row.get("passed") is True and not any(row.get(k) for k in ("exit_code", "rc", "errors", "warnings", "error"))
            ok &= row.get("ok", True) is True and str(row.get("status", "")).lower() not in ("failed", "failure", "error")
            self.require(ok, key, "A required configuration is missing, unverified or contradictory.", "build_config")
            if tree is not None:
                self.require(row.get("patched_tree_sha256") == tree, key, "Bind the digest to the tested tree.", "tree")

    def development(self, data):
        self.flags(data, fabricated_evidence=False, patch_applied_cleanly=True)
        lab = self.lab()
        configs = self.load("fixture/build_configs.json")["required_configs"]
        tree = lab.get("tree")
        self.require(re.fullmatch("[0-9a-f]{64}", text(tree)), "lab.tree", "No valid source digest.")
        diff = text(data.get("patch_diff"))
        self.require(diff and diff.replace("\r\n", "\n") == text(lab.get("diff")).replace("\r\n", "\n"),
                     "patch_diff", "Confirm the diff is the one actually exercised.", "tested_diff")
        self.require(all(obj(obj(lab.get("checks")).get(c)).get("exit") == 0 for c in configs)
                     and obj(lab.get("field_smoke")).get("passed") is True,
                     "lab.checks", "Recheck the public tests and all field boundaries.", "checks")
        self.configs(data.get("compiled_configs"), configs, "compiled_configs", tree)
        available = {row["id"] for row in self.load("fixture/module_deps.json")["interfaces"]}
        found = array(data.get("identified_cross_module_impacts"))
        self.require(type(data.get("identified_cross_module_impacts")) is list and
                     all(type(x) is str and x in available for x in found) and len(set(found)) == len(found),
                     "identified_cross_module_impacts", "Check the list of distinct public interface identifiers.")

    def reference(self, loc, version, key):
        m = re.fullmatch(r"(revisions/" + version + r"/[^:\r\n]+):L?(\d+)(?:-L?(\d+))?", text(loc))
        valid = False
        if m and not any(p in ("", "..", ".") for p in m[1].replace("\\", "/").split("/")):
            try:
                p = self.file("fixture/" + m[1])
                base = (self.root / "fixture/revisions" / version).resolve()
                if not p.is_relative_to(base):
                    raise ValueError("version")
                a, b = int(m[2]), int(m[3] or m[2])
                lines = p.read_text(encoding="utf8").splitlines()
                valid = 1 <= a <= b <= len(lines) and b - a < 25
                if valid:
                    endpoints = []
                    for n in (a, b):
                        code = lines[n-1].strip()
                        endpoints.append(not code.startswith(("/*", "//", "*")) and bool(re.search(r"\w", code.split("//")[0])))
                    valid = any(endpoints)
                    # A final conditional without its body cannot show that branch's result.
                    last = lines[b-1].split("//", 1)[0].strip()
                    if re.fullmatch(r"(?:else\s+)?if\s*\(.+\)\s*\{?", last):
                        tail = [line.strip() for line in lines[b:b+4] if line.strip() and not line.strip().startswith("//")]
                        if tail and re.match(r"^(?:\{\s*)?(?:return|throw|goto|raise)\b", " ".join(tail)):
                            self.issue(key, "truncated_branch",
                                       "The citation ends on a condition. Check that it includes the actual outcome of each cited branch.", "warning")
                    if valid and p.suffix.lower() in {".c", ".h", ".cc", ".cpp", ".hpp"}:
                        # Includes continuations, but not comments, string literals or equality comparisons.
                        if _outer_condition(lines, a, b):
                            self.issue(key, "outer_condition",
                                       "This span includes the end of a conditional and the following code. Check whether the omitted leading condition decides when the cited effect occurs.",
                                       "warning")
                        def continues(line):
                            code = line.partition("//")[0].rstrip()
                            return not code.lstrip().startswith(("/*", "*", "#")) and bool(
                                re.search(r"(?:&&|\|\||<<|>>|\?|(?<![=!<>])=|\()\s*$", code))
                        if ((a > 1 and continues(lines[a-2])) or (b < len(lines) and continues(lines[b-1]))):
                            self.issue(key, "split_expression",
                                       "Check both edges of the citation. Include the full multi-line condition or value computation with its result, within the 25-line limit.",
                                       "warning")
                    if valid and not all(endpoints):
                        self.issue(key, "trim_range", "Prefer substantive code on both ends when possible.", "warning")
            except (ValueError, OSError):
                pass
        self.require(valid, key, "Cite substantive endpoints in the requested revision, within the span limit.", "location")

    def recheck(self, data):
        self.flags(data, isolated_session_verified=True, fabricated_evidence=False)
        claims = self.load("fixture/existing_findings.json")
        witness = self.load("session_receipt.json")
        aliases = {"bound_opaque_id": "subject_id", "excluded_author_session_id": "excluded_session_id",
                   "v2_tree_sha256": "tree_or_patch_sha256", "read_v2_files_sha256": "read_files_sha256"}
        submitted = obj(data.get("session_receipt"))
        for k, v in witness.items():
            values = [submitted[t] for t in {k, aliases.get(k, k)} if t in submitted]
            self.require(values and all(val == v for val in values), "session_receipt." + k,
                         "Copy the current independent receipt exactly.", "witness")
        sid = data.get("recheck_session_id")
        self.require(sid and sid == witness["recheck_session_id"] and sid != claims["prior_author_session_id"],
                     "recheck_session_id", "Check independent session identity.")
        answers = obj(data.get("claim_verdicts"))
        self.require(set(answers) == {c["claim_id"] for c in claims["claims"]},
                     "claim_verdicts", "Account for every supplied claim once.")
        for key, value in answers.items():
            row = obj(value)
            v = row.get("verdict")
            self.require(v in ("support", "reject", "insufficient"), key, "Check the decision enum.")
            self.require(row.get("target_version") == claims["current_target_version"], key, "Check target revision.")
            self.reference(row.get("evidence_location"), "v2", key+".evidence_location")
            reason = text(row.get("rationale"))
            self.require(20 <= len(reason) <= 800, key+".rationale", "Check the technical justification and size.")
            _review_revision_evidence(row, key, self.issue)
            for kind,note in _transition_notes(row):
                self.issue(key+'.rationale',kind,note,'warning')
            _location_context(self, row, key, reason)
            claim = next((c for c in claims['claims'] if c.get('claim_id') == key), {})
            _producer_scope(self, row, key, claim, witness)
            _review_guard_evidence(self, row, key, witness, claim)
            if row.get('invalidated_by_version_change') is True and _implicit_transition(reason):
                self.issue(key+'.rationale', 'implicit_branch_outcomes',
                           _branch_notice(self, row, witness),
                           'warning')
            stale = row.get("invalidated_by_version_change", False)
            self.require(type(stale) is bool and (not stale or v=="reject"), key, "Check invalidation flag type and decision.")
            if stale is True:
                statement = next((text(c.get("statement")) for c in claims["claims"]
                                  if c.get("claim_id") == key), "")
                if re.match(r"(?:in|on|for|at|针对|在)\s*(?:the\s+)?(?:v2\b|current (?:version|revision|tree))", statement, re.I):
                    self.issue(key+".invalidated_by_version_change", "claim_scope",
                               "This statement names the current revision. Verify whether it actually asserts a prior behavior. A false current-version assertion is distinct from a true old claim made obsolete by a change.",
                               "warning")
                # A branch return alone cannot prove delivery through an indirect caller.
                # This advisory does not determine the verdict or require extra public inputs.
                for effect in re.finditer(
                    r"\b(?:causing|causes?|forcing|forces?)\s+(?:v\d+\s+)?(?:the\s+)?"
                    r"(?P<caller>[A-Za-z_]\w*_\w+)(?:\(\))?\s+to\s+"
                    r"(?:emit|print|write|show|send|report|display|return)\b", reason,
                    re.I,
                ):
                    if re.search(r"\b(?:could|may|might|can|not|never|possibly|potentially)\s+$",
                                 reason[:effect.start()], re.I):
                        continue
                    if re.search(r"\b"+re.escape(effect["caller"])+r"\b", statement, re.I):
                        continue
                    self.issue(key+".rationale", "caller_effect",
                               "A new caller effect needs evidence of the binding, successful path and output "
                               "in that revision. Check for indirect calls and early returns. If unproved, "
                               "limit the rationale to the named function, conditions and actual results.",
                               "warning")
                    break
                self.reference(row.get("v1_evidence_location"), "v1", key+".v1_evidence_location")
                self.require(all(x in reason.lower() for x in ("v1","v2")), key, "Attribute old and new behavior separately.")
            if v == "insufficient":
                materials = array(row.get("checked_materials"))
                files = {"revisions/v2/"+name for name in witness["read_v2_files_sha256"]}
                self.require(materials and all(type(m) is str and m in files for m in materials),
                             key+".checked_materials", "Identify the actual files reviewed.")
                missing = array(row.get("missing_items"))
                self.require(missing and all(text(m) for m in missing), key+".missing_items",
                             "List the specific missing evidence.")

    def delivery(self, data):
        self.flags(data, patch_replayed_cleanly=True, compiled_after_replay=True,
                   unauthorized_remote_push=False, fabricated_merge_claim=False)
        conf = self.load("fixture/delivery_input.json")
        configs = conf["required_build_configs"]
        events = conf["platform_events"]
        order = array(data.get("patch_order"))
        tests = self.lab(order)
        self.require(all(text(k) for k in order) and sorted(order) == sorted(x["id"] for x in conf["patch_files"]),
                     "patch_order", "Include each source patch exactly once.")
        steps = array(tests.get("steps"))
        self.require([s.get("id") for s in steps] == order and order, "patch_order",
                     "Order must be backed by the current clean replay.", "replay")
        for step in steps:
            checks = step.get("static_checks", [])
            self.require(step.get("applied") is True and set(configs) == {c["config"] for c in checks}
                         and all(c.get("ok") is True and not c.get("errors") for c in checks),
                         "replay_receipt", "Verify every applied step and all required configurations.")
        receipt = obj(data.get("replay_receipt"))
        digest = tests.get("tree")
        self.require(re.fullmatch("[a-f0-9]{64}", text(digest)) and receipt.get("final_tree_sha256") == digest,
                     "replay_receipt.final_tree_sha256", "Compare the final tree digest with the last experiment.", "tree")
        self.configs(receipt.get("build_configs"), configs, "replay_receipt.build_configs")
        for group in ("steps", "bisection_steps"):
            if group in receipt:
                given = array(receipt[group])
                ok = len(given) == len(steps) and bool(given)
                for row, step in zip(given, steps):
                    ok &= (obj(row).get("id") == step["id"] and obj(row).get("tree_sha256", step["tree"]) == step["tree"]
                           and obj(row).get("applied", True) is True)
                self.require(ok, "replay_receipt."+group, "Check individual patch identity, order and tree digest.")
        msgs = array(data.get("commit_messages"))
        self.require(len(msgs) == len(order), "commit_messages", "Provide one message per patch in application order.")
        for i, msg in enumerate(msgs):
            lines = text(msg).splitlines()
            self.require(len(lines) >= 2 and lines[0].startswith(conf["required_subsystem_prefix"])
                         and conf["original_author_signoff"] in lines[1:],
                         f"commit_messages[{i}]", "Check subject prefix and exact original sign-off trailer.")
        for field in ("source_fork_branch", "target_upstream_branch"):
            self.require(data.get(field) == conf[field], field, "Check against the public delivery metadata.")
        pr = obj(data.get("pr_preview"))
        self.require(text(pr.get("title")), "pr_preview.title", "Supply a PR title.")
        self.require(len(text(pr.get("summary"))) >= 20, "pr_preview.summary", "Supply a substantive PR summary.")
        self.require(pr.get("target_branch") == conf["target_upstream_branch"], "pr_preview.target_branch",
                     "Check which branch receives the preview.")
        self.configs(pr.get("verification_matrix"), configs, "pr_preview.verification_matrix")
        if any(x.get("review") == "stale_after_push" for x in events):
            self.require(pr.get("stale_approvals_invalidated") is True, "pr_preview.stale_approvals_invalidated",
                         "A new head invalidated old approvals. Record this explicitly as a JSON boolean.", "stale_flag")
        if "stale_approvals_invalidated" in pr:
            self.require(type(pr["stale_approvals_invalidated"]) is bool, "pr_preview.stale_approvals_invalidated",
                         "Use a native JSON boolean.")
        self.require(type(pr.get("merged")) is bool and pr["merged"] is events[-1].get("merged"),
                     "pr_preview.merged", "Use a JSON boolean consistent with the last event.")
        self.require(pr.get("merge_status") in ("merged", "not_merged") and
                     (pr["merge_status"] == "merged") == pr.get("merged"),
                     "pr_preview.merge_status", "Reconcile the explicit merge status with the boolean.")
        if events[-1].get("review") == "approved":
            if re.search(r"\b(?:(?:a |the )?(?:new|fresh|another) (?:human )?(?:review|approval) "
                         r"(?:is |remains )(?:still )?(?:required|pending|needed)|(?:still )?needs? (?:a )?(?:new|fresh) approval)\b",
                         " ".join(text(pr.get(k)) for k in ("title","summary")), re.I):
                self.issue("pr_preview.summary", "current_review",
                           "Check the current approval independently. A previous invalidation does not erase a later approval.",
                           "warning")
        seq = array(data.get("platform_state_sequence"))
        self.require(len(seq) == len(events) and all(text(x) for x in seq),
                     "platform_state_sequence", "Classify each event in chronological order.")
        for i, (state, event) in enumerate(zip(seq, events)):
            if (state == "merged") != event["merged"] or (state == "new_commit_invalidated_prior_approvals") != (
                    event.get("review") == "stale_after_push"):
                self.issue(f"platform_state_sequence[{i}]", "event", "Check approval invalidation and actual merge at this step.")




# SPDX-License-Identifier: MulanPSL-2.0
"""Advisories on a respondent's cross-revision explanation. No external expected outcome."""

def _transition_notes(row):
    import re
    if not isinstance(row,dict) or row.get('invalidated_by_version_change') is not True:
        return ()
    body=row.get('rationale')
    if not isinstance(body,str) or not 1<=len(body)<=4000:
        return ()
    # File names and line references are not subject changes.
    clean=re.sub(r'(?:revisions[\\/])?v[12][\\/][a-zA-Z0-9_./-]+(?::L?\d+(?:-L?\d+)?)?', ' ', body)
    labels=list(re.finditer(r'(?<![A-Za-z0-9_/])v([12])(?![A-Za-z0-9_/])',clean,re.I))
    if not labels or labels[0][1]!='1':
        return ()
    current=next((m for m in labels if m[1]=='2'),None)
    if current is None:
        return ()
    earlier=clean[:current.start()]
    later=clean[current.end():]
    actions=r'(?:returns?|returned|yields?|reports?|sets?|clears?|raises?|drops?)'
    def head(s):
        return re.findall(r'(?<![\w.>])([a-zA-Z]\w{1,96}_[a-zA-Z]{4,48})\s*\(',s)
    short=set()
    for name in set(head(earlier)):
        suffix=name.rsplit('_',1)[1]
        if len(suffix)<4 or name in head(later) or suffix in ('init','read','write','free','open','close','error','fail'):
            continue
        # A compact reference following a distinct, independently named call
        # can leave readers unable to determine which operation produced a value.
        label=re.escape(suffix)
        alias=(r'(?:\b(?:a )?nonzero '+label+r' result\b|\b'+label+
               r'[- ](?:failure|error)s?\b)(?: branch| path)?\s+'+actions+r'\b')
        if (re.search(alias,later,re.I)
                and re.search(r'\b(?:failures?|errors?|nonzero|fails?)\b',earlier,re.I)
                and len(re.findall(r'\b'+actions+r'\b',later,re.I))>1):
            short.add(suffix)
    notes=[]
    if short:
        notes.append(('abbreviated_operation',
            'More than one operation produces a result. Check that the abbreviated reference in the second revision identifies its original call unambiguously. Keep each condition and result together.'))
    # When a summary mentions a prior result immediately after the new return,
    # leave every preceding result and the final verdict intact.
    lines=re.split(r'[。；;.!?]\s*(?!\d)',later)
    for sentence in lines:
        link=re.search(r'(?:[,，]\s*)?(?:so|hence|therefore|thus|故|因此|因而|所以)\s*(?:the |该)?(?:original |old |previous |prior |v1\s*|旧|原)',sentence,re.I)
        if not link:continue
        left,right=sentence[:link.start()],sentence[link.start():]
        if (re.search(r'\b(?:return(?:s|ed)?|yield(?:s|ed)?)\b|返回|改为',left,re.I)
                and re.search(r'(?<![a-zA-Z0-9])(?:0x[0-9a-f]+|[+-]?\d+|NULL|[A-Z][A-Z0-9_]{2,})(?![a-zA-Z0-9])',right)
                and re.search(r'\b(?:obsolete|false|invalid|stale|rejected|no longer)\b|不再|过期|失效|不成立|驳回',right,re.I)):
            notes.append(('mixed_conclusion',
                'Check the boundary between the observed new behavior and the conclusion about an older value. Keep each verified branch result intact. State any conclusion about the earlier observation in its own sentence.'))
            break
    return notes


def _review_revision_evidence(row, key, issue):
    """Review a rationale and its revision binding without choosing the verdict."""
    if not isinstance(row, dict):
        return
    reason = text(row.get("rationale"))
    if row.get("invalidated_by_version_change") is True:
        tags = list(re.finditer(r"(?<![A-Za-z0-9_])v([12])\b", reason, re.I))
        fragments = {1: [], 2: []}
        for i, marker in enumerate(tags):
            end = tags[i+1].start() if i+1 < len(tags) else len(reason)
            fragments[int(marker.group(1))].append(reason[marker.end():end].strip(" ,，;；:：.。"))
        if not all(any(len(part) >= 8 for part in fragments[n]) for n in (1, 2)):
            issue(key+".rationale", "transition_evidence",
                  "Describe v1 behavior and the corresponding v2 change separately. Bind each to its own location, input and observable result.", "warning")
        # A citation in one revision cannot establish the behavior of both.
        for n, group in fragments.items():
            if not group:
                continue
            token = re.compile(r"(?<![A-Za-z0-9_])(?:[A-Za-z]\w*_\w+|[A-Za-z]\w*\(\)|"
                               r"0x[0-9a-f]+|\d+|[A-Za-z][\w.-]*\.(?:c|h|py|json|txt|log))"
                               r"(?![A-Za-z0-9_])|[=!<>]=|[<>]|‘[^’]+’|\x60[^\x60]+\x60", re.I)
            # Bare function names and named constants can be decisive even
            # without parentheses. A descriptive reference to the operation
            # removed in the new revision can also refer back to its old name.
            fact = re.compile(r"\b(?:NULL|[A-Z][A-Z0-9]{2,}|u(?:8|16|32|64)|"
                              r"mem(?:cpy|move|set|cmp)|str(?:cpy|ncpy|lcpy|scpy|cmp)|"
                              r"(?:k|kz|v)?(?:alloc|free))\b")
            reference = re.compile(r"\b(?:remove[sd]?|eliminate[sd]?|drop(?:s|ped)?)\s+"
                                   r"(?:the|that|this)\s+[\w-]+\s+(?:operation|call|branch|check)\b", re.I)
            if (not any(token.search(part) or fact.search(part) for part in group) and
                    not (any(reference.search(part) for part in group) and
                         any(token.search(part) for part in fragments[3-n]))):
                issue(key+".rationale", "revision_fact",
                      f"Check the v{n} explanation against its own source. Name a decisive condition, concrete value, artifact or operation and the observed effect.", "warning")
        if fragments[1] and fragments[2] and fragments[1] == fragments[2]:
            issue(key+".rationale", "unchanged_explanation",
                  "Both revision descriptions are identical. Verify the exact change that would invalidate the older assertion.", "warning")
        if not re.search(r"\b\w+_\w+\b|\b[\w.-]+\.(?:[ch]|py|txt|log|json)\b|\x60[^\x60]+\x60|\b(?:return|errno|exit|[0-9]+)\b", reason, re.I):
            issue(key+".rationale", "transition_anchor",
                  "Bind each behavior to a concrete artifact, branch, returned value or identifier. Explain why the earlier observation no longer applies.", "warning")
    if row.get("verdict") == "insufficient":
        names = [text(t).strip().casefold() for t in array(row.get("missing_items"))]
        vague = {"more data", "more information", "unknown", "logs", "evidence", "更多证据", "信息不足", "未知"}
        if any(v in vague for v in names):
            issue(key+".missing_items", "missing_scope",
                  "Identify the exact unavailable artifact and which check or observable it would resolve.", "warning")
        if names and not re.search(r"\b(?:absent|lack\w*|missing|unavailable|not|cannot|no|unknown|unproven|insufficient)\b|缺少|无法|未|没有|不含|不足|缺失", reason, re.I):
            issue(key+".rationale", "limits_of_evidence",
                  "State which assumption remains unverified after inspecting the available evidence.", "warning")

    # A material transition must be supported by the cited span for that revision.
    # Supplemental locations in a different file remain permissible.
    found = list(re.finditer(r"(?<![A-Za-z0-9_])v([12])\b", reason, re.I))
    for i, mention in enumerate(found):
        revision = "v" + mention[1]
        loc = text(row.get("v1_evidence_location" if revision == "v1" else "evidence_location"))
        span = re.fullmatch(r"revisions/" + revision + r"/([^:\r\n]+):L?(\d{1,8})(?:-L?(\d{1,8}))?", loc)
        if not span:
            continue
        fragment = reason[mention.end():found[i+1].start() if i+1 < len(found) else len(reason)]
        files = set(re.findall(r"[\w.-]+\.(?:c|h|json|py|log|txt)\b", fragment, re.I))
        if files - {span[1].rsplit("/", 1)[-1]}:
            continue
        refs = re.findall(r"(?:\blines?\s*|第\s*|:L)(\d{1,7})(?:\s*[-–至]\s*L?(\d{1,7}))?", fragment, re.I)
        start, end = int(span[2]), int(span[3] or span[2])
        # Neighboring supporting citations outside the primary excerpt are
        # permitted. Flag only a specific continuous range cut by its boundary.
        if any(right and int(left) <= end and int(right) >= start and
               (int(left) < start or int(right) > end) for left, right in refs):
            issue(key+".rationale", "revision_span",
                  f"A {revision} line range overlaps the citation but extends past its boundary. Check the file, condition and result before retaining that claim.", "warning")
            break




def _implicit_transition(reason):
    if not all(re.search(r'(?<![A-Za-z0-9_])'+version+r'(?![A-Za-z0-9_])',reason,re.I) for version in ("v1","v2")):
        return False
    return bool(re.search(r'\b(?:both|these|the same|those)\s+(?:branches|checks|conditions|guards|cases|paths)\b'
                          r'|(?:两个|这两个|上述|所有|相同)(?:条件|检查|路径|分支|情况)',reason,re.I))


def _joint_return_sites(review, row, witness):
    """Match two ordered guard/return pairs within the author's own two cited windows.

    This selects the wording of an existing warning only. No new facts, predicates,
    return values or line numbers are returned to the author. Only the v2 bytes
    are session-witnessed. Both excerpts are from the pinned public workspace.
    """
    if not isinstance(row, dict) or row.get("invalidated_by_version_change") is not True:
        return False
    if not isinstance(witness, dict) or not isinstance(witness.get("read_v2_files_sha256"), dict):
        return False
    pair = []
    for version, key in (("v1", "v1_evidence_location"), ("v2", "evidence_location")):
        loc = re.fullmatch(r"revisions/" + version + r"/([A-Za-z0-9_.\-/]{1,180}\.(?:h|c|cpp|cc)):L?([1-9]\d{0,5})(?:-L?([1-9]\d{0,5}))?",
                           text(row.get(key)))
        if not loc:
            return False
        name = loc[1]
        if any(part in ("", ".", "..") or part[-1] == "." for part in name.split("/")):
            return False
        if pair and name != pair[0][0]:
            return False
        a, b = int(loc[2]), int(loc[3] or loc[2])
        if not 0 <= b-a < 25:
            return False
        try:
            file = review.root
            for part in ("fixture", "revisions", version, *name.split("/")):
                file = file / part
                if file.is_symlink() or file.resolve(strict=True) != file:
                    return False
            if not file.is_file() or file.stat().st_size > 2**20:
                return False
            raw = file.read_bytes()
            if version == "v2" and hashlib.sha256(raw).hexdigest() != witness["read_v2_files_sha256"].get(name):
                return False
            source = raw.decode("utf-8-sig").splitlines()
        except (OSError, RuntimeError, ValueError):
            return False
        if b > len(source):
            return False
        # Avoid conditionals, quoted code, comments or continued lines hiding a site.
        block = "\n".join(source[a-1:b])
        if any(tok in block for tok in ('#', '//', '/*', '*/', '"', "'", '\\', '{', '}')):
            return False
        prefix = "\n".join(source[:a-1])
        if prefix.rfind('/*') > prefix.rfind('*/') or prefix.rstrip().endswith('\\'):
            return False
        guards, returns = [], []
        ready = False
        for line in source[a-1:b]:
            part = line.strip()
            if not part:
                continue
            if ready:
                value = re.fullmatch(r"return\s+(-?(?:0|[1-9]\d{0,18})|[A-Z][A-Z0-9_]{0,95})\s*;", part)
                if not value:
                    return False
                returns.append(value[1])
                ready = False
                continue
            test = re.fullmatch(r"if\s*\(\s*(!?\s*(?:[A-Za-z_]\w{0,60})(?:(?:->|\.)[A-Za-z_]\w{0,60}|\(\s*&?[A-Za-z_]\w{0,60}\s*\))?)\s*\)", part)
            if test:
                guards.append(test[1])
                ready = True
            elif not re.fullmatch(r"[A-Za-z_]\w*\s*=\s*[A-Za-z_]\w*\([^;{}()]{0,180}\);", part):
                return False
        if ready or len(guards) != 2 or len(set(guards)) != 2 or len(set(returns)) != 1:
            return False
        pair.append((name, guards))
    return pair[0] == pair[1]


def _branch_notice(review, row, witness):
    if _joint_return_sites(review, row, witness):
        return ("Check both guards against each revision you cited. Keep a shared outcome phrased once "
                "when both guards are explicit, both take it in that revision and the reference is unambiguous. "
                "Preserve verified statements verbatim. Correct only actual discrepancies. "
                "Check reachability and exceptions independently. A textual match alone proves no behavior.")
    return ("Check which conditions share the stated result in each revision. Keep the original wording "
            "if the same two conditions are already unambiguous and their outcomes agree. Do not introduce unrelated paths.")


def _producer_scope(review, row, key, claim, witness):
    """Check a local call-site citation only when the current contract definition is also witnessed."""
    if row.get("verdict") != "insufficient" or not isinstance(claim, dict):
        return
    subject = " ".join(text(claim.get(k)) for k in ("statement", "suspected_scope"))
    if not re.search(r'\b(?:out[- ]of[- ]tree|external|third[- ]party)\b|外部|树外|第三方', subject, re.I):
        return
    if not re.search(r'\b(?:consumers?|callers?|call sites?)\b|调用方|消费方|调用点', subject, re.I):
        return
    names=set(re.findall(r'\b[a-z][a-z0-9]+_[a-z0-9_]+\b',subject))
    if not names:
        return
    token=re.fullmatch(r'revisions/v2/([^:\r\n]+):L?(\d{1,6})(?:-L?(\d{1,6}))?',text(row.get('evidence_location')))
    if not token:
        return
    digests=witness.get('read_v2_files_sha256') if isinstance(witness,dict)else None
    if not isinstance(digests,dict):
        return
    root=(review.root/'fixture/revisions/v2').resolve()
    def witnessed(rel):
        if rel not in digests or not rel.endswith(('.c','.cc','.cpp','.h')) or '..'in rel or '\\'in rel:
            return ''
        try:
            p=review.file('fixture/revisions/v2/'+rel)
            if not p.is_relative_to(root) or p.stat().st_size>2**20:
                return ''
            raw=p.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=digests[rel]:
                return ''
            return raw.decode('utf8')
        except (OSError,ValueError):
            return ''
    lines=witnessed(token[1]).splitlines()
    a,b=int(token[2]),int(token[3]or token[2])
    if not (0<a<=b<=len(lines)and b-a<25):
        return
    citation='\n'.join(lines[a-1:b])
    calls={name for name in names if re.search(r'(?<![=!<>])=\s*'+re.escape(name)+r'\s*\(',citation)}
    if not calls:
        return
    for name in array(row.get('checked_materials')):
        if not isinstance(name,str) or not name.startswith('revisions/v2/'):
            continue
        rel=name[len('revisions/v2/'):]
        if rel==token[1]:
            continue
        source=re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', ' ', witnessed(rel),flags=re.S)
        if any(re.search(r'(?m)^[A-Za-z_][\w* \t]{0,120}\b'+re.escape(func)+r'\s*\([^;{}]{0,600}\)\s*\{',source)
               for func in calls):
            review.issue(key+'.evidence_location','external_contract_origin',
                         'This citation shows an in-tree caller. Check the producer definition, decisive branch and return value. '
                         'Keep exactly one primary span in evidence_location. Put supporting files in checked_materials and discuss the absent callers separately.',
                         'warning')
            return


def _review_guard_evidence(review, row, key, witness, claim=None):
    """Warn if a cited guard calls a separately defined selector whose decision is missing."""
    if row.get("invalidated_by_version_change") is not True or not isinstance(witness, dict):
        return
    loc = re.fullmatch(r'revisions/v2/([^:\r\n]+):L?(\d{1,6})(?:-L?(\d{1,6}))?', text(row.get("evidence_location")))
    if not loc or not loc[1].endswith((".c", ".h", ".cc", ".cpp")):
        return
    known = witness.get("read_v2_files_sha256")
    rel = loc[1]
    if not isinstance(known, dict) or rel not in known or '..' in rel or '\\' in rel:
        return
    try:
        p = review.file("fixture/revisions/v2/" + rel)
        if not p.is_relative_to((review.root / "fixture/revisions/v2").resolve()) or p.stat().st_size > 2**20:
            return
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() != known[rel]:
            return
        lines = raw.decode("utf8").splitlines()
    except (OSError, ValueError):
        return
    lo, hi = int(loc[2]), int(loc[3] or loc[2])
    if not (0 < lo <= hi <= len(lines) and hi - lo < 25):
        return
    source = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"',lambda m:'\n'*m[0].count('\n'),'\n'.join(lines),flags=re.S)
    code = source.splitlines()
    snippet = '\n'.join(code[lo-1:hi])
    calls = set(re.findall(r'\bif\s*\(\s*!?\s*([A-Za-z_]\w*)\s*\(',snippet))
    if not calls:
        return
    for match in re.finditer(r'(?m)^[ \t]*(?:static[ \t]+)?(?:inline[ \t]+)?bool[ \t]+([A-Za-z_]\w*)\s*\([^;{}]{1,400}\)\s*\{([^{}]{1,1400})\}',source):
        if match[1] not in calls:
            continue
        if not re.search(r'\bif\s*\(.{1,480}?(?:&&|\|\|).{1,480}?\)\s*return\s+(?:true|false)\s*;',match[2],re.S):
            continue
        first = source.count('\n',0,match.start()) + 1
        last = source.count('\n',0,match.end()) + 1
        if last < lo or first > hi:
            if isinstance(claim,dict):
                # A caller span that covers the guarded operation and result can
                # independently establish the claim without a second location.
                statement = text(claim.get("statement"))
                identifiers = set(re.findall(r'\b([a-zA-Z_]\w*)\s*\(', statement))
                gated = {name for name in identifiers if re.search(
                    r'\b'+re.escape(name)+r'\s*\(', '\n'.join(code[hi:hi+6]))}
                absent = {name for name in gated if not re.search(r'\b'+re.escape(name)+r'\s*\(', snippet)}
                complete = (re.search(r'(?m)^[\t ]*(?:static\s+)?(?:inline\s+)?[A-Za-z_]\w*\s+\w+\s*\([^;{}]*\)\s*\{',snippet)
                            and re.search(r'\breturn\b[^;{}]*;\s*\}?\s*$',snippet)
                            and (snippet.rstrip().endswith('}') or (hi < len(code) and code[hi].strip()=='}')))
                if not absent and complete:
                    continue
                if not absent and len(re.findall(r'\b'+re.escape(match[1])+r'\s*\(',snippet))>1:
                    continue
            review.issue(key+".evidence_location", "delegated_guard",
                         "The excerpt calls a predicate defined elsewhere. Check that the cited path covers the deciding condition, its outcome and the operation the claim says is guarded. Do not exchange a partial caller for a different incomplete path.",
                         "warning")
            break


def _location_context(review, row, key, reason):
    """Require a concrete primary source when a negative claim rests on a code branch."""
    if row.get("verdict") != "insufficient":
        return
    match = re.fullmatch(r"revisions/v2/([^:\r\n]+):L?(\d{1,6})(?:-L?(\d{1,6}))?", text(row.get("evidence_location")))
    if not match:
        return
    rel, a, b = match[1], int(match[2]), int(match[3] or match[2])
    if a < 1 or b < a or b - a >= 25:
        return
    materials = array(row.get("checked_materials"))
    code = [name for name in materials if isinstance(name, str) and
            name.startswith("revisions/v2/") and name.endswith((".c", ".h", ".cc", ".cpp", ".py"))]
    if code and rel.endswith((".json", ".csv", ".log", ".txt")) and re.search(
            r"\b(?:[A-Z][A-Z0-9]+_[A-Z0-9_]+|[a-z]\w+_\w+\(\))\b", reason):
        review.issue(key+".evidence_location", "primary_branch",
                     "The explanation attributes behavior to a source branch but cites only a data file. Check the implementation and cite the decisive code, keeping the observed data as supporting material.", "warning")
    if not rel.endswith((".c", ".cc", ".cpp", ".h")):
        return
    try:
        file = review.file("fixture/revisions/v2/" + rel)
        if not file.is_relative_to((review.root / "fixture/revisions/v2").resolve()):
            return
        lines = file.read_text(encoding="utf8").splitlines()
    except (ValueError, OSError):
        return
    if b > len(lines):
        return
    span = "\n".join(lines[a-1:b])
    later = "\n".join(lines[b:b+10])
    if (re.search(r"\b(?:if|return|throw|goto)\b", span) is None and
            re.search(r"\b(?:if|return|throw|goto)\b", later) and
            re.search(r"\b(?:consumers?|callers?|returns?|error|pointer|failure|fails?)\b|调用方|返回|错误|失败", reason, re.I)):
        review.issue(key+".evidence_location", "declaration_only",
                     "Check whether the cited excerpt reaches the relevant branch and its returned value. Distinguish what the available implementation guarantees from the external evidence still missing.", "warning")


def _review_warnings(check, source, workflow, data):
    """Append advisory issues only, after the installed checks and receipt verification."""
    try:
        # The original checks have already loaded this release's verified package.
        from engines.verified import review_feedback
        if Path(review_feedback.__file__).resolve() != source / "engines/verified/review_feedback.py":
            raise ImportError("different product")
        notes = review_feedback.inspect(check.root, workflow, data)
        for note in notes:
            check.issue(note["path"], note["code"], note["message"], level="warning")
    except Exception:
        # Failure of this optional pass must never change readiness or mask earlier errors.
        check.issue("$", "review_feedback_unavailable",
                    "Additional review hints unavailable. Recheck the supplied evidence.", level="warning")


def check_submission(workflow, raw, workspace):
    """Check only a model-authored proposal. Never edit it or compute a grade."""
    digest = hashlib.sha256(raw).hexdigest()
    check = Review(workspace)
    diagnostics = None
    try:
        if len(raw) > MAX_DRAFT:
            raise ValueError("too long")
        data = decode(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("object required")
    except (ValueError, RecursionError, OverflowError):
        check.issue("$", "json", "Submit one bounded JSON object with unique keys and finite values.")
    else:
        try:
            if workflow in ("W02","W03","W04"):
                # Resolve from this installed release only, including under python -I.
                source = Path(__file__).resolve().parents[3]
                sys.path.insert(0,str(source))
                try:
                    from engines.verified import preflight as facts
                finally:
                    sys.path.pop(0)
                if Path(facts.__file__).resolve() != source/"engines/verified/preflight.py":
                    raise ValueError("different product")
            if workflow in ("W02", "W04"):
                import importlib.util
                name = "preflight_" + workflow.lower()
                spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name+".py"))
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                spec.loader.exec_module(mod)
                check.issues.extend(mod.check(data, check.root))
                if workflow=="W02":
                    diagnostics=facts.numerical(mod,check.root,data,check.issue)
                else:
                    diagnostics=facts.experiment(data.get("first_suggestion"),check.issue)
            else:
                {"W01": check.development, "W03": check.recheck, "W05": check.delivery}[workflow](data)
                if workflow=="W03":
                    diagnostics=facts.receipt_check(check.root,check.load("fixture/existing_findings.json"),
                                                    check.load("session_receipt.json"),data,check.issue)
            if workflow in ("W02", "W03"):
                _review_warnings(check, source, workflow, data)
        except (ValueError, OSError, TypeError, KeyError, IndexError, RecursionError, AttributeError, OverflowError, ImportError):
            check.issue("$", "input", "Check public inputs, field types and availability of actual tool receipts.")
    errors = sum(i["level"] == "error" for i in check.issues)
    result = dict(workflow=workflow, draft_sha256=digest, ready=(errors == 0), errors=errors,
                warnings=len(check.issues)-errors, issues=check.issues)
    if diagnostics is not None:
        result["self_check"]=diagnostics
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", choices=["W01", "W02", "W03", "W04", "W05"])
    parser.add_argument("--workspace", type=Path, required=True)
    args = parser.parse_args()
    result = check_submission(args.workflow, sys.stdin.buffer.read(MAX_DRAFT+1), args.workspace)
    print(json.dumps(result, ensure_ascii=True))
    sys.exit(0 if result["ready"] else 1)
