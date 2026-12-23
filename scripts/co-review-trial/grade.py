"""Grade one enrolled review's base and swap packets off the user's path.

co-review-trial.py loads this file by path (its directory has a hyphen) and
calls run_grading() from its `grade` subcommand; that module's docstring holds
the grading dir's `grade.json` layout, the row layout and the stdout line. The
design is dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md, "The live
review and blinded grading"; the issue is #1761.

## One grading

1. Wait until every enrolled pair's launch run is over (`launch.json` status
   "done", or both `.done` files), bounded by the protocol's shared deadline
   plus WAIT_MARGIN_S from the start of the grading. A child still not
   terminal then counts as missing.
2. The grading deadline (deadlines.grading_deadline_seconds) starts there.
3. Packets: the base packet is the live packet with each enrolled label's
   findings rebuilt from that pair's `diff.out`; one swap packet per enrolled
   reviewer replaces just that label's findings with its `repo.out`. Both go
   through arm_section(), so an arm's raw text reaches the grader in one form.
   A reviewer whose repo child did not end `ran` (its `.done`), or left no
   `.out`, gets no swap run, only a `no-input` row.
   A reviewer whose diff child failed gave the live review nothing, so the
   live packet has no section for it (`"live": false` in grade.json). Its
   label is the next one after the live packet's, and only its own swap
   packet carries it, as the last section, holding its `repo.out`. No packet
   says that a review is missing: there is no empty section, and the labels
   run on without a gap. The base packet is left out when no enrolled label is
   in it, since it would then grade nothing of the trial.
   A label the live packet does carry, whose diff child did not end `ran` or
   left no `.out`, keeps its live findings in every packet, so the base packet
   stays the live packet. Every row of the grading names both kinds of label
   in `diff_no_output`.
4. The grading record: T/gradings/<grading_id>/manifest.json, then each
   dispatched packet's bytes under packets/, before any grader starts, so a
   grading that dies mid-dispatch can still be recovered. A failure to write
   it is a note, not a reason to skip the grading.
5. The grader export: co-review-snapshot.py `export --purpose grader` of the
   capture, under the base policy, leased to this process and released in a
   `finally`. A cancel, or the grading deadline, reached before this step
   builds no export: every dispatched run is `missing` with that reason.
6. Dispatch: the packets are shuffled with random.Random(seed), seed from
   secrets.randbits(64), and every grader is started at once in its own
   session, its packet on stdin, its cwd the export. At the deadline every
   unfinished grader's group is killed and its run is `missing`. SIGTERM,
   SIGINT or SIGHUP do the same with reason `cancelled (<signal>)`.
7. Each finished grader's output is validated (`graded`, else `invalid`).
   A reply that arrived and is not valid gets one correction, as the live
   review does (SKILL.md's "ask the reconciler to correct its output"): the
   same model is sent the same packet, its rejected reply and the validator's
   message (correction_packet()), inside the same grading deadline, and that
   answer decides the run. A grader that failed, reported an error, answered
   nothing, or was stopped gets none, and no run gets two. The packet kind
   never matters. The row says so in `correction` and keeps the first
   reply's `rejected_reason`; with a run_dir the reply itself is in
   `<run_dir>/grader-<dispatch_index>.rejected.json` ({"reason", "reply"}, the
   reply's first REPLY_BYTES), named by `rejected_reply`. Both calls count in
   the attempt's usage.
   With a run_dir, a run that did not grade leaves the last
   STDERR_TAIL_BYTES of its grader's stderr in
   `<run_dir>/grader-<dispatch_index>.stderr`, named by its row's
   `stderr_tail`, and the first REPLY_BYTES of the grader's reply
   (grader_reply()) in `grader-<dispatch_index>.reply`, named by `reply`;
   the rows file never holds either text.
8. The appendix (when run_dir is given): each reviewer's swap `high`
   verdicts naming its label are matched against the live report
   (`live-findings.json`) plus the base run's verdicts naming that label;
   the survivors are matched across reviewers and merged, one entry per
   finding with every reviewer that raised it. Matching is a same-file
   prefilter, then one recorded matcher call per comparison that has any
   candidate, all inside the grading deadline; a cancel or the deadline
   kills a running matcher call. Any skip or failure skips the whole
   appendix. `appendix.json` is written to run_dir on every path, and the
   appendix rows record what it delivered. It names every enrolled reviewer
   whose swap did not grade (`ungraded`), so an appendix with nothing to show
   is told from one that never looked.
9. Every row of the grading, appendix rows included, is appended under one
   lock, each stamped with this attempt's grading usage (attempt_usage()).
   The rows file is only ever appended to: nothing here reads it, or
   anything else under $HOME/.claude/co-review/.
10. When every dispatched run graded (exit 0), the packets are deleted, and
   the capture too unless another grading's manifest names it.

recover_grading() is the same path from step 4's record: the stored packet
bytes, the original grading_id and seed, a fresh grader export, the same one
correction, no child wait, no appendix, no run_dir to keep a reply in, and
rows marked `recovered`. accounting.py decides what to
recover.

The packet carries the diff and each source's findings under its neutral
label, nothing else: no arm, command, export path, read log, timing or
identity. The grader's instructions come from agents/co-review-reconciler.md
at the installed plugin version and travel in the system prompt, not the
packet.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import random
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Pattern, Tuple

_VERDICTS_SPEC = importlib.util.spec_from_file_location(
    "co_review_verdicts", Path(__file__).resolve().parents[1] / "co_review_verdicts.py"
)
assert _VERDICTS_SPEC is not None and _VERDICTS_SPEC.loader is not None
_verdicts = importlib.util.module_from_spec(_VERDICTS_SPEC)
_VERDICTS_SPEC.loader.exec_module(_verdicts)

WAIT_MARGIN_S = 60.0
POLL_S = 0.05
REASON_MAX = 200
STDERR_TAIL_BYTES = 8192
REPLY_BYTES = 65536
CANCEL_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
RECONCILER = Path("agents") / "co-review-reconciler.md"
INSTRUCTION_SECTIONS = ("## What you return", "## How to judge")
WORKDIR_LINE = (
    "Check each premise with file tools in the current working directory. "
    "This grader has no command tool. Use static, hypothesis, or contradicted "
    "evidence only. Reproduced evidence is invalid in trial grades."
)
OUTPUT_LINE = "Return that JSON array as the `verdicts` field of the structured output."
TRIAL_EVIDENCE = ("static", "hypothesis", "contradicted")
SNAPSHOT = Path(__file__).resolve().parents[1] / "co-review-snapshot.py"
CLASSIFY = Path(__file__).resolve().parents[1] / "coreview_classify.py"
MATCHER_PROMPT = Path(__file__).resolve().parent / "matcher-prompt.md"
VERSION_RE = re.compile(r"\d+(?:\.\d+)+\S*")
VERSION_TIMEOUT_S = 15
LIVE_FINDINGS = "live-findings.json"
MATCHER_LOG = "matcher.jsonl"
APPENDIX = "appendix.json"
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
# The matcher's answer, enforced by `claude -p --json-schema`.
MATCHER_SCHEMA = {
    "type": "object",
    "properties": {
        "pairs": {
            "type": "array",
            "items": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 2,
                "maxItems": 2,
            },
        }
    },
    "required": ["pairs"],
    "additionalProperties": False,
}
_STRING = {"type": "string"}
# The grader's answer, enforced the same way. Only the shape: which verdicts,
# labels and evidence count, and their citations, is validate_verdicts()'s.
GRADER_SCHEMA = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": ["string", "null"]},
                    "line": {"type": ["integer", "null"]},
                    "issue": _STRING,
                    "sources": {"type": "array", "items": _STRING},
                    "verdict": _STRING,
                    "evidence": _STRING,
                    "recommended_fix": _STRING,
                    "rationale": _STRING,
                },
                "required": [
                    "file",
                    "line",
                    "issue",
                    "sources",
                    "verdict",
                    "evidence",
                    "recommended_fix",
                    "rationale",
                ],
            },
        }
    },
    "required": ["verdicts"],
    "additionalProperties": False,
}


class GradeError(Exception):
    """Bad input or setup; the caller exits 2."""


# --- input -------------------------------------------------------------------


@dataclass
class Enrolled:
    reviewer: str
    label: str
    pair_key: Dict[str, str]
    launch_dir: Path
    # Whether the live packet has a section under `label`.
    live: bool = True


@dataclass
class GradeInput:
    trial_version: str
    run_id: str
    host: str
    capture: str
    diff: str
    sources: List[Dict[str, str]]
    enrolled: List[Enrolled]
    # The model that produced the live verdicts, None when unknown. It goes on
    # the rows and in the manifest, never into a packet.
    reconciler_model: Optional[str] = None


def _text(obj: Dict[str, Any], key: str, where: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str):
        raise GradeError(f"{where}: {key} must be a string")
    return value


def parse_input(
    data: Any,
    proto: Dict[str, Any],
    capture_re: Pattern[str],
    check_pair_key: Callable[..., Any],
) -> GradeInput:
    """grade.json, checked strictly. `check_pair_key(**pk)` raises on a bad
    key (the store's make_pair_key)."""
    if not isinstance(data, dict):
        raise GradeError("grade.json: expected a JSON object")
    if data.get("trial_version") != proto["trial_version"]:
        raise GradeError(f"grade.json: not from {proto['trial_version']}")
    run_id = _text(data, "run_id", "grade.json")
    host = _text(data, "host", "grade.json")
    capture = _text(data, "capture", "grade.json")
    if not capture_re.match(capture):
        raise GradeError("grade.json: capture must be a capture id")
    # Absent from a grade.json written before `submit` recorded it.
    reconciler = data.get("reconciler", {})
    if not isinstance(reconciler, dict) or not all(
        reconciler.get(k) is None or _model_name(reconciler[k])
        for k in ("planned", "actual")
    ):
        raise GradeError(
            "grade.json: reconciler must be an object whose planned and actual"
            " are each a model name or null"
        )
    live = data.get("live")
    if not isinstance(live, dict):
        raise GradeError("grade.json: live must be an object")
    diff = _text(live, "diff", "grade.json live")
    raw_sources = live.get("sources")
    if not isinstance(raw_sources, list):
        raise GradeError("grade.json: live.sources must be a list")
    sources: List[Dict[str, str]] = []
    for i, src in enumerate(raw_sources):
        if not isinstance(src, dict):
            raise GradeError(f"grade.json: live.sources[{i}] must be an object")
        label = _text(src, "label", f"grade.json live.sources[{i}]")
        findings = _text(src, "findings", f"grade.json live.sources[{i}]")
        if not label.strip() or "\n" in label:
            raise GradeError(f"grade.json: live.sources[{i}] has an unusable label")
        if any(s["label"] == label for s in sources):
            raise GradeError(f"grade.json: duplicate label {label!r}")
        sources.append({"label": label, "findings": findings})
    raw_enrolled = data.get("enrolled")
    if not isinstance(raw_enrolled, list) or not raw_enrolled:
        raise GradeError("grade.json: enrolled must be a non-empty list")
    labels = {s["label"] for s in sources}
    enrolled: List[Enrolled] = []
    for i, ent in enumerate(raw_enrolled):
        where = f"grade.json enrolled[{i}]"
        if not isinstance(ent, dict):
            raise GradeError(f"{where}: must be an object")
        reviewer = _text(ent, "reviewer", where)
        label = _text(ent, "label", where)
        if reviewer not in proto["reviewers"]:
            raise GradeError(f"{where}: reviewer {reviewer!r} is not enrolled")
        # Absent from a grade.json written before a failed diff child's
        # reviewer was graded: every label was a live one.
        live_label = ent.get("live", True)
        if type(live_label) is not bool:
            raise GradeError(f"{where}: live must be a boolean")
        if live_label and label not in labels:
            raise GradeError(f"{where}: label {label!r} is not a live label")
        if not live_label and (label in labels or not _verdicts.LABEL.fullmatch(label)):
            raise GradeError(f"{where}: label {label!r} is not a new neutral label")
        if any(e.reviewer == reviewer for e in enrolled):
            raise GradeError(f"{where}: duplicate reviewer {reviewer!r}")
        # Two labels outside the live packet may be one: no packet has both.
        if live_label and any(e.label == label for e in enrolled):
            raise GradeError(f"{where}: duplicate label {label!r}")
        pk = ent.get("pair_key")
        fields = ("trial_version", "host", "run_id", "reviewer")
        if not isinstance(pk, dict) or set(pk) != set(fields):
            raise GradeError(f"{where}: pair_key needs exactly {', '.join(fields)}")
        try:
            check_pair_key(**pk)
        except Exception as exc:
            raise GradeError(f"{where}: {exc}")
        if (pk["trial_version"], pk["host"], pk["run_id"], pk["reviewer"]) != (
            proto["trial_version"],
            host,
            run_id,
            reviewer,
        ):
            raise GradeError(f"{where}: pair_key is not this review's {reviewer}")
        launch = ent.get("launch_dir")
        if not isinstance(launch, str) or not os.path.isabs(launch):
            raise GradeError(f"{where}: launch_dir must be an absolute path")
        launch_dir = Path(launch)
        if not launch_dir.is_dir():
            raise GradeError(f"{where}: launch_dir {launch} does not exist")
        state = _read_json(launch_dir / "launch.json")
        if not isinstance(state, dict):
            raise GradeError(
                f"{where}: launch_dir {launch} has no readable launch.json"
            )
        if state.get("pair_key") != pk:
            raise GradeError(f"{where}: launch_dir {launch} is not this entry's pair")
        enrolled.append(Enrolled(reviewer, label, dict(pk), launch_dir, live_label))
    return GradeInput(
        trial_version=proto["trial_version"],
        run_id=run_id,
        host=host,
        capture=capture,
        diff=diff,
        sources=sources,
        enrolled=enrolled,
        reconciler_model=reconciler.get("actual"),
    )


# --- packets (pure) ----------------------------------------------------------


@dataclass
class Packet:
    kind: str  # "base" | "swap"
    target: Optional[str]  # the swapped reviewer, None for base
    text: str
    labels: List[str]
    contexts: Dict[str, Optional[str]]  # label -> "diff" | "repo" | None
    # Labels whose section has_findings(): the ones a grade must name (audit's
    # ungraded-finding check reads this from the manifest).
    with_findings: List[str] = field(default_factory=list)


def arm_section(raw: Any) -> str:
    """The findings text of one arm, from its run-dir `.out`. The one function
    for both diff.out and repo.out, so the two arms reach a grader in the same
    form: the bytes decoded as UTF-8 (undecodable bytes replaced), nothing
    else changed."""
    if isinstance(raw, str):
        return raw
    return bytes(raw).decode("utf-8", "replace")


def comparable(findings: str) -> str:
    """`findings` without its trailing newlines and one terminal
    REVIEW_COMPLETE line. Only for comparing the live text with `diff.out`: an
    agent copies the live text by hand and slips there. Packets never use it."""
    text = findings.rstrip("\n")
    body, _, last = text.rpartition("\n")
    return body.rstrip("\n") if _classify().VERDICT_RE.match(last) else text


def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def has_findings(findings: str) -> bool:
    """Whether the section reports anything a grade must name. It does not when
    it is blank, when it is only its terminal REVIEW_COMPLETE line, or when its
    last REVIEW_COMPLETE line says PASS: the reviewer's own word that it found
    nothing, whatever files it cites above as checked. Text after that line
    does not take it back, as coreview_classify.py reads it too, unless a line
    of it cites a path:line. render_packet never uses this: the grader still
    reads a clean section's text, and a verdict it credits there counts."""
    lines = [line for line in findings.splitlines() if line.strip()]
    if not lines:
        return False
    classify = _classify()
    said = [
        (i, m.group(1))
        for i, m in enumerate(map(classify.VERDICT_RE.match, lines))
        if m
    ]
    if not said:
        return True
    last, verdict = said[-1]
    after = lines[last + 1 :]
    if verdict == "PASS":
        return any(classify._is_finding(line) for line in after)
    return bool(lines[:last] or after)


def render_packet(diff: str, sources: List[Dict[str, str]]) -> str:
    """The packet a reconciler reads: the change, then each source's findings
    under its label, in position order: its exact text, or "(none)" when it is
    empty."""
    fence = _fence(diff)
    body = diff if diff.endswith("\n") or not diff else diff + "\n"
    parts = [
        "## Change under review\n\n",
        f"{fence}\n{body}{fence}\n\n",
        "## Findings\n",
    ]
    for src in sources:
        findings = src["findings"].strip("\n") or "(none)"
        parts.append(f"\n### {src['label']}\n\n{findings}\n")
    return "".join(parts)


def assemble_packets(
    live: Dict[str, Any], enrolled_sections: List[Dict[str, Any]]
) -> List[Packet]:
    """The base packet, then one swap per enrolled reviewer with a repo
    section. `live` is {"diff", "sources": [{"label", "findings"}]};
    each enrolled section is {"reviewer", "label", "live": bool, "diff": str,
    "repo": str | None}. The live labels and their positions never change. A
    section that is not `live` is in no packet but its own swap, last; with no
    live one there is no base packet (module docstring, step 3)."""
    by_label = {e["label"]: e for e in enrolled_sections if e["live"]}
    base_sources = [
        {
            "label": s["label"],
            "findings": by_label[s["label"]]["diff"]
            if s["label"] in by_label
            else s["findings"],
        }
        for s in live["sources"]
    ]
    labels = [s["label"] for s in base_sources]
    base_ctx: Dict[str, Optional[str]] = {
        lab: ("diff" if lab in by_label else None) for lab in labels
    }
    packets = []
    if by_label:
        packets.append(
            Packet(
                "base",
                None,
                render_packet(live["diff"], base_sources),
                labels,
                base_ctx,
                [s["label"] for s in base_sources if has_findings(s["findings"])],
            )
        )
    for ent in enrolled_sections:
        if ent.get("repo") is None:
            continue
        repo = {"label": ent["label"], "findings": ent["repo"]}
        if ent["live"]:
            swapped = [repo if s["label"] == ent["label"] else s for s in base_sources]
        else:
            swapped = [*base_sources, repo]
        ctx = dict(base_ctx)
        ctx[ent["label"]] = "repo"
        packets.append(
            Packet(
                "swap",
                ent["reviewer"],
                render_packet(live["diff"], swapped),
                [s["label"] for s in swapped],
                ctx,
                [s["label"] for s in swapped if has_findings(s["findings"])],
            )
        )
    return packets


# --- the grader --------------------------------------------------------------


def grader_instructions(plugin_root: Path) -> str:
    """The reconciler body's "What you return" and "How to judge" sections,
    read at run time from the installed plugin, plus the working-dir and
    output lines."""
    path = plugin_root / RECONCILER
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GradeError(f"{path}: unreadable: {exc}")
    lines = text.splitlines()
    out: List[str] = []
    for heading in INSTRUCTION_SECTIONS:
        try:
            start = lines.index(heading)
        except ValueError:
            raise GradeError(f"{path}: no {heading!r} section")
        end = next(
            (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
            len(lines),
        )
        out.append("\n".join(lines[start:end]).strip())
    out += [WORKDIR_LINE, OUTPUT_LINE]
    return "\n\n".join(out) + "\n"


# Claude Code can hand a call to another model on its own: when a safety
# classifier flags it, down a `fallbackModel` chain when the model is
# unavailable, or when the account cannot use the model. These settings turn
# the first two off (an empty chain replaces one from the user's settings) and
# no_switch_env() the third, so a refused call fails instead. Managed settings
# outrank both keys.
NO_SWITCH_SETTINGS = '{"switchModelsOnFlag":false,"fallbackModel":[]}'


def no_switch_env() -> Dict[str, str]:
    """This process's environment plus the third switch, off."""
    return {**os.environ, "CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK": "1"}


def default_grader_command(model: str, instructions: str, export_path: Path) -> Any:
    """Headless Claude, read-only and confined to the grader export, on
    `model` or not at all (NO_SWITCH_SETTINGS). `--restricted` drops Bash and
    confines the file tools to the working directory; the packet arrives on
    stdin, and the answer is held to GRADER_SCHEMA."""
    from_launcher = _launcher()
    return from_launcher.ChildSpec(
        argv=[
            "claude",
            "-p",
            "--model",
            model,
            "--settings",
            NO_SWITCH_SETTINGS,
            "--restricted",
            "--strict-mcp-config",
            "--tools",
            "Read,Glob,Grep",
            "--no-session-persistence",
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(GRADER_SCHEMA, separators=(",", ":")),
            "--append-system-prompt",
            instructions,
        ],
        cwd=export_path,
        env=no_switch_env(),
    )


GraderBuilder = Callable[[str, str, Path], Any]

_FENCE_RE = re.compile(r"^```[A-Za-z]*\s*\n(.*)\n```\s*$", re.S)


def parse_grader_output(
    stdout: str, labels: List[str], verdicts: List[str]
) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    """(verdict objects, None) or (None, why it is invalid). As in the
    matcher, the answer is `structured_output`; an envelope without one is
    read from `result`, which must then be the bare or fenced array.

    One bad verdict, such as a `static` one with no file:line citation, voids
    the whole reply, on purpose: the grader gets one correction, and then the
    run is invalid. Scoring the rest would change what a graded run
    means partway through the trial, so runs graded before and after could not
    be compared."""
    try:
        envelope = json.loads(stdout)
    except ValueError:
        return None, "output is not JSON"
    if not isinstance(envelope, dict):
        return None, "output has no result string"
    if envelope.get("is_error") is True:
        return None, "the grader reported an error"
    structured = envelope.get("structured_output")
    try:
        if structured is not None:
            answer = (
                structured.get("verdicts") if isinstance(structured, dict) else None
            )
        elif isinstance(envelope.get("result"), str):
            result = envelope["result"].strip()
            m = _FENCE_RE.match(result)
            answer = json.loads(m.group(1).strip() if m else result)
        else:
            return None, "output has no result string"
        return (
            _verdicts.validate_verdicts(
                answer, labels, verdicts, allowed_evidence=TRIAL_EVIDENCE
            ),
            None,
        )
    except ValueError as exc:
        return None, str(exc)


def grader_reply(stdout: Optional[str]) -> str:
    """What the grader said, for a run that did not grade: the envelope's
    `result`, then its `structured_output` when `result` is not that same
    JSON, then the `subtype` and `errors` the CLI reports in place of a
    `result` when it gives up. "" when the envelope has none of them."""
    try:
        envelope = json.loads(stdout) if isinstance(stdout, str) else None
    except ValueError:
        return ""
    if not isinstance(envelope, dict):
        return ""
    result, structured = envelope.get("result"), envelope.get("structured_output")
    parts = [result] if isinstance(result, str) and result else []
    if structured is not None:
        try:
            same = bool(parts) and json.loads(parts[0]) == structured
        except ValueError:
            same = False
        if not same:
            parts.append(json.dumps(structured))
    if envelope.get("errors"):
        parts.append(json.dumps({k: envelope.get(k) for k in ("subtype", "errors")}))
    return "\n".join(parts)


def _first_bytes(text: str) -> str:
    """The first REPLY_BYTES of `text`, in whole characters, so what is kept
    reads back as UTF-8."""
    return text.encode("utf-8", "replace")[:REPLY_BYTES].decode("utf-8", "ignore")


def answered(stdout: str) -> bool:
    """Whether the envelope carries an answer, right or wrong: the CLI reported
    no error and there is text or structured output to correct."""
    try:
        envelope = json.loads(stdout)
    except ValueError:
        return False
    if not isinstance(envelope, dict) or envelope.get("is_error") is True:
        return False
    result = envelope.get("result")
    return envelope.get("structured_output") is not None or (
        isinstance(result, str) and bool(result.strip())
    )


def correction_packet(packet: str, reply: str, why: str) -> str:
    """The one correction's stdin: `packet` unchanged, then the grader's own
    rejected `reply` and the validator's message. It says nothing the first
    packet did not about who wrote which findings."""
    fence = _fence(reply)
    return (
        f"{packet}\n## Your previous answer was rejected\n\n"
        "You already judged the findings above, and your answer did not pass "
        "validation. The validator said (it counts verdicts from 0):\n\n"
        f"{why}\n\n"
        "Return the whole array again, corrected. Fix what the validator "
        "names in every verdict it applies to, check each fact you add, and "
        "leave the rest as it was. Do not drop a finding or change a judgment "
        "to satisfy the format.\n\n"
        f"Your previous answer:\n\n{fence}\n{reply}\n{fence}\n"
    )


def grader_error(stdout: Optional[str]) -> str:
    """What the CLI reported in an `is_error` envelope, such as a model it
    refuses, clipped to a reason. "" for any other output: an envelope that is
    not an error holds the grader's own words, which stay out of the rows'
    reasons."""
    try:
        envelope = json.loads(stdout) if isinstance(stdout, str) else None
    except ValueError:
        return ""
    if not isinstance(envelope, dict) or envelope.get("is_error") is not True:
        return ""
    result = envelope.get("result")
    if isinstance(result, str) and result.strip():
        return _clip(result)
    errors = envelope.get("errors")
    return _clip(json.dumps(errors)) if errors else ""


# Input counts cached input, as the reviewers' own usage does.
_INPUT_PARTS = (
    ("input_tokens", None),
    ("cache_read_input_tokens", 0),
    ("cache_creation_input_tokens", 0),
)
ZERO_USAGE = {"input_tokens": 0, "output_tokens": 0}


def envelope_usage(stdout: Optional[str]) -> Optional[Dict[str, int]]:
    """{"input_tokens", "output_tokens"} from a `claude -p --output-format
    json` envelope's `usage`, input counting cache reads and writes; None
    when it is not there or not whole: unknown, never zero. A cache count the
    envelope leaves out is 0."""
    try:
        envelope = json.loads(stdout) if isinstance(stdout, str) else None
    except ValueError:
        return None
    usage = envelope.get("usage") if isinstance(envelope, dict) else None
    if not isinstance(usage, dict):
        return None
    raw = [usage.get(k, default) for k, default in _INPUT_PARTS]
    raw.append(usage.get("output_tokens"))
    counts = [v for v in raw if type(v) is int and v >= 0]
    if len(counts) != len(raw):
        return None
    return {"input_tokens": sum(counts[:-1]), "output_tokens": counts[-1]}


def envelope_models(stdout: Optional[str]) -> Optional[List[str]]:
    """The models that ran, from the same envelope's `modelUsage` keys as the
    CLI spells them, sorted; None when it names none: unknown, never the
    model that was asked for."""
    try:
        envelope = json.loads(stdout) if isinstance(stdout, str) else None
    except ValueError:
        return None
    used = envelope.get("modelUsage") if isinstance(envelope, dict) else None
    return sorted(used) if isinstance(used, dict) and used else None


def attempt_usage(
    graders: List[Tuple[bool, Optional[Dict[str, int]]]],
    matcher_calls: int,
    matcher: List[Optional[Dict[str, int]]],
) -> Dict[str, Optional[int]]:
    """One grading attempt's usage, as its rows carry it. `graders` is
    (started, usage) per grader call, a correction being a call of its own: a
    call never started spent nothing, and a started one without usage leaves
    the grader counts unknown (None).
    The matcher's are unknown unless each of its `matcher_calls` reported."""

    def total(
        items: List[Optional[Dict[str, int]]],
    ) -> Tuple[Optional[int], Optional[int]]:
        if any(u is None for u in items):
            return None, None
        return (
            sum(u["input_tokens"] for u in items if u is not None),
            sum(u["output_tokens"] for u in items if u is not None),
        )

    g_in, g_out = total([u for started, u in graders if started])
    m_in, m_out = total(matcher) if len(matcher) == matcher_calls else (None, None)
    return {
        "grader_input_tokens": g_in,
        "grader_output_tokens": g_out,
        "matcher_input_tokens": m_in,
        "matcher_output_tokens": m_out,
    }


# --- the appendix matcher ----------------------------------------------------


class MatcherTimeout(Exception):
    """The matcher call ran into the grading deadline."""


class MatcherError(Exception):
    """The matcher call failed; the message is the short reason."""


class MatcherCancelled(Exception):
    """The grading was cancelled during the matcher call; `reason` is the
    cancel's literal, e.g. "cancelled (SIGTERM)"."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class AppendixSkip(Exception):
    """The appendix is skipped; `reason` is the literal appendix.json gives."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


MatcherBackend = Callable[[Dict[str, Any], float], str]
# (purpose, input object, raw output or None, error or None) -> None
MatcherRecord = Callable[[str, Dict[str, Any], Optional[str], Optional[str]], None]


def read_live_findings(run_dir: Path) -> List[Dict[str, Any]]:
    """The live report the skill wrote: a JSON array of {"file", "line",
    "issue", "severity"}, `file` null for a finding about no one file. Raises
    AppendixSkip when absent or malformed."""
    path = run_dir / LIVE_FINDINGS
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise AppendixSkip("live report missing")
    except (OSError, UnicodeDecodeError):
        raise AppendixSkip("live report invalid")
    try:
        data = json.loads(text)
    except ValueError:
        raise AppendixSkip("live report invalid")
    if not isinstance(data, list):
        raise AppendixSkip("live report invalid")
    for item in data:
        line = item.get("line") if isinstance(item, dict) else None
        if (
            not isinstance(item, dict)
            or "file" not in item
            or not (item["file"] is None or isinstance(item["file"], str))
            or isinstance(line, bool)
            or not (line is None or isinstance(line, int))
            or not isinstance(item.get("issue"), str)
            or not isinstance(item.get("severity"), str)
        ):
            raise AppendixSkip("live report invalid")
    return data


def _norm_file(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    f = value.strip()
    if f.startswith("./"):
        f = f[2:]
    return f or None


def _finding_view(item: Dict[str, Any], local_id: int) -> Dict[str, Any]:
    """Finding text and location only: what the matcher model sees."""
    line = item.get("line")
    issue = item.get("issue")
    if isinstance(line, str):
        digits = line.strip()
        line = int(digits) if digits.isascii() and digits.isdigit() else None
    return {
        "id": local_id,
        "file": _norm_file(item.get("file")),
        "line": line if isinstance(line, int) and not isinstance(line, bool) else None,
        "issue": issue if isinstance(issue, str) else None,
    }


def parse_matcher_output(text: str, n_a: int, n_b: int) -> List[Tuple[int, int]]:
    """{"pairs": [[a_id, b_id], ...]}, fenced or not; raises MatcherError."""
    body = text.strip()
    m = _FENCE_RE.match(body)
    if m:
        body = m.group(1).strip()
    try:
        obj = json.loads(body)
    except ValueError:
        raise MatcherError("output is not JSON")
    if not isinstance(obj, dict) or not isinstance(obj.get("pairs"), list):
        raise MatcherError("output has no pairs list")
    pairs: List[Tuple[int, int]] = []
    for p in obj["pairs"]:
        if (
            not isinstance(p, list)
            or len(p) != 2
            or not all(isinstance(x, int) and not isinstance(x, bool) for x in p)
        ):
            raise MatcherError("a pair is not two ids")
        if not (0 <= p[0] < n_a and 0 <= p[1] < n_b):
            raise MatcherError("a pair id is out of range")
        if (p[0], p[1]) not in pairs:
            pairs.append((p[0], p[1]))
    return pairs


def match(
    a: List[Dict[str, Any]],
    b: List[Dict[str, Any]],
    backend: MatcherBackend,
    record: MatcherRecord,
    deadline: float,
    clock: Callable[[], float],
    purpose: str,
    cancelled: Callable[[], Optional[str]] = lambda: None,
) -> Tuple[List[Tuple[int, int]], List[int]]:
    """(pairs of indices into a and b, indices of a left unmatched). Only a
    finding in the same file as one in `b` is a candidate; with no candidate
    there is no call. Raises AppendixSkip on the deadline, a cancel or a
    failed call, after recording the call."""
    b_files = [_norm_file(x.get("file")) for x in b]
    cands: Dict[int, List[int]] = {}
    for i, x in enumerate(a):
        f = _norm_file(x.get("file"))
        js = [j for j, bf in enumerate(b_files) if f is not None and bf == f]
        if js:
            cands[i] = js
    if not cands:
        return [], list(range(len(a)))
    a_ids = sorted(cands)
    b_ids = sorted({j for js in cands.values() for j in js})
    input_obj = {
        "a": [_finding_view(a[i], k) for k, i in enumerate(a_ids)],
        "b": [_finding_view(b[j], k) for k, j in enumerate(b_ids)],
    }

    def stop() -> Optional[str]:
        why = cancelled()
        if why:
            return why
        return "grading deadline" if clock() >= deadline else None

    why = stop()
    if why:
        raise AppendixSkip(why)
    try:
        output = backend(input_obj, deadline - clock())
    except MatcherTimeout:
        record(purpose, input_obj, None, "grading deadline")
        raise AppendixSkip("grading deadline")
    except MatcherCancelled as exc:
        record(purpose, input_obj, None, exc.reason)
        raise AppendixSkip(exc.reason)
    except Exception as exc:
        reason = "matcher failed: " + (_clip(str(exc)) or type(exc).__name__)
        record(purpose, input_obj, None, reason)
        raise AppendixSkip(reason)
    if not isinstance(output, str):
        reason = "matcher failed: output is not text"
        record(purpose, input_obj, None, reason)
        raise AppendixSkip(reason)
    why = stop()
    if why:
        record(purpose, input_obj, output, why)
        raise AppendixSkip(why)
    try:
        local = parse_matcher_output(output, len(a_ids), len(b_ids))
        pairs = [(a_ids[x], b_ids[y]) for x, y in local]
        if any(bj not in cands[ai] for ai, bj in pairs):
            raise MatcherError("a pair is outside the same-file candidates")
    except MatcherError as exc:
        reason = f"matcher failed: {exc}"
        record(purpose, input_obj, output, reason)
        raise AppendixSkip(reason)
    record(purpose, input_obj, output, None)
    matched = {ai for ai, _ in pairs}
    return pairs, [i for i in range(len(a)) if i not in matched]


def matcher_argv(model: str, prompt: str) -> List[str]:
    """Headless Claude with no tools: the matcher only reads its input, and
    its answer is held to MATCHER_SCHEMA. No switch to another model, as for
    the grader (NO_SWITCH_SETTINGS)."""
    return [
        "claude",
        "-p",
        "--model",
        model,
        "--settings",
        NO_SWITCH_SETTINGS,
        "--strict-mcp-config",
        "--tools",
        "",
        "--no-session-persistence",
        "--output-format",
        "json",
        "--json-schema",
        json.dumps(MATCHER_SCHEMA, separators=(",", ":")),
        "--system-prompt",
        prompt,
    ]


def run_version(argv: List[str]) -> Optional[str]:
    """The version subprocess seam; tests replace it. None when the CLI is
    absent, fails or hangs."""
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=VERSION_TIMEOUT_S
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout + proc.stderr if proc.returncode == 0 else None


def claude_version(proto: Dict[str, Any]) -> Optional[str]:
    """The installed `claude` version, through the protocol's
    cli.claude.version_command, or None. The protocol pins no grader CLI
    version (version_policy "recorded"): it auto-updates, so each grading
    records the one it ran on (`grader_cli_version`)."""
    argv = ((proto.get("cli") or {}).get("claude") or {}).get("version_command")
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(a, str) for a in argv)
    ):
        return None
    out = run_version(argv)
    match = VERSION_RE.search(out) if out is not None else None
    return match.group(0) if match else None


def check_matcher_prompt(prompt_path: Path, prompt_sha256: str) -> bytes:
    """The frozen matcher prompt's bytes; raises MatcherError when it cannot
    be read or its sha256 is not `prompt_sha256`."""
    try:
        data = prompt_path.read_bytes()
    except OSError as exc:
        raise MatcherError(f"prompt unreadable: {exc}")
    if hashlib.sha256(data).hexdigest() != prompt_sha256:
        raise MatcherError("prompt digest mismatch")
    return data


def _kill_matcher(proc: Any) -> None:
    _launcher().kill_group(proc, _launcher().KILL_GRACE_S)


def default_matcher_backend(
    model: str,
    prompt_sha256: str,
    prompt_path: Path = MATCHER_PROMPT,
    on_usage: Optional[Callable[[Optional[Dict[str, int]]], None]] = None,
    cancelled: Callable[[], Optional[str]] = lambda: None,
    spawn: Callable[..., Any] = subprocess.Popen,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    poll_s: float = POLL_S,
    kill: Callable[[Any], None] = _kill_matcher,
    command: Callable[[str, str], List[str]] = matcher_argv,
) -> MatcherBackend:
    """The real matcher: `claude -p` with the frozen prompt, refused before
    any spawn when the prompt's digest is not the protocol's. The call runs
    in its own session, its stdin, stdout and stderr files in a per-call temp
    cwd, and is polled: at its timeout it is killed (MatcherTimeout), and when
    `cancelled()` names a reason, even one that arrives as the call exits, it
    is killed and MatcherCancelled carries that reason. Its process group is
    swept on every exit, a clean one included, since settings hooks still
    run under `claude -p`. `on_usage` gets each call's envelope_usage()
    once: zero when nothing was spawned, None when its usage is unknown (a
    killed call)."""

    def backend(input_obj: Dict[str, Any], timeout_s: float) -> str:
        reported: List[Optional[Dict[str, int]]] = [None]
        try:
            return call(input_obj, timeout_s, reported)
        finally:
            if on_usage is not None:
                on_usage(reported[0])

    def setup_failed(
        exc: OSError, reported: List[Optional[Dict[str, int]]]
    ) -> MatcherError:
        """A failure before any spawn: nothing ran, so its usage is zero."""
        reported[0] = dict(ZERO_USAGE)
        return MatcherError(f"setup: {exc}")

    def call(
        input_obj: Dict[str, Any],
        timeout_s: float,
        reported: List[Optional[Dict[str, int]]],
    ) -> str:
        try:
            data = check_matcher_prompt(prompt_path, prompt_sha256)
        except MatcherError:
            reported[0] = dict(ZERO_USAGE)
            raise
        try:
            cwd = Path(tempfile.mkdtemp(prefix="co-review-match-"))
        except OSError as exc:
            raise setup_failed(exc, reported)
        try:
            try:
                (cwd / "input.json").write_text(json.dumps(input_obj), encoding="utf-8")
            except OSError as exc:
                raise setup_failed(exc, reported)
            stdout = run(command(model, data.decode("utf-8")), cwd, timeout_s, reported)
        finally:
            shutil.rmtree(cwd, ignore_errors=True)
        reported[0] = envelope_usage(stdout)
        return answer(stdout)

    def run(
        argv: List[str],
        cwd: Path,
        timeout_s: float,
        reported: List[Optional[Dict[str, int]]],
    ) -> str:
        """Spawn, poll to exit, deadline or cancel; the stdout text. Output
        goes to files, so a large answer never blocks on a full pipe."""
        end = clock() + max(timeout_s, 0.0)
        with contextlib.ExitStack() as files:
            try:
                fin = files.enter_context((cwd / "input.json").open("rb"))
                fout = files.enter_context((cwd / "out").open("wb"))
                ferr = files.enter_context((cwd / "err").open("wb"))
            except OSError as exc:
                raise setup_failed(exc, reported)
            try:
                proc = spawn(
                    argv,
                    cwd=str(cwd),
                    env=no_switch_env(),
                    stdin=fin,
                    stdout=fout,
                    stderr=ferr,
                    start_new_session=True,
                    close_fds=True,
                )
            except OSError as exc:
                reported[0] = dict(ZERO_USAGE)
                raise MatcherError(f"spawn: {exc}")
            try:
                while proc.poll() is None:
                    why = cancelled()
                    if why:
                        raise MatcherCancelled(why)
                    if clock() >= end:
                        raise MatcherTimeout()
                    sleep(poll_s)
                # A cancel that arrived as the leader exited still discards
                # the answer; a late deadline does not.
                why = cancelled()
                if why:
                    raise MatcherCancelled(why)
            finally:
                # On every exit, even once the leader has gone: a child it
                # left behind still holds the group. A reaped leader keeps
                # its returncode, so this adds no wait.
                kill(proc)
        if proc.returncode != 0:
            # Usage first: a failed call may still have spent tokens.
            reported[0] = envelope_usage(_read_text(cwd / "out"))
            raise MatcherError(f"exit {proc.returncode}")
        return _read_text(cwd / "out")

    def answer(stdout: str) -> str:
        try:
            envelope = json.loads(stdout)
        except ValueError:
            raise MatcherError("output is not JSON")
        if not isinstance(envelope, dict):
            raise MatcherError("output has no result string")
        if envelope.get("is_error") is True:
            raise MatcherError("the matcher reported an error")
        # With --json-schema the validated answer is `structured_output`;
        # `result` may wrap the same JSON in a fence and prose, or be absent.
        structured = envelope.get("structured_output")
        if isinstance(structured, dict):
            return json.dumps(structured, sort_keys=True)
        if not isinstance(envelope.get("result"), str):
            raise MatcherError("output has no result string")
        return envelope["result"]

    return backend


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _write_json_atomic(path: Path, obj: Any) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(obj, sort_keys=True) + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --- rows --------------------------------------------------------------------


def append_rows(path: Path, rows: List[Dict[str, Any]]) -> None:
    """Append every row under one flock, write-only: the file is never read,
    so no dedupe. Unbuffered writes, and a failure truncates back to where
    the append began."""
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    data = "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows).encode()
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX)
        end = os.lseek(fd, 0, os.SEEK_END)
        try:
            while data:
                data = data[os.write(fd, data) :]
        except OSError:
            os.ftruncate(fd, end)
            raise
    finally:
        os.close(fd)


def rows_path() -> Path:
    return Path.home() / ".claude" / "co-review" / "trial-repo-access.jsonl"


# --- the grading record ------------------------------------------------------
#
# T/gradings/<grading_id>/manifest.json and packets/<dispatch_index>.in, laid
# out in co-review-trial.py's docstring. Written before any grader starts, so
# a grading that dies mid-dispatch still leaves what recovery needs. The
# packets hold repo content and go with the capture; the manifest holds none
# and stays.


def gradings_root() -> Path:
    return Path.home() / ".claude" / "co-review-trial" / "gradings"


def manifest_path(gradings: Path, grading_id: str) -> Path:
    return gradings / grading_id / "manifest.json"


def packet_path(gradings: Path, grading_id: str, index: int) -> Path:
    return gradings / grading_id / "packets" / f"{index}.in"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _mkdir_private(path: Path) -> None:
    """Create `path` and any missing parents at 0700."""
    missing = []
    p = path
    while not p.exists():
        missing.append(p)
        p = p.parent
    for d in reversed(missing):
        d.mkdir(mode=0o700, exist_ok=True)


def write_private(path: Path, data: bytes) -> None:
    """`path` at 0600, through a temp file and a rename, so no reader ever
    sees half of it."""
    _mkdir_private(path.parent)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _model_name(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def read_manifest(path: Path) -> Optional[Dict[str, Any]]:
    """The grading manifest at `path`, None when absent or not one."""
    data = _read_json(path)
    if not isinstance(data, dict) or data.get("schema") != 1:
        return None
    runs = data.get("runs")
    enrolled = data.get("enrolled")
    if (
        not all(
            isinstance(data.get(k), str)
            for k in ("grading_id", "capture", "trial_version", "run_id", "host")
        )
        or type(data.get("seed")) is not int
        # Absent from a manifest written before the models were recorded.
        or ("grader_model" in data and not _model_name(data["grader_model"]))
        or not (data.get("matcher_model") is None or _model_name(data["matcher_model"]))
        or not (
            data.get("reconciler_model") is None
            or _model_name(data["reconciler_model"])
        )
        or not isinstance(runs, list)
        or not isinstance(enrolled, list)
    ):
        return None
    for r in runs:
        if (
            not isinstance(r, dict)
            or type(r.get("dispatch_index")) is not int
            or r.get("packet") not in ("base", "swap")
            # A base run's target is null; a swap's names the swapped reviewer.
            or "target" not in r
            or not (
                r["target"] is None
                if r["packet"] == "base"
                else isinstance(r["target"], str)
            )
            or not isinstance(r.get("sha256"), str)
            or not _str_list(r.get("labels"))
            or not _str_list(r.get("labels_with_findings"))
            or not isinstance(r.get("contexts"), dict)
            or not all(
                isinstance(k, str) and v in ("diff", "repo", None)
                for k, v in r["contexts"].items()
            )
        ):
            return None
    pk_fields = ("trial_version", "host", "run_id", "reviewer")
    for e in enrolled:
        if not isinstance(e, dict) or not all(
            isinstance(e.get(k), str) for k in ("reviewer", "label")
        ):
            return None
        # The pair key must be the one grade.json was checked against: this
        # grading's own trial_version, host and run_id, and this reviewer.
        pk = e.get("pair_key")
        if not isinstance(pk, dict) or set(pk) != set(pk_fields):
            return None
        if tuple(pk[k] for k in pk_fields) != (
            data["trial_version"],
            data["host"],
            data["run_id"],
            e["reviewer"],
        ):
            return None
    return data


def read_manifests(gradings: Path) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """({grading_id: manifest}, [names of grading dirs with no readable
    manifest])."""
    found: Dict[str, Dict[str, Any]] = {}
    bad: List[str] = []
    try:
        names = sorted(os.listdir(gradings))
    except FileNotFoundError:
        return found, bad
    for name in names:
        if name.startswith("."):
            continue
        m = read_manifest(manifest_path(gradings, name))
        if m is None or m["grading_id"] != name:
            bad.append(name)
        else:
            found[name] = m
    return found, bad


def captures_store(store: Optional[Path] = None) -> Path:
    """The capture store: `store`, else co-review-snapshot.py's default."""
    return _snapshot().store_dir(str(store) if store is not None else None)


def purge_grading(
    gradings: Path, grading_id: str, capture: Optional[str], store: Path
) -> Dict[str, str]:
    """Delete one grading's repo content: `capture` (skipped when None) and its
    packets/ dir. The manifest stays. {"capture"?, "packets"}: "purged" or
    "absent" each. Raises on a capture that is not one, or an OSError."""
    out: Dict[str, str] = {}
    if capture is not None:
        out["capture"] = _snapshot().purge_one(store, capture)
    packets = gradings / grading_id / "packets"
    if packets.is_dir() and not packets.is_symlink():
        shutil.rmtree(packets)
        out["packets"] = "purged"
    else:
        out["packets"] = "absent"
    return out


# --- the run -----------------------------------------------------------------


@dataclass
class _GradeRun:
    index: Optional[int]
    packet: Optional[Packet]
    kind: str
    target: Optional[str]
    status: str = "pending"  # graded | missing | invalid | no-input
    reason: Optional[str] = None
    verdicts: List[Dict[str, Any]] = field(default_factory=list)
    proc: Optional[subprocess.Popen] = None
    out_path: Optional[Path] = None
    stderr_tail: Optional[str] = None
    reply: Optional[str] = None
    files: List[Any] = field(default_factory=list)
    graded_at: Optional[str] = None
    usage: Optional[Dict[str, int]] = None  # envelope_usage() of its output
    models: Optional[List[str]] = None  # envelope_models() of its output
    # Set once a correction has started. The fields above are then that call's,
    # and these are the first call's.
    correction: bool = False
    rejected_reason: Optional[str] = None
    rejected_reply: Optional[str] = None
    first_usage: Optional[Dict[str, int]] = None
    first_models: Optional[List[str]] = None

    def calls(self) -> List[Tuple[bool, Optional[Dict[str, int]]]]:
        """(started, usage) per grader call, for attempt_usage()."""
        first = [(True, self.first_usage)] if self.correction else []
        return first + [(self.proc is not None, self.usage)]

    def stop(self, why: str) -> None:
        """The run ended before its grader did. One that had already answered
        is invalid, as that answer was; any other is missing."""
        if self.correction:
            self.status = "invalid"
            self.reason = _clip(
                f"correction: {why}; first answer: {self.rejected_reason}"
            )
            self.models = self.first_models
        else:
            self.status, self.reason = "missing", why


def _launcher() -> Any:
    mod = sys.modules.get("co_review_trial_launcher")
    if mod is None:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "co_review_trial_launcher", Path(__file__).resolve().parent / "launcher.py"
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
    return mod


def _iso(moment: float) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clip(text: str) -> str:
    return " ".join(str(text).split())[:REASON_MAX]


def _read_json(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def launch_over(launch_dir: Path) -> bool:
    state = _read_json(launch_dir / "launch.json")
    if isinstance(state, dict) and state.get("status") == "done":
        return True
    return all((launch_dir / f"{c}.done").is_file() for c in ("diff", "repo"))


def read_arm(launch_dir: Path, child: str) -> Optional[str]:
    """The arm's section after a successful child published its output."""
    done = _read_json(launch_dir / f"{child}.done")
    if not isinstance(done, dict) or done.get("disposition") != "ran":
        return None
    try:
        raw = (launch_dir / f"{child}.out").read_bytes()
    except OSError:
        return None
    return arm_section(raw)


class Grading:
    def __init__(
        self,
        inp: GradeInput,
        proto: Dict[str, Any],
        exporter: Any,
        builder: GraderBuilder,
        plugin_root: Path,
        ledger: Path,
        clock: Callable[[], float],
        sleep: Callable[[float], None],
        poll_s: float,
        seed: Optional[int],
        kill_grace: float,
        run_dir: Optional[Path] = None,
        matcher_backend: Optional[MatcherBackend] = None,
        gradings: Optional[Path] = None,
    ):
        self.inp = inp
        self.proto = proto
        self.exporter = exporter
        self.builder = builder
        self.plugin_root = plugin_root
        self.ledger = ledger
        self.clock = clock
        self.sleep = sleep
        self.poll_s = poll_s
        self.seed = secrets.randbits(64) if seed is None else seed
        self.kill_grace = kill_grace
        self.gradings = gradings if gradings is not None else gradings_root()
        self.cancelled: Optional[str] = None
        self.grading_id = uuid.uuid4().hex
        self.notes: List[str] = []
        self.diff_no_output: List[str] = []
        self.run_dir = run_dir
        self.matcher_backend = matcher_backend
        # The default backend's prompt; its digest is checked up front.
        self.matcher_prompt = MATCHER_PROMPT
        self.deadline = float("inf")
        self.base_matches_live = True
        # Labels whose live text is not diff.out byte for byte; None: unknown.
        self.live_text_differs: Optional[List[str]] = []
        # A recovery re-runs an earlier grading's runs; its rows say so.
        self.recovered = False
        # This attempt's matcher calls, and the usage each reported.
        self.matcher_calls = 0
        self.matcher_usage: List[Optional[Dict[str, int]]] = []
        # The `claude` CLI version the graders and matcher run (config()).
        self.claude_version: Optional[str] = None
        # The models this grading asks for, fixed when it starts and recorded
        # in its manifest. run() sets the grader; a recovery leaves it None and
        # grades with the manifest's. No matcher (None) skips the appendix.
        self.grader_model: Optional[str] = None
        matcher = (proto.get("models") or {}).get("matcher")
        self.matcher_model: Optional[str] = matcher if _model_name(matcher) else None
        # False only for a recovery whose manifest predates the live
        # reconciler's record: its rows then lack the field, as the
        # original's do.
        self.has_reconciler = True

    def _deadline_s(self, key: str) -> float:
        value = (self.proto.get("deadlines") or {}).get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise GradeError(f"the protocol has no deadlines.{key}")
        return float(value)

    def wait_for_children(self, start: float) -> None:
        bound = start + self._deadline_s("shared_deadline_seconds") + WAIT_MARGIN_S
        while not all(launch_over(e.launch_dir) for e in self.inp.enrolled):
            if self.cancelled or self.clock() >= bound:
                return
            self.sleep(self.poll_s)

    def config(self) -> Tuple[str, List[str], float, str]:
        """(the protocol's grader model, verdict labels, grading seconds,
        instructions). Also reads the grader CLI's version once, for the record."""
        self.claude_version = claude_version(self.proto)
        model = (self.proto.get("models") or {}).get("grader")
        verdicts = (self.proto.get("grade_mapping") or {}).get("labels")
        if not isinstance(model, str) or not model:
            raise GradeError("the protocol has no models.grader")
        if not isinstance(verdicts, list) or not verdicts:
            raise GradeError("the protocol has no grade_mapping.labels")
        grading_s = self._deadline_s("grading_deadline_seconds")
        return model, verdicts, grading_s, grader_instructions(self.plugin_root)

    def run(self) -> Tuple[Dict[str, Any], int]:
        model, verdicts, grading_s, instructions = self.config()
        self.grader_model = model
        self._deadline_s("shared_deadline_seconds")  # checked before any wait

        self.wait_for_children(self.clock())
        deadline = self.clock() + grading_s
        runs, packets = self.prepare()
        self.persist(runs)
        result, code = self.execute(
            runs, packets, model, verdicts, instructions, deadline
        )
        if code == 0:
            # Every grade is in: the capture and packets have done their job.
            # This uses only the in-memory result; it never reads the rows.
            result["purge"] = self.purge_complete()
        if self.notes:
            result["notes"] = self.notes
        return result, code

    def prepare(self) -> Tuple[List[_GradeRun], List[Packet]]:
        """The packets in dispatch order, and one run per packet plus one
        no-input run per reviewer whose repo child left nothing."""
        live_by_label = {s["label"]: s["findings"] for s in self.inp.sources}
        sections: List[Dict[str, Any]] = []
        diff_no_output: List[str] = []
        for e in self.inp.enrolled:
            # `.done` before `.out`: a child that finishes between the two
            # reads is then "left no output", never "not terminal" with a
            # `.out` in hand.
            repo_done = (e.launch_dir / "repo.done").is_file()
            diff = read_arm(e.launch_dir, "diff")
            if diff is None:
                # Every row names the label in diff_no_output. Under a live
                # label the live findings stand in, so the base packet stays
                # the live packet.
                diff_no_output.append(e.label)
                diff = live_by_label[e.label] if e.live else ""
            sections.append(
                {
                    "reviewer": e.reviewer,
                    "label": e.label,
                    "live": e.live,
                    "diff": diff,
                    "repo": read_arm(e.launch_dir, "repo"),
                    "repo_done": repo_done,
                }
            )
        self.diff_no_output = [
            s["label"] for s in self.inp.sources if s["label"] in diff_no_output
        ] + sorted(set(diff_no_output) - set(live_by_label))
        in_live = [s for s in sections if s["live"]]
        self.base_matches_live = all(
            comparable(s["diff"]) == comparable(live_by_label[s["label"]])
            for s in in_live
        )
        differs = {
            s["label"] for s in in_live if s["diff"] != live_by_label[s["label"]]
        }
        self.live_text_differs = [
            s["label"] for s in self.inp.sources if s["label"] in differs
        ]
        live = {"diff": self.inp.diff, "sources": self.inp.sources}
        packets = assemble_packets(live, sections)
        rng = random.Random(self.seed)
        rng.shuffle(packets)
        runs = [_GradeRun(i, p, p.kind, p.target) for i, p in enumerate(packets)]
        for s in sections:
            if s["repo"] is None:
                runs.append(
                    _GradeRun(
                        None,
                        None,
                        "swap",
                        s["reviewer"],
                        status="no-input",
                        reason="the repo child left no output"
                        if s["repo_done"]
                        else "the repo child is not terminal",
                    )
                )
        return runs, packets

    def manifest(self, runs: List[_GradeRun]) -> Dict[str, Any]:
        """The grading record: metadata only, no repo content."""
        return {
            "schema": 1,
            "trial_version": self.inp.trial_version,
            "host": self.inp.host,
            "run_id": self.inp.run_id,
            "grading_id": self.grading_id,
            "seed": self.seed,
            "capture": self.inp.capture,
            "created_at": _iso(self.clock()),
            "base_matches_live": self.base_matches_live,
            "live_text_differs": self.live_text_differs,
            "diff_no_output": list(self.diff_no_output),
            "grader_cli_version": self.claude_version,
            "grader_model": self.grader_model,
            "matcher_model": self.matcher_model,
            "reconciler_model": self.inp.reconciler_model,
            "enrolled": [
                {"reviewer": e.reviewer, "label": e.label, "pair_key": e.pair_key}
                for e in self.inp.enrolled
            ],
            "runs": [
                {
                    "dispatch_index": r.index,
                    "packet": r.kind,
                    "target": r.target,
                    "sha256": sha256_hex(r.packet.text.encode("utf-8")),
                    "labels": list(r.packet.labels),
                    "labels_with_findings": list(r.packet.with_findings),
                    "contexts": dict(r.packet.contexts),
                }
                for r in runs
                if r.packet is not None
            ],
        }

    def persist(self, runs: List[_GradeRun]) -> bool:
        """Write the manifest, then each packet's exact bytes. A failure is a
        note, never a reason not to grade: the grades matter more than the
        means to recover them."""
        try:
            write_private(
                manifest_path(self.gradings, self.grading_id),
                (json.dumps(self.manifest(runs), indent=1) + "\n").encode(),
            )
            for r in runs:
                if r.packet is not None and r.index is not None:
                    write_private(
                        packet_path(self.gradings, self.grading_id, r.index),
                        r.packet.text.encode("utf-8"),
                    )
        except OSError as exc:
            self.notes.append(_clip(f"record: {exc}"))
            return False
        return True

    def purge_complete(self) -> Dict[str, str]:
        """Purge this grading's packets, and its capture unless another
        grading's manifest names the same capture: whether that one is
        complete is in the rows, which the grader never reads, so the owner's
        `purge` or the capture's expiry deletes it instead."""
        try:
            # An unreadable manifest names no capture anyone can recover from.
            others, _ = read_manifests(self.gradings)
            shared = any(
                gid != self.grading_id and m["capture"] == self.inp.capture
                for gid, m in others.items()
            )
            out = purge_grading(
                self.gradings,
                self.grading_id,
                None if shared else self.inp.capture,
                captures_store(getattr(self.exporter, "store", None)),
            )
        except Exception as exc:
            self.notes.append(_clip(f"purge: {exc}"))
            return {"error": _clip(str(exc))}
        if shared:
            out["capture"] = "shared"
        return out

    def execute(
        self,
        runs: List[_GradeRun],
        packets: List[Packet],
        model: str,
        verdicts: List[str],
        instructions: str,
        deadline: float,
    ) -> Tuple[Dict[str, Any], int]:
        """Build the grader export, dispatch every run that has a packet,
        collect, and append the rows: the one path a grading and a recovery
        share."""
        self.deadline = deadline
        dispatched = [r for r in runs if r.packet is not None]
        packet_contexts = {(p.kind, p.target): p.contexts for p in packets}
        # A run that never happened offered no arm to anyone.
        no_contexts: Dict[str, Optional[str]] = {
            s["label"]: None for s in self.inp.sources
        }

        why = self._stop(deadline)
        if why:
            deadline_hit = why == "grading deadline"
            for r in dispatched:
                r.status, r.reason = "missing", _clip(why)
        elif not dispatched:
            # No enrolled child left anything to grade: no export, no grader.
            deadline_hit = False
        else:
            export_id: Optional[str] = None
            workdir = Path(tempfile.mkdtemp(prefix="co-review-grade-"))
            try:
                try:
                    self.exporter.reclaim()
                except Exception as exc:
                    self.notes.append(_clip(f"reclaim: {exc}"))
                try:
                    export_id, export_path = self.exporter.build(
                        os.getpid(), lambda: self._stop(deadline)
                    )
                except Exception as exc:
                    why = self._stop(deadline) or f"export: {exc}"
                    deadline_hit = self.clock() >= deadline
                    for r in dispatched:
                        r.status, r.reason = "missing", _clip(why)
                else:
                    deadline_hit = self._dispatch(
                        dispatched,
                        lambda: self.builder(model, instructions, export_path),
                        export_path,
                        verdicts,
                        workdir,
                        deadline,
                    )
                    for r in dispatched:
                        if r.status == "done":
                            self._collect(r, verdicts)
            finally:
                for r in dispatched:
                    if r.proc is not None and r.proc.poll() is None:
                        _launcher().kill_group(r.proc, self.kill_grace)
                        if r.status == "pending":
                            r.stop("grading runner error")
                    for fh in r.files:
                        fh.close()
                    r.files = []
                if export_id is not None:
                    try:
                        self.exporter.release(export_id)
                    except Exception as exc:
                        self.notes.append(_clip(f"release {export_id}: {exc}"))
                shutil.rmtree(workdir, ignore_errors=True)

        rows = self._rows(runs, packet_contexts, no_contexts, self.base_matches_live)
        # A grade that could not leave appendix.json exits 2: a caller must
        # never read success when the file it reads next is missing.
        errors: List[str] = []
        if self.run_dir is not None:
            appendix = self.matched_appendix(runs, deadline_hit)
            # Appendix rows record what appendix.json delivered.
            try:
                _write_json_atomic(self.run_dir / APPENDIX, appendix)
            except OSError as exc:
                errors.append(_clip(f"{APPENDIX}: cannot write: {exc}"))
                appendix = {"skipped": f"{APPENDIX} not written"}
            rows += self._appendix_rows(appendix, self.base_matches_live)
        usage = dict(
            attempt_usage(
                [call for r in runs for call in r.calls()],
                self.matcher_calls,
                self.matcher_usage,
            ),
            usage_attempt=uuid.uuid4().hex,
        )
        rows = [dict(row, **usage) for row in rows]
        result: Dict[str, Any] = {
            "grading_id": self.grading_id,
            "seed": self.seed,
            "order": [{"packet": r.kind, "target": r.target} for r in dispatched],
            "runs": [self._run_line(r) for r in runs],
            "deadline_hit": deadline_hit,
            "base_matches_live": self.base_matches_live,
            "live_text_differs": self.live_text_differs,
            "diff_no_output": self.diff_no_output,
            "omitted": self._omitted(runs),
            "appendix": None
            if deadline_hit or self.cancelled
            else self._appendix(runs),
        }
        try:
            append_rows(self.ledger, rows)
        except OSError as exc:
            errors.append(_clip(f"{self.ledger}: cannot append: {exc}"))
        if errors:
            if self.notes:
                result["notes"] = self.notes
            result["error"] = "; ".join(errors)
            return result, 2
        if any(r.status in ("missing", "invalid") for r in runs):
            return result, 1
        return result, 0

    def _stop(self, deadline: float) -> Optional[str]:
        if self.cancelled:
            return f"cancelled ({self.cancelled})"
        if self.clock() >= deadline:
            return "grading deadline"
        return None

    def _spawn(
        self,
        r: _GradeRun,
        stem: Path,
        packet: str,
        build: Callable[[], Any],
        export_path: Path,
    ) -> None:
        """Start one grader on `packet`; `r` changes only once it runs."""
        packet_file = stem.with_suffix(".in")
        packet_file.write_text(packet, encoding="utf-8")
        spec = build()
        out_path = stem.with_suffix(".out")
        files: List[Any] = []
        try:
            for path, mode in (
                (packet_file, "rb"),
                (out_path, "wb"),
                (stem.with_suffix(".err"), "wb"),
            ):
                files.append(path.open(mode))
            proc = subprocess.Popen(
                spec.argv,
                cwd=str(spec.cwd or export_path),
                env=spec.env,
                stdin=files[0],
                stdout=files[1],
                stderr=files[2],
                start_new_session=True,
                close_fds=True,
            )
        except BaseException:
            for fh in files:
                fh.close()
            raise
        for fh in r.files:
            fh.close()
        r.proc, r.out_path, r.files = proc, out_path, files

    def _correct(
        self,
        r: _GradeRun,
        build: Callable[[], Any],
        export_path: Path,
        verdicts: List[str],
        workdir: Path,
        deadline: float,
    ) -> bool:
        """Start `r`'s one correction when its first answer earned one; True
        when it runs. A correction that cannot start is a note, and the first
        answer stands."""
        assert r.proc is not None and r.packet is not None and r.out_path is not None
        if r.correction or r.proc.returncode != 0 or self._stop(deadline):
            return False
        try:
            stdout = r.out_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        if not answered(stdout):
            return False
        _, why = parse_grader_output(stdout, r.packet.labels, verdicts)
        if why is None:
            return False
        reply = grader_reply(stdout)
        try:
            self._spawn(
                r,
                workdir / f"run-{r.index}-correction",
                correction_packet(r.packet.text, reply, why),
                build,
                export_path,
            )
        except Exception as exc:
            self.notes.append(_clip(f"correction of run {r.index}: {exc}"))
            return False
        r.correction, r.rejected_reason = True, why
        r.first_usage, r.first_models = envelope_usage(stdout), envelope_models(stdout)
        if self.run_dir is not None:
            path = self.run_dir / f"grader-{r.index}.rejected.json"
            kept = json.dumps({"reason": why, "reply": _first_bytes(reply)}, indent=1)
            try:
                write_private(path, (kept + "\n").encode("utf-8"))
                r.rejected_reply = path.name
            except OSError as exc:
                self.notes.append(_clip(f"rejected reply {path.name}: {exc}"))
        return True

    def _dispatch(
        self,
        runs: List[_GradeRun],
        build: Callable[[], Any],
        export_path: Path,
        verdicts: List[str],
        workdir: Path,
        deadline: float,
    ) -> bool:
        """Start every grader, poll to the end, sending each run its one
        correction as its first answer is rejected; True when the deadline
        hit."""
        for r in runs:
            assert r.packet is not None and r.index is not None
            if self._stop(deadline):
                break
            try:
                self._spawn(
                    r, workdir / f"run-{r.index}", r.packet.text, build, export_path
                )
            except Exception as exc:
                r.status, r.reason = "missing", _clip(f"spawn: {exc}")
        deadline_hit = False
        while True:
            live = [r for r in runs if r.proc is not None and r.status == "pending"]
            for r in live:
                assert r.proc is not None
                if r.proc.poll() is None:
                    continue
                ended = _iso(self.clock())
                if not self._correct(
                    r, build, export_path, verdicts, workdir, deadline
                ):
                    r.status, r.graded_at = "done", ended
            live = [r for r in live if r.status == "pending"]
            unstarted = [r for r in runs if r.proc is None and r.status == "pending"]
            if not live and not unstarted:
                break
            why = self._stop(deadline)
            if why:
                deadline_hit = why == "grading deadline"
                for r in live:
                    assert r.proc is not None
                    _launcher().kill_group(r.proc, self.kill_grace)
                for r in live + unstarted:
                    r.stop(why)
                break
            self.sleep(self.poll_s)
        return deadline_hit

    def _collect(self, r: _GradeRun, verdicts: List[str]) -> None:
        assert r.proc is not None and r.packet is not None and r.out_path is not None
        for fh in r.files:
            fh.close()
        r.files = []
        try:
            stdout: Optional[str] = r.out_path.read_text(
                encoding="utf-8", errors="replace"
            )
            unreadable = ""
        except OSError as exc:
            stdout, unreadable = None, _clip(f"output unreadable: {exc}")
        r.usage = envelope_usage(stdout)
        r.models = envelope_models(stdout)
        if r.correction:
            # Every model that graded this run; unknown when either call's is.
            r.models = (
                sorted({*r.first_models, *r.models})
                if r.first_models and r.models
                else None
            )
        if r.proc.returncode != 0:
            r.status, r.reason = "invalid", f"exit {r.proc.returncode}"
        elif stdout is None:
            r.status, r.reason = "invalid", unreadable
        else:
            arr, why = parse_grader_output(stdout, r.packet.labels, verdicts)
            if arr is not None:
                r.status, r.verdicts = "graded", arr
                return
            r.status, r.reason = "invalid", why
        # A model the CLI refuses ends here: the run is never sent to another.
        error = grader_error(stdout)
        if error:
            r.reason = _clip(f"{r.reason}: {error}")

        if self.run_dir is not None:
            path = self.run_dir / f"grader-{r.index}.stderr"
            try:
                with r.out_path.with_suffix(".err").open("rb") as fh:
                    size = fh.seek(0, os.SEEK_END)
                    fh.seek(max(0, size - STDERR_TAIL_BYTES))
                    tail = fh.read(STDERR_TAIL_BYTES)
                if tail:
                    write_private(path, tail)
                    r.stderr_tail = path.name
            except OSError as exc:
                self.notes.append(_clip(f"stderr tail {path.name}: {exc}"))
            reply = _first_bytes(grader_reply(stdout))
            path = self.run_dir / f"grader-{r.index}.reply"
            try:
                if reply:
                    write_private(path, reply.encode("utf-8"))
                    r.reply = path.name
            except OSError as exc:
                self.notes.append(_clip(f"grader reply {path.name}: {exc}"))

    # -- reporting

    def _rows(
        self,
        runs: List[_GradeRun],
        contexts: Dict[Tuple[str, Optional[str]], Dict[str, Optional[str]]],
        no_input_contexts: Dict[str, Optional[str]],
        base_matches_live: bool,
    ) -> List[Dict[str, Any]]:
        omitted = _snapshot().cites_omitted_path
        common = self._common(base_matches_live)
        rows: List[Dict[str, Any]] = []
        for r in runs:
            ctx = (
                dict(no_input_contexts)
                if r.status == "no-input"
                else contexts[(r.kind, r.target)]
            )
            head = dict(
                common,
                packet=r.kind,
                target=r.target,
                dispatch_index=r.index,
                status=r.status,
                stderr_tail=r.stderr_tail,
                reply=r.reply,
                correction=r.correction,
                rejected_reason=r.rejected_reason,
                rejected_reply=r.rejected_reply,
                grader_models=r.models,
                source_contexts=ctx,
            )
            # A graded run with no verdict objects still gets one row, so
            # every dispatched run leaves a status row.
            if r.status != "graded" or not r.verdicts:
                rows.append(
                    dict(
                        head,
                        reason=r.reason,
                        sources=None,
                        file=None,
                        line=None,
                        verdict=None,
                        evidence=None,
                        omitted_path=None,
                        issue=None,
                        recommended_fix=None,
                        rationale=None,
                        graded_at=r.graded_at,
                    )
                )
                continue
            for v in r.verdicts:
                file = v.get("file")
                rows.append(
                    dict(
                        head,
                        sources=v.get("sources"),
                        file=file,
                        line=v.get("line"),
                        verdict=v.get("verdict"),
                        evidence=v.get("evidence"),
                        omitted_path=isinstance(file, str) and omitted(file),
                        issue=v.get("issue"),
                        recommended_fix=v.get("recommended_fix"),
                        rationale=v.get("rationale"),
                        graded_at=r.graded_at,
                    )
                )
        return rows

    def _common(self, base_matches_live: bool) -> Dict[str, Any]:
        common: Dict[str, Any] = {
            "schema": 1,
            "trial_version": self.inp.trial_version,
            "host": self.inp.host,
            "run_id": self.inp.run_id,
            "grading_id": self.grading_id,
            "seed": self.seed,
            "pair_keys": {e.reviewer: e.pair_key for e in self.inp.enrolled},
            "base_matches_live": base_matches_live,
            "live_text_differs": self.live_text_differs,
            "diff_no_output": list(self.diff_no_output),
            "grader_cli_version": self.claude_version,
        }
        if self.has_reconciler:
            common["reconciler_model"] = self.inp.reconciler_model
        if self.recovered:
            common["recovered"] = True
        return common

    def _appendix_rows(
        self, appendix: Dict[str, Any], base_matches_live: bool
    ) -> List[Dict[str, Any]]:
        ungraded = appendix.get("ungraded")
        common = dict(
            self._common(base_matches_live),
            appendix=True,
            # Reviewers whose swap did not grade; null on a skip.
            ungraded=None if ungraded is None else [u["reviewer"] for u in ungraded],
        )
        # A skip, or an appendix that ran and kept nothing, is one row with
        # the finding fields null, so the rows tell it from one never run.
        if "skipped" in appendix or not appendix["findings"]:
            return [
                dict(
                    common,
                    skipped=appendix.get("skipped"),
                    raised_by=None,
                    file=None,
                    line=None,
                    issue=None,
                    recommended_fix=None,
                )
            ]
        return [dict(common, skipped=None, **f) for f in appendix["findings"]]

    def _run_line(self, r: _GradeRun) -> Dict[str, Any]:
        line: Dict[str, Any] = {
            "packet": r.kind,
            "target": r.target,
            "dispatch_index": r.index,
            "status": r.status,
        }
        if r.reason:
            line["reason"] = r.reason
        if r.stderr_tail:
            line["stderr_tail"] = r.stderr_tail
        if r.reply:
            line["reply"] = r.reply
        if r.correction:
            line["correction"] = True
            line["rejected_reason"] = r.rejected_reason
        if r.rejected_reply:
            line["rejected_reply"] = r.rejected_reply
        return line

    def _omitted(self, runs: List[_GradeRun]) -> Dict[str, int]:
        omitted = _snapshot().cites_omitted_path
        out: Dict[str, int] = {}
        for r in runs:
            if r.status != "graded":
                continue
            key = "base" if r.kind == "base" else f"swap:{r.target}"
            out[key] = sum(
                1
                for v in r.verdicts
                if isinstance(v.get("file"), str) and omitted(v["file"])
            )
        return out

    def _appendix(self, runs: List[_GradeRun]) -> Dict[str, Any]:
        labels = {e.reviewer: e.label for e in self.inp.enrolled}
        swap_high: Dict[str, List[Dict[str, Any]]] = {}
        for r in runs:
            if r.kind != "swap" or r.status != "graded" or r.target is None:
                continue
            label = labels[r.target]
            swap_high[r.target] = [
                v
                for v in r.verdicts
                if v.get("verdict") == "high" and label in (v.get("sources") or [])
            ]
        return {"swap_high": swap_high}

    def _cancel_reason(self) -> Optional[str]:
        return f"cancelled ({self.cancelled})" if self.cancelled else None

    def matched_appendix(
        self, runs: List[_GradeRun], deadline_hit: bool
    ) -> Dict[str, Any]:
        """appendix.json's object: {"grading_id", "findings", "ungraded"} or
        {"skipped"}."""
        try:
            findings = self._survivors(runs, deadline_hit)
        except AppendixSkip as skip:
            return {"skipped": skip.reason}
        except Exception as exc:  # recording, or anything unforeseen
            why = _clip(str(exc)) or type(exc).__name__
            return {"skipped": f"matcher failed: {why}"}
        return {
            "grading_id": self.grading_id,
            "findings": findings,
            "ungraded": self._ungraded(runs),
        }

    def _ungraded(self, runs: List[_GradeRun]) -> List[Dict[str, Any]]:
        """The enrolled reviewers whose swap did not grade, in enrollment
        order: their extra findings are unknown, not none."""
        swaps = {r.target: r for r in runs if r.kind == "swap"}
        return [
            {
                "reviewer": e.reviewer,
                "status": swaps[e.reviewer].status,
                "reason": swaps[e.reviewer].reason,
            }
            for e in self.inp.enrolled
            if swaps[e.reviewer].status != "graded"
        ]

    def _survivors(
        self, runs: List[_GradeRun], deadline_hit: bool
    ) -> List[Dict[str, Any]]:
        assert self.run_dir is not None
        why = self._cancel_reason()
        if why:
            raise AppendixSkip(why)
        if deadline_hit:
            raise AppendixSkip("grading deadline")
        live = read_live_findings(self.run_dir)
        model = self.matcher_model
        digest = (self.proto.get("models") or {}).get("matcher_prompt_sha256")
        if model is None:
            raise AppendixSkip("matcher not frozen")
        if not isinstance(digest, str) or not _HEX64_RE.match(digest):
            raise AppendixSkip("matcher not frozen")
        inner: MatcherBackend
        if self.matcher_backend is not None:
            inner = self.matcher_backend
        else:
            # Checked here too, so a grading that makes no call still checks.
            try:
                check_matcher_prompt(self.matcher_prompt, digest)
            except MatcherError as exc:
                raise AppendixSkip(_clip(f"matcher failed: {exc}"))
            inner = default_matcher_backend(
                model,
                digest,
                prompt_path=self.matcher_prompt,
                on_usage=self.matcher_usage.append,
                cancelled=self._cancel_reason,
            )

        def backend(input_obj: Dict[str, Any], timeout_s: float) -> str:
            # Counted, so a call that reported no usage reads as unknown.
            self.matcher_calls += 1
            return inner(input_obj, timeout_s)

        record = self._recorder(model, digest)

        def compare(
            a: List[Dict[str, Any]], b: List[Dict[str, Any]], purpose: str
        ) -> Tuple[List[Tuple[int, int]], List[int]]:
            return match(
                a,
                b,
                backend,
                record,
                self.deadline,
                self.clock,
                purpose,
                self._cancel_reason,
            )

        swap_high = self._appendix(runs)["swap_high"]
        base = next(
            (r for r in runs if r.kind == "base" and r.status == "graded"), None
        )
        survivors: List[Tuple[str, List[Dict[str, Any]]]] = []
        for e in self.inp.enrolled:
            if e.reviewer not in swap_high:
                continue
            a = swap_high[e.reviewer]
            # The diff-only sibling's findings, as the base run graded them.
            sibling = [
                v
                for v in (base.verdicts if base else [])
                if e.label in (v.get("sources") or [])
            ]
            _, unmatched = compare(a, live + sibling, f"live:{e.reviewer}")
            if unmatched:
                survivors.append((e.reviewer, [a[i] for i in unmatched]))

        # Merge across reviewers: one node per survivor, union-find on pairs.
        nodes = [
            (k, i) for k, (_, items) in enumerate(survivors) for i in range(len(items))
        ]
        parent = {n: n for n in nodes}

        def find(n: Tuple[int, int]) -> Tuple[int, int]:
            while parent[n] != n:
                parent[n] = parent[parent[n]]
                n = parent[n]
            return n

        for ki in range(len(survivors)):
            for kj in range(ki + 1, len(survivors)):
                pairs, _ = compare(survivors[ki][1], survivors[kj][1], "cross")
                for ai, bj in pairs:
                    ra, rb = find((ki, ai)), find((kj, bj))
                    if ra != rb:
                        # The earlier node stays the root: the representative.
                        lo, hi = sorted((ra, rb))
                        parent[hi] = lo
        # The last comparison may have ended on the deadline or a cancel.
        why = self._stop(self.deadline)
        if why:
            raise AppendixSkip(why)
        raised: Dict[Tuple[int, int], List[str]] = {}
        for n in nodes:
            raised.setdefault(find(n), []).append(survivors[n[0]][0])
        findings: List[Dict[str, Any]] = []
        for n in nodes:
            if find(n) != n:
                continue
            rep = survivors[n[0]][1][n[1]]
            findings.append(
                {
                    "file": rep.get("file"),
                    "line": rep.get("line"),
                    "issue": rep.get("issue"),
                    "recommended_fix": rep.get("recommended_fix"),
                    "raised_by": sorted(set(raised[n])),
                }
            )
        return findings

    def _recorder(self, model: str, digest: str) -> MatcherRecord:
        assert self.run_dir is not None
        path = self.run_dir / MATCHER_LOG
        calls = [0]

        def record(
            purpose: str,
            input_obj: Dict[str, Any],
            output: Optional[str],
            error: Optional[str],
        ) -> None:
            calls[0] += 1
            entry: Dict[str, Any] = {
                "grading_id": self.grading_id,
                "call": calls[0],
                "purpose": purpose,
                "model": model,
                "prompt_sha256": digest,
                "input": input_obj,
                "output": output,
            }
            if error is not None:
                entry["error"] = error
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, sort_keys=True) + "\n")

        return record


_SNAPSHOT_MOD: Optional[Any] = None


def _snapshot() -> Any:
    """co-review-snapshot.py, loaded once by path for cites_omitted_path."""
    global _SNAPSHOT_MOD
    if _SNAPSHOT_MOD is None:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "co_review_snapshot_for_grade", SNAPSHOT
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _SNAPSHOT_MOD = mod
    return _SNAPSHOT_MOD


_CLASSIFY_MOD: Optional[Any] = None


def _classify() -> Any:
    """coreview_classify.py, loaded once by path for VERDICT_RE and its
    finding test."""
    global _CLASSIFY_MOD
    if _CLASSIFY_MOD is None:
        spec = importlib.util.spec_from_file_location(
            "coreview_classify_for_grade", CLASSIFY
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _CLASSIFY_MOD = mod
    return _CLASSIFY_MOD


@contextlib.contextmanager
def _cancellable(g: Grading) -> Iterator[None]:
    """SIGTERM, SIGINT and SIGHUP cancel `g` while the block runs, when it
    runs on the main thread: graders are killed and the export released."""

    def on_signal(signum: int, _frame: Any) -> None:
        g.cancelled = signal.Signals(signum).name

    old: Dict[signal.Signals, Any] = {}
    try:
        for sig in CANCEL_SIGNALS:
            old[sig] = signal.signal(sig, on_signal)
    except ValueError:  # not the main thread
        pass
    try:
        yield
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


def run_grading(
    inp: GradeInput,
    proto: Dict[str, Any],
    exporter: Any,
    plugin_root: Path,
    builder: GraderBuilder = default_grader_command,
    ledger: Optional[Path] = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    poll_s: float = POLL_S,
    seed: Optional[int] = None,
    kill_grace: Optional[float] = None,
    run_dir: Optional[Path] = None,
    matcher_backend: Optional[MatcherBackend] = None,
    gradings: Optional[Path] = None,
) -> Tuple[Dict[str, Any], int]:
    """Grade one review; returns (the stdout object, the exit code). SIGTERM,
    SIGINT and SIGHUP are handled for the run's duration when it runs on the
    main thread: graders are killed and the export released. With run_dir,
    the appendix is matched (the real matcher unless matcher_backend is
    given) and written to run_dir/appendix.json on every path."""
    g = Grading(
        inp,
        proto,
        exporter,
        builder,
        plugin_root,
        ledger if ledger is not None else rows_path(),
        clock,
        sleep,
        poll_s,
        seed,
        _launcher().KILL_GRACE_S if kill_grace is None else kill_grace,
        run_dir,
        matcher_backend,
        gradings,
    )
    with _cancellable(g):
        return g.run()


def recover_grading(
    manifest: Dict[str, Any],
    packet_bytes: Dict[int, bytes],
    indices: List[int],
    proto: Dict[str, Any],
    exporter: Any,
    plugin_root: Path,
    builder: GraderBuilder = default_grader_command,
    ledger: Optional[Path] = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
    poll_s: float = POLL_S,
    kill_grace: Optional[float] = None,
    gradings: Optional[Path] = None,
) -> Tuple[Dict[str, Any], int]:
    """Re-run the manifest's runs at `indices` through the grading path, under
    the original grading_id and seed, with each run's stored packet bytes, a
    fresh `--purpose grader` export of the manifest's capture (`exporter`),
    and no wait for children. The grader is the manifest's `grader_model`,
    whatever the protocol names now; a manifest written before that field uses
    the protocol's. A run whose bytes are absent or do not match the
    manifest's sha256 is not dispatched: its run line is status "lost". Rows
    are appended with `recovered: true`. Returns (result, code) like
    run_grading: 0 when every given run graded, 1 otherwise, 2 when the
    append failed."""
    labels = list(manifest["runs"][0]["labels"]) if manifest["runs"] else []
    inp = GradeInput(
        trial_version=manifest["trial_version"],
        run_id=manifest["run_id"],
        host=manifest["host"],
        capture=manifest["capture"],
        # Only the identity fields are read on this path: the packets are the
        # stored ones, and no child is read or waited on.
        diff="",
        sources=[{"label": lab, "findings": ""} for lab in labels],
        enrolled=[
            Enrolled(e["reviewer"], e["label"], dict(e["pair_key"]), Path("/"))
            for e in manifest["enrolled"]
        ],
        reconciler_model=manifest.get("reconciler_model"),
    )
    g = Grading(
        inp,
        proto,
        exporter,
        builder,
        plugin_root,
        ledger if ledger is not None else rows_path(),
        clock,
        sleep,
        poll_s,
        manifest["seed"],
        _launcher().KILL_GRACE_S if kill_grace is None else kill_grace,
        gradings=gradings,
    )
    g.grading_id = manifest["grading_id"]
    g.recovered = True
    g.has_reconciler = "reconciler_model" in manifest
    g.base_matches_live = bool(manifest.get("base_matches_live", True))
    g.live_text_differs = manifest.get("live_text_differs")
    g.diff_no_output = list(manifest.get("diff_no_output") or [])
    by_index = {r["dispatch_index"]: r for r in manifest["runs"]}
    runs: List[_GradeRun] = []
    packets: List[Packet] = []
    lost: List[Dict[str, Any]] = []
    for i in sorted(set(indices)):
        m = by_index.get(i)
        data = packet_bytes.get(i)
        why = None
        if m is None:
            why = "not in the grading record"
        elif data is None:
            why = "packet gone"
        elif sha256_hex(data) != m["sha256"]:
            why = "packet digest mismatch"
        if why is not None:
            lost.append(
                {
                    "packet": m["packet"] if m else None,
                    "target": m["target"] if m else None,
                    "dispatch_index": i,
                    "status": "lost",
                    "reason": why,
                }
            )
            continue
        assert m is not None and data is not None
        pk = Packet(
            m["packet"],
            m["target"],
            data.decode("utf-8"),
            list(m["labels"]),
            dict(m["contexts"]),
            list(m["labels_with_findings"]),
        )
        packets.append(pk)
        runs.append(_GradeRun(i, pk, pk.kind, pk.target))
    if not runs:
        result: Dict[str, Any] = {
            "grading_id": g.grading_id,
            "seed": g.seed,
            "recovered": True,
            "runs": lost,
        }
        return result, 1 if lost else 0
    model, verdicts, grading_s, instructions = g.config()
    model = manifest.get("grader_model", model)
    with _cancellable(g):
        result, code = g.execute(
            runs, packets, model, verdicts, instructions, clock() + grading_s
        )
    result["recovered"] = True
    result["runs"] = result["runs"] + lost
    if g.notes:
        result["notes"] = g.notes
    if lost and code == 0:
        code = 1
    return result, code
