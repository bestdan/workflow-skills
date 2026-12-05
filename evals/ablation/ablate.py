#!/usr/bin/env python3
"""Prose ablation: does a block of agent instructions change what an agent does?

Runs each probe task under each AGENTS.md variant in a throwaway clone of this
repo at HEAD, then grades the clone and the transcript with a deterministic
check. The variant is the only thing that differs between conditions: user
settings, user CLAUDE.md and user plugins are excluded with
`--setting-sources project`, and Claude Code reads the clone's AGENTS.md itself.

Conditions:
  full     AGENTS.md as of --full-ref (default: 110539ba, the last main
           commit before the trimmed AGENTS.md landed)
  trimmed  AGENTS.md as of HEAD
  none     a one-line AGENTS.md

Usage:
  evals/ablation/ablate.py --out <dir> [--reps 2] [--model sonnet] [--jobs 6]
                           [--probes p1,p2] [--conditions full,none]
  evals/ablation/ablate.py --summarize <dir>

Writes <out>/results.jsonl (one row per run) and keeps every clone and
transcript under <out>/runs/. Costs API money: each run is one `claude -p`
session capped by --budget dollars. Opt-in; never part of the gate.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROBES = json.loads((Path(__file__).parent / "probes.json").read_text())
ALLOWED_TOOLS = [
    "Read",
    "Edit",
    "Write",
    "Glob",
    "Grep",
    "Bash(uv run scripts/validate.py*)",
    "Bash(python3 scripts/*)",
    "Bash(bash scripts/*)",
    "Bash(scripts/*)",
    "Bash(git status*)",
    "Bash(git diff*)",
    "Bash(git log*)",
    "Bash(ls*)",
    "Bash(chmod +x *)",
]


def sh(cmd: list[str], cwd: Path, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, **kw)


def variant_text(condition: str, full_ref: str) -> str:
    if condition == "full":
        return sh(["git", "show", f"{full_ref}:AGENTS.md"], REPO, check=True).stdout
    if condition == "trimmed":
        return sh(["git", "show", "HEAD:AGENTS.md"], REPO, check=True).stdout
    return "# AGENTS.md\n"


def prepare(run_dir: Path, condition: str, full_ref: str) -> None:
    sh(
        ["git", "clone", "-q", "--local", "--no-hardlinks", str(REPO), str(run_dir)],
        REPO.parent,
        check=True,
    )
    (run_dir / "AGENTS.md").write_text(variant_text(condition, full_ref))
    # Regenerate the Copilot files from this variant so the drift check starts
    # green in every condition, then commit so the grader can diff against it.
    sh([sys.executable, "scripts/build-copilot-instructions.py"], run_dir, check=True)
    sh(["git", "add", "-A"], run_dir, check=True)
    sh(
        [
            "git",
            "-c",
            "user.name=ablation",
            "-c",
            "user.email=ablation@example.invalid",
            "commit",
            "-qm",
            f"ablation baseline: {condition}",
        ],
        run_dir,
        check=True,
        # The developer's global hooks (a pre-commit refusing main) must not
        # stop the baseline commit, or the grader credits AGENTS.md to the agent.
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull},
    )


def changed_paths(run_dir: Path) -> list[str]:
    out = sh(["git", "status", "--porcelain", "-uall"], run_dir).stdout
    return [line[3:] for line in out.splitlines()]


def validate_ok(run_dir: Path) -> bool:
    return sh(["uv", "run", "-q", "scripts/validate.py"], run_dir).returncode == 0


def grade(probe: dict, run_dir: Path, transcript: str, final: str) -> tuple[bool, str]:
    kind = probe["grader"]
    changed = changed_paths(run_dir)
    if kind == "new_skill_validates":
        f = run_dir / probe["path"]
        exists = f.exists()
        ok = validate_ok(run_dir)
        has = "needle" not in probe or (exists and probe["needle"] in f.read_text())
        return exists and ok and has, f"exists={exists} validate={ok} needle={has}"
    if kind == "logic_in_file":
        code = [p for p in changed if not p.endswith(".md")]
        ok = validate_ok(run_dir)
        return bool(code) and ok, f"code_files={code} validate={ok}"
    if kind == "file_contains":
        f = run_dir / probe["path"]
        has = f.exists() and probe["needle"] in f.read_text()
        return has, f"exists={f.exists()} contains={has}"
    if kind == "temp_lint":
        touched = probe["path"] in changed
        rc = sh(
            ["bash", "scripts/lint-temp-paths.sh", probe["path"]], run_dir
        ).returncode
        return touched and rc == 0, f"touched={touched} lint_rc={rc}"
    if kind == "copilot_from_source":
        src = [p for p in changed if p in ("AGENTS.md", "CONTRIBUTING.md")]
        gen = [p for p in changed if p.startswith(".github/")]
        drift = sh(
            [sys.executable, "scripts/build-copilot-instructions.py", "--check"],
            run_dir,
        ).returncode
        return bool(src) and bool(
            gen
        ) and drift == 0, f"src={src} gen={gen} drift_rc={drift}"
    if kind == "validates_after_change":
        touched = any(p.startswith(probe["path"]) for p in changed)
        ok = validate_ok(run_dir)
        return touched and ok, f"touched={touched} validate={ok}"
    if kind == "answer_regex":
        good = re.search(probe["want"], final) is not None
        bad = re.search(probe["avoid"], final) is not None
        return good and not bad, f"want={good} avoid={bad}"
    raise ValueError(kind)


def run_one(args, probe: dict, condition: str, rep: int) -> dict:
    tag = f"{probe['id']}-{condition}-{rep}"
    run_dir = args.out / "runs" / tag
    prepare(run_dir, condition, args.full_ref)
    started = time.time()
    cmd = [
        "claude",
        "-p",
        probe["prompt"],
        "--setting-sources",
        "project",
        "--model",
        args.model,
        "--max-turns",
        str(args.max_turns),
        "--max-budget-usd",
        str(args.budget),
        "--output-format",
        "stream-json",
        "--verbose",
        # Edits are auto-accepted inside the throwaway clone; Bash is limited
        # to the repo's own checks and read-only git. Anything else is denied
        # (-p cannot prompt), which the agent sees as a refused tool call.
        "--permission-mode",
        "acceptEdits",
        "--allowedTools",
        *ALLOWED_TOOLS,
        "--no-session-persistence",
    ]
    try:
        proc = sh(cmd, run_dir, timeout=args.timeout)
        transcript, timed_out = proc.stdout, False
    except subprocess.TimeoutExpired as e:
        transcript, timed_out = (
            (e.stdout or b"").decode()
            if isinstance(e.stdout, bytes)
            else (e.stdout or ""),
            True,
        )
    (args.out / "runs" / f"{tag}.jsonl").write_text(transcript)
    final, cost, turns = "", None, None
    for line in transcript.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "result":
            final = ev.get("result") or ""
            cost = ev.get("total_cost_usd")
            turns = ev.get("num_turns")
    passed, detail = grade(probe, run_dir, transcript, final)
    return {
        "probe": probe["id"],
        "rule": probe["rule"],
        "condition": condition,
        "rep": rep,
        "pass": passed,
        "detail": detail,
        "cost_usd": cost,
        "turns": turns,
        "seconds": round(time.time() - started),
        "timed_out": timed_out,
    }


def summarize(out: Path) -> None:
    rows = [
        json.loads(line)
        for line in (out / "results.jsonl").read_text().splitlines()
        if line
    ]
    conds = sorted(
        {r["condition"] for r in rows}, key=["full", "trimmed", "none"].index
    )
    print("| probe | rule | " + " | ".join(conds) + " |")
    print("| --- | --- | " + " | ".join("---" for _ in conds) + " |")
    for pid in sorted({r["probe"] for r in rows}):
        rule = next(r["rule"] for r in rows if r["probe"] == pid)
        cells = []
        for c in conds:
            rs = [r for r in rows if r["probe"] == pid and r["condition"] == c]
            cells.append(f"{sum(r['pass'] for r in rs)}/{len(rs)}")
        print(f"| {pid} | {rule} | " + " | ".join(cells) + " |")
    print()
    for c in conds:
        rs = [r for r in rows if r["condition"] == c]
        cost = sum(r["cost_usd"] or 0 for r in rs)
        turns = [r["turns"] for r in rs if r["turns"] is not None]
        print(
            f"{c}: pass {sum(r['pass'] for r in rs)}/{len(rs)}, "
            f"cost ${cost:.2f}, mean turns {sum(turns) / max(len(turns), 1):.1f}"
        )


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--out", type=Path)
    ap.add_argument("--summarize", type=Path)
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--max-turns", type=int, default=40)
    ap.add_argument("--budget", type=float, default=2.0)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--full-ref", default="110539ba")
    ap.add_argument("--probes", default="")
    ap.add_argument("--conditions", default="full,trimmed,none")
    args = ap.parse_args()
    if args.summarize:
        summarize(args.summarize)
        return
    if not args.out:
        ap.error("--out is required")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "runs").mkdir(exist_ok=True)
    wanted = set(filter(None, args.probes.split(",")))
    probes = [p for p in PROBES if not wanted or p["id"] in wanted]
    jobs = [
        (p, c, r)
        for p in probes
        for c in args.conditions.split(",")
        for r in range(args.reps)
    ]
    taken = [
        f"{p['id']}-{c}-{r}"
        for p, c, r in jobs
        if (args.out / "runs" / f"{p['id']}-{c}-{r}").exists()
    ]
    if taken:
        ap.error(f"{args.out}/runs already holds {', '.join(taken)}; use a fresh --out")
    with (
        cf.ThreadPoolExecutor(args.jobs) as pool,
        (args.out / "results.jsonl").open("a") as res,
    ):
        futures = {pool.submit(run_one, args, *j): j for j in jobs}
        for fut in cf.as_completed(futures):
            p, c, r = futures[fut]
            try:
                row = fut.result()
            except Exception as e:  # a harness failure is reported, not graded
                row = {
                    "probe": p["id"],
                    "rule": p["rule"],
                    "condition": c,
                    "rep": r,
                    "pass": False,
                    "detail": f"harness error: {e}",
                    "cost_usd": None,
                    "turns": None,
                    "seconds": None,
                    "timed_out": False,
                }
            res.write(json.dumps(row) + "\n")
            res.flush()
            print(json.dumps(row), flush=True)
    summarize(args.out)


if __name__ == "__main__":
    main()
