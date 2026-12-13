#!/usr/bin/env python3
"""Race real pushes at a reservation-store remote and check that the store
reads every lost race as a race.

  co-review-trial-race-check.py --remote URL [--workers N] [--rounds R]
                                [--allow-nonempty] [--keep] [--json]

The store retries a push only when git reports that another host won: a
client-side `[rejected]` (the remote had already moved when the push
started), or a `[remote rejected]` whose reason is one of git's exact race
wordings (store.RACE_REASONS, store.RACE_REASON_RE). Every other refusal is
an `error`. That split was checked against a local bare repo only; this
script checks it against a real remote, such as the GitHub store repo,
before the trial counts on it. Run it unsandboxed on a host that can push
to the remote.

Each simulated host is its own state root under a temp dir, with its own
clone and store.lock, so the hosts race exactly as separate machines do.

## Phases

- push: R rounds. In each, N hosts fetch the same tip, build a commit on it,
  meet at a barrier and push at once. Exactly one must win. Every loser's
  stderr goes through store.push_failure, which must call it a race. Each
  loser is also sorted by where git saw the loss: `client` (`[rejected]`,
  the push saw the moved tip in the ref advertisement) or `server`
  (`[remote rejected]`, both pushes passed the advertisement and the
  remote's own ref update refused one). Only a `server` loss exercises the
  remote's wording, so a run with none is inconclusive, not a pass.
- reserve: N hosts reserve N different pairs at once through
  GitStore.reserve, then all N reserve one shared pair at once. The first
  must give N `reserved` outcomes at positions 1..N; the second one
  `reserved` and N-1 `existing`, all at the same position. A fresh read of
  the store must then hold exactly N+1 reserve events.

Everything is written under `pairs/race-check-<stamp>/`, with a random HMAC
key, so nothing it writes is a trial pair. It refuses a remote whose `main`
holds any other path (a store already in use) unless `--allow-nonempty`, and
the co-review ledger remote ($CO_REVIEW_LEDGER_REMOTE) always. Its commits
stay in the remote's history.

## Exit codes

0 pass. 1 fail: a loser was not read as a race, a round did not have
exactly one winner, or the store ended inconsistent. 2 usage or setup
error, including a refused remote. 3 inconclusive: nothing failed, but no
round produced a `server` loss; raise --workers or --rounds and run again.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

STORE = Path(__file__).resolve().parent / "co-review-trial" / "store.py"
STATUS_RE = re.compile(r"^[ \t]*![ \t]+\[(remote rejected|rejected)\][^\n]*$", re.M)
BARRIER_TIMEOUT_S = 300.0


def load_store() -> Any:
    spec = importlib.util.spec_from_file_location("co_review_trial_store", STORE)
    assert spec is not None and spec.loader is not None, f"cannot load {STORE}"
    mod = importlib.util.module_from_spec(spec)
    sys.modules["co_review_trial_store"] = mod
    spec.loader.exec_module(mod)
    return mod


store = load_store()


class SetupError(Exception):
    """The check could not start; exit 2."""


def classify_loss(stderr: str) -> Dict[str, Any]:
    """Where git saw a lost push and how the store reads it.

    `seen` is `server` for a `[remote rejected]` status line, `client` for
    `[rejected]`, `none` otherwise; `status` is that line. `store` is `race`,
    `error` (with `reason`) or `unreachable`, from store.push_failure."""
    found = STATUS_RE.search(stderr)
    seen = "none"
    if found:
        seen = "server" if found.group(1) == "remote rejected" else "client"
    out: Dict[str, Any] = {
        "seen": seen,
        "status": found.group(0).strip() if found else "",
    }
    try:
        out["store"] = "error" if store.push_failure(stderr) else "race"
    except store.StoreError as exc:
        out["store"], out["reason"] = "error", str(exc)
    except store._Unreachable:
        out["store"] = "unreachable"
    return out


def run_all(n: int, work: Callable[[int, threading.Barrier], Any]) -> List[Any]:
    """work(i, barrier) for i in 0..n-1 on n threads, results in order."""
    barrier = threading.Barrier(n, timeout=BARRIER_TIMEOUT_S)
    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(lambda i: work(i, barrier), range(n)))


def host(tmp: Path, name: str, remote: str) -> Any:
    return store.GitStore(tmp / name, remote)


def preflight(tmp: Path, remote: str, allow_nonempty: bool) -> None:
    """SetupError unless the remote is reachable, not the ledger, and holds
    only earlier race-check files (or --allow-nonempty)."""
    if store.same_remote(remote, os.environ.get("CO_REVIEW_LEDGER_REMOTE")):
        raise SetupError("the remote is the co-review ledger remote; refusing")
    g = host(tmp, "preflight", remote)
    try:
        g.ensure_clone()
        tip = g.fetch()
    except store.StoreError as exc:
        raise SetupError(f"cannot fetch the remote: {exc}")
    except store._Unreachable:
        raise SetupError("the remote is unreachable")
    if tip is None or allow_nonempty:
        return
    proc = g.git("ls-tree", "-r", "--name-only", tip)
    if proc.returncode != 0:
        raise SetupError("cannot list the remote's main")
    for path in proc.stdout.splitlines():
        if not path.startswith("pairs/race-check-"):
            raise SetupError(
                f"the remote's main holds {path}, so it may be a store in use;"
                " use a scratch repo, or pass --allow-nonempty"
            )


def push_round(tmp: Path, remote: str, tag: str, rnd: int, n: int) -> Dict[str, Any]:
    """One round of n hosts pushing commits built on the same tip."""

    def work(i: int, barrier: threading.Barrier) -> Dict[str, Any]:
        g = host(tmp, f"push-{rnd}-{i}", remote)
        try:
            g.ensure_clone()
            tip = g.fetch()
            # Every host must build on the same tip, so all fetch before any
            # pushes.
            barrier.wait()
            path = f"pairs/{tag}/push-race.txt"
            text = g.read(tip, path) + f"round {rnd} host {i}\n"
            sha = g.commit(tip, path, text, f"race-check round {rnd} host {i}")
            barrier.wait()
            proc = g.git("push", "-q", "origin", f"{sha}:refs/heads/main", network=True)
        except threading.BrokenBarrierError:
            return {"host": i, "won": False, "setup_error": "another host failed"}
        except (store.StoreError, store._Unreachable) as exc:
            barrier.abort()
            return {"host": i, "won": False, "setup_error": str(exc) or "unreachable"}
        if proc.returncode == 0:
            return {"host": i, "won": True, "tip": tip}
        return dict(classify_loss(proc.stderr), host=i, won=False, tip=tip)

    results = run_all(n, work)
    return {"round": rnd, "hosts": results}


def pair_key(tag: str, i: int, run_id: str) -> Dict[str, str]:
    return store.make_pair_key(tag, f"host-{i}", run_id, "codex")


def reserve_all(
    tmp: Path, remote: str, phase: str, keys: List[Dict[str, str]], key: bytes
) -> List[Dict[str, Any]]:
    digest = hashlib.sha256(phase.encode()).hexdigest()
    target = 10 * len(keys)

    def work(i: int, barrier: threading.Barrier) -> Dict[str, Any]:
        g = host(tmp, f"{phase}-{i}", remote)
        try:
            g.ensure_clone()
        except store.StoreError as exc:
            barrier.abort()
            return {"outcome": "error", "reason": str(exc)}
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            return {"outcome": "error", "reason": "another host failed"}
        return g.reserve(keys[i], target, digest, 900, key)

    return run_all(len(keys), work)


def judge_push(rounds: List[Dict[str, Any]]) -> Tuple[List[str], int]:
    """(problems, server losses) over every push round."""
    problems: List[str] = []
    server = 0
    for r in rounds:
        hosts = r["hosts"]
        broken = [h for h in hosts if "setup_error" in h]
        for h in broken:
            problems.append(
                f"push round {r['round']} host {h['host']}: {h['setup_error']}"
            )
        if broken:
            continue
        winners = sum(1 for h in hosts if h["won"])
        if winners != 1:
            problems.append(f"push round {r['round']}: {winners} winners, not 1")
        for h in hosts:
            if h["won"]:
                continue
            if h["seen"] == "server":
                server += 1
            if h["store"] != "race":
                problems.append(
                    f"push round {r['round']} host {h['host']}: the store reads"
                    f" this loss as {h['store']}, not a race: {h['status'] or h.get('reason', '')}"
                )
    return problems, server


def judge_reserve(
    distinct: List[Dict[str, Any]], shared: List[Dict[str, Any]], events: List[Any]
) -> List[str]:
    problems: List[str] = []
    n = len(distinct)
    bad = [r for r in distinct if r.get("outcome") != "reserved"]
    for r in bad:
        problems.append(f"reserve distinct: {r.get('outcome')}: {r.get('reason', '')}")
    if not bad:
        positions = sorted(r["pair"]["position"] for r in distinct)
        if positions != list(range(1, n + 1)):
            problems.append(f"reserve distinct: positions {positions}, not 1..{n}")
    outcomes = sorted(r.get("outcome", "") for r in shared)
    want = sorted(["reserved"] + ["existing"] * (n - 1))
    if outcomes != want:
        reasons = "; ".join(r.get("reason", "") for r in shared if r.get("reason"))
        problems.append(
            f"reserve shared: outcomes {outcomes}, not one reserved and"
            f" {n - 1} existing{': ' + reasons if reasons else ''}"
        )
    else:
        spots = {r["pair"]["position"] for r in shared}
        if len(spots) != 1:
            problems.append(f"reserve shared: positions {sorted(spots)} differ")
    reserves = sum(1 for e in events if e.get("type") == "reserve")
    if reserves != n + 1:
        problems.append(f"store: {reserves} reserve events, not {n + 1}")
    return problems


def run(
    remote: str, workers: int, rounds: int, allow_nonempty: bool, tmp: Path
) -> Dict[str, Any]:
    tag = "race-check-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    tag += "-" + secrets.token_hex(2)
    preflight(tmp, remote, allow_nonempty)
    push = [push_round(tmp, remote, tag, r, workers) for r in range(1, rounds + 1)]
    key = secrets.token_bytes(32)
    run_id = secrets.token_hex(4)
    distinct = reserve_all(
        tmp, remote, "distinct", [pair_key(tag, i, run_id) for i in range(workers)], key
    )
    shared_pk = store.make_pair_key(tag, "shared", run_id, "codex")
    shared = reserve_all(tmp, remote, "shared", [shared_pk] * workers, key)
    try:
        events = host(tmp, "reader", remote).events(tag, "codex")
    except store.StoreError as exc:
        events = []
        read_error: Optional[str] = str(exc)
    else:
        read_error = None
    push_problems, server = judge_push(push)
    problems = push_problems + judge_reserve(distinct, shared, events)
    if read_error:
        problems.append(f"store: cannot read the events back: {read_error}")
    verdict = "fail" if problems else ("pass" if server else "inconclusive")
    return {
        "verdict": verdict,
        "tag": tag,
        "remote": remote,
        "workers": workers,
        "rounds": rounds,
        "server_losses": server,
        "client_losses": sum(
            1 for r in push for h in r["hosts"] if h.get("seen") == "client"
        ),
        "problems": problems,
        "push": push,
        "reserve": {"distinct": distinct, "shared": shared},
    }


EXIT = {"pass": 0, "fail": 1, "inconclusive": 3}


def report(result: Dict[str, Any]) -> str:
    lines = [
        f"race-check {result['verdict'].upper()} on {result['remote']}"
        f" ({result['workers']} hosts, {result['rounds']} push rounds, files under"
        f" pairs/{result['tag']}/)",
        f"  push: {result['server_losses']} server-side losses,"
        f" {result['client_losses']} client-side",
    ]
    reasons: Dict[str, int] = {}
    for r in result["push"]:
        for h in r["hosts"]:
            if h.get("seen") in ("server", "client"):
                found = re.search(r"\(([^\n]*)\)\s*$", h["status"])
                why = f"{h['seen']}: {found.group(1) if found else h['status']}"
                reasons[why] = reasons.get(why, 0) + 1
    lines += [f"    {count} x {why}" for why, count in sorted(reasons.items())]
    lines += [f"  problem: {p}" for p in result["problems"]]
    if result["verdict"] == "inconclusive":
        lines.append(
            "  no push lost on the server side, so the remote's own race wording"
            " was never read; raise --workers or --rounds"
        )
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--remote", required=True, help="the store remote URL to race")
    ap.add_argument("--workers", type=int, default=6, help="simulated hosts (2-32)")
    ap.add_argument("--rounds", type=int, default=5, help="push rounds (1-50)")
    ap.add_argument("--allow-nonempty", action="store_true")
    ap.add_argument("--keep", action="store_true", help="keep the temp dir")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if not 2 <= args.workers <= 32 or not 1 <= args.rounds <= 50:
        print("error: --workers must be 2-32 and --rounds 1-50", file=sys.stderr)
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="race-check-"))
    try:
        result = run(args.remote, args.workers, args.rounds, args.allow_nonempty, tmp)
    except SetupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        if args.keep:
            print(f"kept {tmp}", file=sys.stderr)
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    print(json.dumps(result, indent=2) if args.json else report(result))
    return EXIT[result["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
