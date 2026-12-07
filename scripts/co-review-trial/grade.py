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
   A reviewer whose repo child never produced a `.out` (or never reached a
   `.done`) gets no swap run, only a `no-input` row. A diff child with no
   `.out` (or no `.done`) keeps that label's live findings in every packet,
   so the base packet stays the live packet, and every row of the grading
   names the label in `diff_no_output`.
4. The grader export: co-review-snapshot.py `export --purpose grader` of the
   capture, under the base policy, leased to this process and released in a
   `finally`.
5. Dispatch: the packets are shuffled with random.Random(seed), seed from
   secrets.randbits(64), and every grader is started at once in its own
   session, its packet on stdin, its cwd the export. At the deadline every
   unfinished grader's group is killed and its run is `missing`. SIGTERM,
   SIGINT or SIGHUP do the same with reason `cancelled (<signal>)`.
6. Each finished grader's output is validated (`graded`, else `invalid`), and
   every row of the grading is appended under one lock. The rows file is only
   ever appended to: nothing here reads it, or anything else under
   $HOME/.claude/co-review/.

The packet carries the diff and each source's findings under its neutral
label, nothing else: no arm, command, export path, read log, timing or
identity. The grader's instructions come from agents/co-review-reconciler.md
at the installed plugin version and travel in the system prompt, not the
packet.
"""

from __future__ import annotations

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
from typing import Any, Callable, Dict, List, Optional, Pattern, Tuple

WAIT_MARGIN_S = 60.0
POLL_S = 0.05
REASON_MAX = 200
CANCEL_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
RECONCILER = Path("agents") / "co-review-reconciler.md"
INSTRUCTION_SECTIONS = ("## What you return", "## How to judge")
WORKDIR_LINE = (
    "The code under review is the current working directory. Read it with "
    "your file tools to check each finding's premises."
)
SNAPSHOT = Path(__file__).resolve().parents[1] / "co-review-snapshot.py"


class GradeError(Exception):
    """Bad input or setup; the caller exits 2."""


# --- input -------------------------------------------------------------------


@dataclass
class Enrolled:
    reviewer: str
    label: str
    pair_key: Dict[str, str]
    launch_dir: Path


@dataclass
class GradeInput:
    trial_version: str
    run_id: str
    host: str
    capture: str
    diff: str
    sources: List[Dict[str, str]]
    enrolled: List[Enrolled]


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
    live = data.get("live")
    if not isinstance(live, dict):
        raise GradeError("grade.json: live must be an object")
    diff = _text(live, "diff", "grade.json live")
    raw_sources = live.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise GradeError("grade.json: live.sources must be a non-empty list")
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
        if label not in labels:
            raise GradeError(f"{where}: label {label!r} is not a live label")
        if any(e.reviewer == reviewer for e in enrolled):
            raise GradeError(f"{where}: duplicate reviewer {reviewer!r}")
        if any(e.label == label for e in enrolled):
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
        if not Path(launch).is_dir():
            raise GradeError(f"{where}: launch_dir {launch} does not exist")
        enrolled.append(Enrolled(reviewer, label, dict(pk), Path(launch)))
    return GradeInput(
        trial_version=proto["trial_version"],
        run_id=run_id,
        host=host,
        capture=capture,
        diff=diff,
        sources=sources,
        enrolled=enrolled,
    )


# --- packets (pure) ----------------------------------------------------------


@dataclass
class Packet:
    kind: str  # "base" | "swap"
    target: Optional[str]  # the swapped reviewer, None for base
    text: str
    labels: List[str]
    contexts: Dict[str, Optional[str]]  # label -> "diff" | "repo" | None


def arm_section(raw: Any) -> str:
    """The findings text of one arm, from its run-dir `.out`. The one function
    for both diff.out and repo.out, so the two arms reach a grader in the same
    form: the bytes decoded as UTF-8 (undecodable bytes replaced), nothing
    else changed."""
    if isinstance(raw, str):
        return raw
    return bytes(raw).decode("utf-8", "replace")


def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def render_packet(diff: str, sources: List[Dict[str, str]]) -> str:
    """The packet a reconciler reads: the change, then each source's findings
    under its label, in position order."""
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
    each enrolled section is {"reviewer", "label", "diff": str, "repo":
    str | None}. Labels and positions never change."""
    by_label = {e["label"]: e for e in enrolled_sections}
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
    packets = [
        Packet(
            "base", None, render_packet(live["diff"], base_sources), labels, base_ctx
        )
    ]
    for ent in enrolled_sections:
        if ent.get("repo") is None:
            continue
        swapped = [
            dict(s, findings=ent["repo"]) if s["label"] == ent["label"] else s
            for s in base_sources
        ]
        ctx = dict(base_ctx)
        ctx[ent["label"]] = "repo"
        packets.append(
            Packet(
                "swap",
                ent["reviewer"],
                render_packet(live["diff"], swapped),
                list(labels),
                ctx,
            )
        )
    return packets


# --- the grader --------------------------------------------------------------


def grader_instructions(plugin_root: Path) -> str:
    """The reconciler body's "What you return" and "How to judge" sections,
    read at run time from the installed plugin, plus the working-dir line."""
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
    out.append(WORKDIR_LINE)
    return "\n\n".join(out) + "\n"


def default_grader_command(model: str, instructions: str, export_path: Path) -> Any:
    """Headless Claude, read-only and confined to the grader export.
    `--restricted` drops Bash and confines the file tools to the working
    directory; the packet arrives on stdin."""
    from_launcher = _launcher()
    return from_launcher.ChildSpec(
        argv=[
            "claude",
            "-p",
            "--model",
            model,
            "--restricted",
            "--strict-mcp-config",
            "--tools",
            "Read,Glob,Grep",
            "--no-session-persistence",
            "--output-format",
            "json",
            "--append-system-prompt",
            instructions,
        ],
        cwd=export_path,
    )


GraderBuilder = Callable[[str, str, Path], Any]

_FENCE_RE = re.compile(r"^```[A-Za-z]*\s*\n(.*)\n```\s*$", re.S)


def parse_grader_output(
    stdout: str, labels: List[str], verdicts: List[str]
) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str]]:
    """(verdict objects, None) or (None, why it is invalid)."""
    try:
        envelope = json.loads(stdout)
    except ValueError:
        return None, "output is not JSON"
    if not isinstance(envelope, dict) or not isinstance(envelope.get("result"), str):
        return None, "output has no result string"
    if envelope.get("is_error") is True:
        return None, "the grader reported an error"
    result = envelope["result"].strip()
    m = _FENCE_RE.match(result)
    if m:
        result = m.group(1).strip()
    try:
        arr = json.loads(result)
    except ValueError:
        return None, "result is not a JSON array"
    if not isinstance(arr, list):
        return None, "result is not a JSON array"
    for i, obj in enumerate(arr):
        if not isinstance(obj, dict):
            return None, f"verdict {i} is not an object"
        if obj.get("verdict") not in verdicts:
            return None, f"verdict {i} has an unknown verdict"
        srcs = obj.get("sources")
        if (
            not isinstance(srcs, list)
            or not srcs
            or not all(isinstance(s, str) and s in labels for s in srcs)
        ):
            return None, f"verdict {i} has sources outside the packet"
    return arr, None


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
    files: List[Any] = field(default_factory=list)
    graded_at: Optional[str] = None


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
    """The arm's section, or None when the child has no `.done` or no `.out`
    (it never ran, or is still running)."""
    if not (launch_dir / f"{child}.done").is_file():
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
        self.cancelled: Optional[str] = None
        self.grading_id = uuid.uuid4().hex
        self.notes: List[str] = []
        self.diff_no_output: List[str] = []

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

    def run(self) -> Tuple[Dict[str, Any], int]:
        model = (self.proto.get("models") or {}).get("grader")
        verdicts = (self.proto.get("grade_mapping") or {}).get("labels")
        if not isinstance(model, str) or not model:
            raise GradeError("the protocol has no models.grader")
        if not isinstance(verdicts, list) or not verdicts:
            raise GradeError("the protocol has no grade_mapping.labels")
        grading_s = self._deadline_s("grading_deadline_seconds")
        self._deadline_s("shared_deadline_seconds")  # checked before any wait
        instructions = grader_instructions(self.plugin_root)

        self.wait_for_children(self.clock())
        deadline = self.clock() + grading_s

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
                # The live findings stand in, so the base packet stays the
                # live packet; every row names the label in diff_no_output.
                diff_no_output.append(e.label)
                diff = live_by_label[e.label]
            sections.append(
                {
                    "reviewer": e.reviewer,
                    "label": e.label,
                    "diff": diff,
                    "repo": read_arm(e.launch_dir, "repo"),
                    "repo_done": repo_done,
                }
            )
        self.diff_no_output = [
            s["label"] for s in self.inp.sources if s["label"] in diff_no_output
        ]
        mismatched = [
            s["label"] for s in sections if s["diff"] != live_by_label[s["label"]]
        ]
        base_matches_live = not mismatched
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
        dispatched = [r for r in runs if r.packet is not None]
        packet_contexts = {(p.kind, p.target): p.contexts for p in packets}
        # A run that never happened offered no arm to anyone.
        no_contexts: Dict[str, Optional[str]] = {
            s["label"]: None for s in self.inp.sources
        }

        export_id: Optional[str] = None
        workdir = Path(tempfile.mkdtemp(prefix="co-review-grade-"))
        deadline_hit = False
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
                    dispatched, export_path, model, instructions, workdir, deadline
                )
                for r in dispatched:
                    if r.status == "done":
                        self._collect(r, verdicts)
        finally:
            for r in dispatched:
                if r.proc is not None and r.proc.poll() is None:
                    _launcher().kill_group(r.proc, self.kill_grace)
                    if r.status == "pending":
                        r.status, r.reason = "missing", "grading runner error"
                for fh in r.files:
                    fh.close()
                r.files = []
            if export_id is not None:
                try:
                    self.exporter.release(export_id)
                except Exception as exc:
                    self.notes.append(_clip(f"release {export_id}: {exc}"))
            shutil.rmtree(workdir, ignore_errors=True)

        rows = self._rows(runs, packet_contexts, no_contexts, base_matches_live)
        result: Dict[str, Any] = {
            "grading_id": self.grading_id,
            "seed": self.seed,
            "order": [{"packet": r.kind, "target": r.target} for r in dispatched],
            "runs": [self._run_line(r) for r in runs],
            "deadline_hit": deadline_hit,
            "base_matches_live": base_matches_live,
            "diff_no_output": self.diff_no_output,
            "omitted": self._omitted(runs),
            "appendix": None
            if deadline_hit or self.cancelled
            else self._appendix(runs),
        }
        if self.notes:
            result["notes"] = self.notes
        try:
            append_rows(self.ledger, rows)
        except OSError as exc:
            result["error"] = _clip(f"{self.ledger}: cannot append: {exc}")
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

    def _dispatch(
        self,
        runs: List[_GradeRun],
        export_path: Path,
        model: str,
        instructions: str,
        workdir: Path,
        deadline: float,
    ) -> bool:
        """Start every grader, poll to the end; True when the deadline hit."""
        for r in runs:
            assert r.packet is not None and r.index is not None
            if self._stop(deadline):
                break
            stem = workdir / f"run-{r.index}"
            packet_file = stem.with_suffix(".in")
            try:
                packet_file.write_text(r.packet.text, encoding="utf-8")
                spec = self.builder(model, instructions, export_path)
                r.out_path = stem.with_suffix(".out")
                out = r.out_path.open("wb")
                r.files.append(out)
                inp = packet_file.open("rb")
                r.files.append(inp)
                r.proc = subprocess.Popen(
                    spec.argv,
                    cwd=str(spec.cwd or export_path),
                    env=spec.env,
                    stdin=inp,
                    stdout=out,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True,
                )
            except Exception as exc:
                r.status, r.reason = "missing", _clip(f"spawn: {exc}")
        deadline_hit = False
        while True:
            live = [r for r in runs if r.proc is not None and r.status == "pending"]
            for r in live:
                assert r.proc is not None
                if r.proc.poll() is not None:
                    r.status = "done"
                    r.graded_at = _iso(self.clock())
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
                    r.status, r.reason = "missing", why
                break
            self.sleep(self.poll_s)
        return deadline_hit

    def _collect(self, r: _GradeRun, verdicts: List[str]) -> None:
        assert r.proc is not None and r.packet is not None and r.out_path is not None
        for fh in r.files:
            fh.close()
        r.files = []
        if r.proc.returncode != 0:
            r.status, r.reason = "invalid", f"exit {r.proc.returncode}"
            return
        try:
            stdout = r.out_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            r.status, r.reason = "invalid", _clip(f"output unreadable: {exc}")
            return
        arr, why = parse_grader_output(stdout, r.packet.labels, verdicts)
        if arr is None:
            r.status, r.reason = "invalid", why
            return
        r.status, r.verdicts = "graded", arr

    # -- reporting

    def _rows(
        self,
        runs: List[_GradeRun],
        contexts: Dict[Tuple[str, Optional[str]], Dict[str, Optional[str]]],
        no_input_contexts: Dict[str, Optional[str]],
        base_matches_live: bool,
    ) -> List[Dict[str, Any]]:
        omitted = _snapshot().cites_omitted_path
        common = {
            "schema": 1,
            "trial_version": self.inp.trial_version,
            "host": self.inp.host,
            "run_id": self.inp.run_id,
            "grading_id": self.grading_id,
            "seed": self.seed,
            "pair_keys": {e.reviewer: e.pair_key for e in self.inp.enrolled},
            "base_matches_live": base_matches_live,
            "diff_no_output": list(self.diff_no_output),
        }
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
                source_contexts=ctx,
            )
            if r.status != "graded":
                rows.append(
                    dict(
                        head,
                        reason=r.reason,
                        sources=None,
                        file=None,
                        line=None,
                        verdict=None,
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
                        omitted_path=isinstance(file, str) and omitted(file),
                        issue=v.get("issue"),
                        recommended_fix=v.get("recommended_fix"),
                        rationale=v.get("rationale"),
                        graded_at=r.graded_at,
                    )
                )
        return rows

    def _run_line(self, r: _GradeRun) -> Dict[str, Any]:
        line: Dict[str, Any] = {
            "packet": r.kind,
            "target": r.target,
            "status": r.status,
        }
        if r.reason:
            line["reason"] = r.reason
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
) -> Tuple[Dict[str, Any], int]:
    """Grade one review; returns (the stdout object, the exit code). SIGTERM,
    SIGINT and SIGHUP are handled for the run's duration when it runs on the
    main thread: graders are killed and the export released."""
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
    )

    def on_signal(signum: int, _frame: Any) -> None:
        g.cancelled = signal.Signals(signum).name

    old: Dict[signal.Signals, Any] = {}
    try:
        for sig in CANCEL_SIGNALS:
            old[sig] = signal.signal(sig, on_signal)
    except ValueError:  # not the main thread
        pass
    try:
        return g.run()
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)
