"""The repo-access trial's reservation store: pure fold/decide functions over
an event list, and a git compare-and-swap backend that appends to it.

co-review-trial.py loads this file by path (its directory has a hyphen). The
design is dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md, "Eligibility
and assignment" and "Recording and dispatch".

## The store repo

One private git repo, `reservation_store.remote` in the protocol, distinct
from the co-review findings ledger. Its only branch is `main`, and it holds one
JSONL event file per trial version and reviewer:

    pairs/<trial_version>/<reviewer>.jsonl

Both names must be safe path segments ([A-Za-z0-9._-]+, never "." or "..").
Each line is one event, json.dumps(sort_keys=True, separators=(",", ":")).
Every append is one commit pushed without force, so a push is a
compare-and-swap on `main` and commit order is global enrollment order.

The pair key is {trial_version, host, run_id, reviewer}. Two event types:

- reserve: {"type": "reserve", "pair_key", "position", "target",
  "capture_digest" (sha256 hex of the frozen input), "reserved_at",
  "slot_order", "model"?: {"model_id", "model_family", "effort"},
  "children": {"diff"|"repo": {"condition", "deadline",
  "disposition": "reserved"}}}. Positions count reserve events in file order,
  never dispositions, so an aborted pair keeps its slot. A reserve whose
  position would pass the target is refused and never written. `model` is
  what co-review resolved for the reviewer before the slot was taken. Its
  `effort` is therefore not always the effort the children ran at:
  repo-access-v2 and repo-access-astra-v1 pass codex no effort, so their
  codex children run at the catalog default. Events written before
  reservations recorded a model have no `model`.
- child: {"type": "child", "pair_key", "child", "disposition", "at",
  "data"?}. `data` maps names to JSON scalars and is merged into the child's
  `data` in the fold.

parse_events checks every line against these shapes (types, both children,
a complete `model` when there is one, a known disposition, slot_order a
permutation of the children, data as check_data allows) and raises StoreError
on the first that fails, so a malformed store is the `error` outcome and fold
never sees an event it cannot fold.

Dispositions only move forward: reserved < launched < one terminal of ran,
failed, timed-out, abandoned, crossed-over. Repeating the current disposition
with data already merged is a no-op; anything else that is not strictly
forward is rejected.

## Launch slots

slot_order is HMAC-SHA256(key, canonical(pair_key)), canonical being
json.dumps([trial_version, host, run_id, reviewer], separators=(",", ":"))
in UTF-8. The digest's last byte & 1 is the repo child's slot: 0 gives
["repo", "diff"], 1 gives ["diff", "repo"]. It is written in the reserve
commit, before either child can have a result.

## The local clone

state_root/store-clone is a bare repo whose origin is the store remote, fetched
`--depth=1`. Commits are built with plumbing (no working tree, no worktree):
cat-file the file at the fetched tip, hash-object the appended text, write a
tree through a temporary index, commit-tree on the tip, and push
`<sha>:refs/heads/main`. The clone is disposable: one whose origin URL is not
the store remote is discarded and recreated. Before every fetch and every
push the effective fetch and push URLs (`git remote get-url [--push] --all
origin`, so a `remote.origin.pushurl` and any `url.<base>.insteadOf` or
`pushInsteadOf` rewrite from any config file are applied) must each name the
store remote by same_remote with ports compared, or the fetch or push is
refused, so no outcome is decided from, and no event is read from, a repo a
rewrite substituted. state_root/store.lock serializes runs on one host: a
held lock is waited on for LOCK_TIMEOUT_S, then `contended`; any other flock
failure (a filesystem without locks) is an `error` at once. git's own output
never reaches stdout.

## Push results

A push that fails is classified by the reason on git's own
` ! [remote rejected] <src> -> <dst> (<reason>)` status line first (a
`remote:` sideband line that quotes one does not count):
one of RACE_REASONS (git's own wording for a ref that moved under the push)
is a lost race and is retried; any other reason, a hook's text included
even when it quotes those words, is an `error`. With no `[remote rejected]`
line, git's client-side REJECTED markers are a lost race, and anything else
is `unreachable`.
scripts/co-review-trial-race-check.py checks this split against a real
remote, by racing pushes and reservations from several simulated hosts.

## Remote identity

same_remote compares two remote URLs by host and path: the scheme, user,
port, host case, a trailing slash and a trailing `.git` are ignored, so
`git@host:o/r`, `ssh://git@host/o/r.git` and `https://Host/o/r/` are one
repo. With `port=True`, which the fetch and push guard uses, a port other
than the scheme's default (ssh 22, https 443, http 80, git 9418) must match
too, since another port can be another service; the ledger check leaves
ports out, because there matching too much only refuses. A bracketed IPv6
host is read in scp-like form too (`git@[::1]:o/r`). A local path or file://
URL is `local:` and its path, so a relative path never equals a host/path
identity.
"""

from __future__ import annotations

import copy
import fcntl
import hashlib
import hmac
import json
import math
import os
import random
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Any, Callable, Dict, List, Optional, Tuple

CHILDREN = ("diff", "repo")
MODEL_FIELDS = ("model_id", "model_family", "effort")
RANK = {
    "reserved": 0,
    "launched": 1,
    "ran": 2,
    "failed": 2,
    "timed-out": 2,
    "abandoned": 2,
    "crossed-over": 2,
}
TERMINAL = frozenset(d for d, r in RANK.items() if r == 2)
SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
DATA_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

BRANCH = "main"
TIP = f"refs/remotes/origin/{BRANCH}"
MAX_ATTEMPTS = 10
NETWORK_TIMEOUT_S = 60
LOCK_TIMEOUT_S = 120.0
AUTHOR = {
    "GIT_AUTHOR_NAME": "co-review-trial",
    "GIT_AUTHOR_EMAIL": "co-review-trial@localhost",
    "GIT_COMMITTER_NAME": "co-review-trial",
    "GIT_COMMITTER_EMAIL": "co-review-trial@localhost",
}
# A push another host won, as git's client reports it when there is no
# `[remote rejected]` line. git_env pins LC_ALL=C so these stay in English.
REJECTED = (
    "[rejected]",
    "non-fast-forward",
    "fetch first",
)
# The `[remote rejected]` reasons that mean the ref moved under the push.
# Matched against the whole reason, never as a substring of it: a
# pre-receive hook or protected branch refuses every retry, whatever words
# its reason quotes, so any other reason is an error. git 2.53's local
# transport says "incorrect old value provided" and, for two first pushes
# to an empty remote, "reference already exists"; older receive-packs say
# "failed to update ref" or "failed to lock".
RACE_REASONS = frozenset(
    (
        "failed to update ref",
        "failed to lock",
        "reference already exists",
        "incorrect old value provided",
    )
)
# A hosted remote's lock failure, which names the ref and both values.
RACE_REASON_RE = re.compile(
    r"^cannot lock ref '[^'\n]+': "
    r"(?:is at [0-9a-f]+ but expected [0-9a-f]+|reference already exists)$"
)
# git's own ref-status line, never a `remote:` sideband line that quotes one.
REMOTE_REJECTED_LINE = r"^[ \t]*![ \t]+\[remote rejected\]"
REMOTE_REJECTED_RE = re.compile(
    REMOTE_REJECTED_LINE + r"[^\n]*?\(([^\n]*)\)[ \t]*$", re.M
)
REMOTE_REJECTED_ANY_RE = re.compile(REMOTE_REJECTED_LINE, re.M)

Event = Dict[str, Any]
PairKey = Dict[str, str]


class StoreError(Exception):
    """Bad input or a malformed store: the `error` outcome."""


# --- pure: keys, slots, events ---------------------------------------------------


def is_segment(value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(SEGMENT_RE.match(value))
        and value not in (".", "..")
    )


def make_pair_key(trial_version: str, host: str, run_id: str, reviewer: str) -> PairKey:
    pk = {
        "trial_version": trial_version,
        "host": host,
        "run_id": run_id,
        "reviewer": reviewer,
    }
    for name, value in pk.items():
        if not is_segment(value):
            raise StoreError(f"{name} must match [A-Za-z0-9._-]+: {value!r}")
    return pk


def key_of(pk: Any) -> Tuple[str, str, str, str]:
    if not isinstance(pk, dict):
        raise StoreError("pair_key must be an object")
    parts = tuple(pk.get(k) for k in ("trial_version", "host", "run_id", "reviewer"))
    if not all(isinstance(p, str) for p in parts):
        raise StoreError(f"malformed pair_key: {pk!r}")
    return parts  # type: ignore[return-value]


def canonical(pk: PairKey) -> bytes:
    return json.dumps(list(key_of(pk)), separators=(",", ":")).encode("utf-8")


def slot_order(key: bytes, pk: PairKey) -> List[str]:
    """Launch order of the two children: the repo child's slot is the HMAC's
    low bit."""
    digest = hmac.new(key, canonical(pk), hashlib.sha256).digest()
    return ["repo", "diff"] if digest[-1] & 1 == 0 else ["diff", "repo"]


def store_path(trial_version: str, reviewer: str) -> str:
    if not is_segment(trial_version) or not is_segment(reviewer):
        raise StoreError("trial_version and reviewer must be safe path segments")
    return f"pairs/{trial_version}/{reviewer}.jsonl"


def dumps(event: Event) -> str:
    return json.dumps(event, sort_keys=True, separators=(",", ":"))


def _is_int(value: Any) -> bool:
    return type(value) is int


def _is_disposition(value: Any) -> bool:
    return isinstance(value, str) and value in RANK


def check_model(model: Any) -> Dict[str, str]:
    """`model` as reserve events hold it; StoreError when it is not."""
    if (
        not isinstance(model, dict)
        or set(model) != set(MODEL_FIELDS)
        or not all(isinstance(v, str) and v for v in model.values())
    ):
        raise StoreError(f"model needs a non-empty {', '.join(MODEL_FIELDS)}")
    return dict(model)


def _check_reserve(event: Event) -> None:
    """StoreError unless `event` has the reserve shape decide_reserve writes."""
    if not _is_int(event.get("position")) or event["position"] < 1:
        raise StoreError("position must be a positive integer")
    if not _is_int(event.get("target")) or event["target"] < 0:
        raise StoreError("target must be a non-negative integer")
    digest = event.get("capture_digest")
    if not isinstance(digest, str) or not SHA256_RE.match(digest):
        raise StoreError("capture_digest must be sha256 hex")
    if not isinstance(event.get("reserved_at"), str):
        raise StoreError("reserved_at must be a string")
    order = event.get("slot_order")
    if not isinstance(order, list) or sorted(order, key=str) != sorted(CHILDREN):
        raise StoreError(f"slot_order must order {', '.join(CHILDREN)}")
    if "model" in event:
        check_model(event["model"])
    children = event.get("children")
    if not isinstance(children, dict) or set(children) != set(CHILDREN):
        raise StoreError(f"children must be exactly {', '.join(CHILDREN)}")
    for name, child in children.items():
        if not isinstance(child, dict):
            raise StoreError(f"child {name} must be an object")
        if child.get("condition") != name:
            raise StoreError(f"child {name} has the wrong condition")
        if not isinstance(child.get("deadline"), str):
            raise StoreError(f"child {name} deadline must be a string")
        # decide_reserve writes every child as reserved; a reserve that
        # starts a child further on would skip its lifecycle.
        if child.get("disposition") != "reserved":
            raise StoreError(f"child {name} must start reserved")
        check_data(child.get("data"))


def _check_child(event: Event) -> None:
    """StoreError unless `event` has the child shape decide_child_update
    writes, apart from whether it is a forward step (fold skips one that is
    not)."""
    if event.get("child") not in CHILDREN:
        raise StoreError(f"child must be one of {', '.join(CHILDREN)}")
    if not _is_disposition(event.get("disposition")):
        raise StoreError("unknown disposition")
    check_data(event.get("data"))


def parse_events(text: str) -> List[Event]:
    """The store file's events; StoreError naming the line on the first one
    whose shape fold could not take."""
    events = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            raise StoreError(f"store line {n} is not JSON")
        if not isinstance(event, dict) or event.get("type") not in ("reserve", "child"):
            raise StoreError(f"store line {n} is not a reserve or child event")
        try:
            key_of(event.get("pair_key"))
            if event["type"] == "reserve":
                _check_reserve(event)
            else:
                _check_child(event)
        except StoreError as exc:
            raise StoreError(f"store line {n} is malformed: {exc}")
        events.append(event)
    return events


# The port each scheme uses when a URL names none; naming it changes nothing.
DEFAULT_PORTS = {"ssh": "22", "git+ssh": "22", "ssh+git": "22", "https": "443",
                 "http": "80", "git": "9418"}  # fmt: skip


def _split_remote(url: str) -> Tuple[str, str, str]:
    """(host, port, path) of a remote URL. host is "" for a local path; port
    is "" when the URL names none or names its scheme's default."""
    found = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*)://([^/]*)(.*)$", url)
    if found:
        scheme, authority, path = found.groups()
        scheme = scheme.lower()
        if scheme == "file":
            return "", "", path
        host = authority.rpartition("@")[2]
        if host.startswith("["):
            end = host.find("]") + 1
            host, port = host[:end], host[end:].lstrip(":")
        else:
            host, _, port = host.partition(":")
        if port == DEFAULT_PORTS.get(scheme):
            port = ""
        return host.lower(), port, path
    # git's scp-like syntax: a colon before any slash, the host optionally a
    # bracketed IPv6 literal. It cannot name a port.
    found = re.match(r"^(?:[^@/:]*@)?(\[[^\]]+\]|[^/:]+):(.*)$", url)
    if found:
        return found.group(1).lower(), "", found.group(2)
    return "", "", url


def remote_identity(url: str, port: bool = False) -> str:
    """`remote:host/path` (or `local:<path>` for a local remote), with the
    scheme, user, host case, slashes at either end and a trailing `.git`
    dropped. With `port`, a port other than the scheme's default is kept as
    `remote:host:port/path`. The one home of remote comparison."""
    host, named_port, path = _split_remote(url.strip())
    path = path.rstrip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")].rstrip("/")
    if not host:
        return f"local:{path}"
    if port and named_port:
        host = f"{host}:{named_port}"
    return f"remote:{host}/{path.lstrip('/')}"


def same_remote(a: Any, b: Any, port: bool = False) -> bool:
    """True when both are non-empty URLs naming the same host and path, and
    with `port` the same non-default port. The push guard passes `port`: a
    different port can be a different service. The ledger check does not:
    there, matching too much only refuses, which is the safe side."""
    if (
        not isinstance(a, str)
        or not isinstance(b, str)
        or not a.strip()
        or not b.strip()
    ):
        return False
    return remote_identity(a, port) == remote_identity(b, port)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --- pure: fold ------------------------------------------------------------------


def _forward(current: str, new: str) -> bool:
    return new in RANK and current in RANK and RANK[new] > RANK[current]


def _merged(child: Dict[str, Any], data: Optional[Dict[str, Any]]) -> bool:
    """True when every item of `data` is already in the child's data, with the
    same type (True must not stand for 1)."""
    have = child.get("data") or {}
    return all(
        k in have and type(have[k]) is type(v) and have[k] == v
        for k, v in (data or {}).items()
    )


def fold(events: List[Event]) -> Dict[Tuple[str, str, str, str], Dict[str, Any]]:
    """Pair state by pair key, in reservation order. A repeated reserve for a
    key still takes a position (positions count reserve events, as
    reserve_count does) but does not replace the pair; a child event that is
    not a valid forward step is ignored. Neither is ever written by this
    module."""
    pairs: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    position = 0
    for event in events:
        k = key_of(event.get("pair_key"))
        if event["type"] == "reserve":
            position += 1
            if k in pairs:
                continue
            pairs[k] = {
                "pair_key": dict(event["pair_key"]),
                "position": position,
                "target": event.get("target"),
                "capture_digest": event.get("capture_digest"),
                "reserved_at": event.get("reserved_at"),
                "slot_order": event.get("slot_order"),
                "model": copy.deepcopy(event.get("model")),
                "children": copy.deepcopy(event.get("children") or {}),
            }
            continue
        pair = pairs.get(k)
        child = pair["children"].get(event.get("child")) if pair else None
        if not isinstance(child, dict):
            continue
        new = event.get("disposition")
        if not isinstance(new, str) or not _forward(child.get("disposition", ""), new):
            continue
        child["disposition"] = new
        child["at"] = event.get("at")
        data = event.get("data")
        if isinstance(data, dict) and data:
            child["data"] = dict(child.get("data") or {}, **data)
    return pairs


def get_pair(events: List[Event], pk: PairKey) -> Optional[Dict[str, Any]]:
    return fold(events).get(key_of(pk))


def list_pairs(events: List[Event]) -> List[Dict[str, Any]]:
    return sorted(fold(events).values(), key=lambda p: p["position"])


def reserve_count(events: List[Event]) -> int:
    return sum(1 for e in events if e["type"] == "reserve")


# --- pure: decide ----------------------------------------------------------------


def decide_reserve(
    events: List[Event],
    pk: PairKey,
    target: int,
    capture_digest: str,
    deadline_seconds: int,
    key: bytes,
    now: datetime,
    model: Optional[Dict[str, str]] = None,
) -> Tuple[str, Optional[Dict[str, Any]], Optional[Event]]:
    """("existing", pair, None) | ("refused", None, None) | ("new", None, event).

    The existing check comes first, so a retry of a reservation whose push
    landed gets it back even once the target is reached: the folded pair, with
    its position, slot order and deadlines unchanged and its child
    dispositions current. A retry that names another model is a StoreError:
    one pair has one model.
    """
    make_pair_key(**pk)
    if model is not None:
        model = check_model(model)
    if type(target) is not int or target < 0:
        raise StoreError("target must be a non-negative integer")
    if type(deadline_seconds) is not int or deadline_seconds <= 0:
        raise StoreError("deadline_seconds must be a positive integer")
    if not isinstance(capture_digest, str) or not SHA256_RE.match(capture_digest):
        raise StoreError("capture_digest must be sha256 hex")
    if not isinstance(key, bytes) or not key:
        raise StoreError("the HMAC key is empty")
    existing = get_pair(events, pk)
    if existing is not None:
        if existing["model"] != model:
            raise StoreError(
                f"the pair is reserved for model {existing['model']}, not {model}"
            )
        return "existing", existing, None
    position = reserve_count(events) + 1
    if position > target:
        return "refused", None, None
    deadline = iso(now + timedelta(seconds=deadline_seconds))
    event = {
        "type": "reserve",
        "pair_key": dict(pk),
        "position": position,
        "target": target,
        "capture_digest": capture_digest,
        "reserved_at": iso(now),
        "slot_order": slot_order(key, pk),
        "children": {
            c: {"condition": c, "deadline": deadline, "disposition": "reserved"}
            for c in CHILDREN
        },
    }
    if model is not None:
        event["model"] = model
    return "new", None, event


def check_data(data: Any) -> Dict[str, Any]:
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise StoreError("child data must be an object")
    for k, v in data.items():
        if not isinstance(k, str) or not DATA_KEY_RE.match(k):
            raise StoreError(f"child data key {k!r} must match [a-z][a-z0-9_]*")
        if v is not None and not isinstance(v, (str, int, float, bool)):
            raise StoreError(f"child data {k!r} must be a JSON scalar")
        if isinstance(v, float) and not math.isfinite(v):
            raise StoreError(f"child data {k!r} must be finite")
    return dict(data)


def decide_child_update(
    events: List[Event],
    pk: PairKey,
    child: str,
    disposition: str,
    data: Optional[Dict[str, Any]],
    now: datetime,
) -> Tuple[str, Optional[str], Optional[Event]]:
    """("noop", None, None) | ("rejected", reason, None) | ("new", None, event)."""
    if child not in CHILDREN:
        raise StoreError(f"child must be one of {', '.join(CHILDREN)}")
    if disposition not in RANK:
        raise StoreError(f"unknown disposition {disposition!r}")
    clean = check_data(data)
    pair = get_pair(events, pk)
    if pair is None:
        return "rejected", "pair not reserved", None
    state = pair["children"].get(child)
    if not isinstance(state, dict):
        return "rejected", f"pair has no {child} child", None
    current = state.get("disposition", "")
    if current == disposition and _merged(state, clean):
        return "noop", None, None
    if not _forward(current, disposition):
        return "rejected", f"{child} cannot move from {current} to {disposition}", None
    event: Event = {
        "type": "child",
        "pair_key": dict(pk),
        "child": child,
        "disposition": disposition,
        "at": iso(now),
    }
    if clean:
        event["data"] = clean
    return "new", None, event


# --- pure: push results ---------------------------------------------------------


def push_failure(stderr: str) -> bool:
    """False for a lost race; StoreError for a refusal; _Unreachable for
    anything else. The `[remote rejected]` reason is read first, so a hook's
    reason that quotes a race marker is still a refusal."""
    found = REMOTE_REJECTED_RE.search(stderr)
    if found or REMOTE_REJECTED_ANY_RE.search(stderr):
        # The reason is git's own words about the refusal; the URL is never
        # in it, and never added here.
        reason = found.group(1).strip() if found else "remote rejected"
        if reason in RACE_REASONS or RACE_REASON_RE.match(reason):
            return False
        raise StoreError(f"the store remote refused the push: {reason}")
    if any(m in stderr for m in REJECTED):
        return False
    raise _Unreachable()


# --- git backend -----------------------------------------------------------------


class _Unreachable(Exception):
    pass


def git_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_PREFIX",
            "GIT_NAMESPACE",
        )
    }
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    if "GIT_SSH_COMMAND" not in env and "GIT_SSH" not in env:
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    env.update(extra or {})
    return env


class GitStore:
    """Decide-then-CAS against the store remote, from state_root/store-clone.

    `after_push` is a test seam, called with the pushed event right after a
    push succeeded and before the outcome is returned.
    """

    def __init__(
        self,
        state_root: Path,
        remote: str,
        now: Callable[[], datetime] = utcnow,
        after_push: Optional[Callable[[Event], None]] = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(remote, str) or not remote:
            raise StoreError("the store remote is not set")
        self.root = Path(state_root)
        self.clone = self.root / "store-clone"
        self.remote = remote
        self.now = now
        self.after_push = after_push
        self.sleep = sleep

    # git plumbing ----------------------------------------------------------------

    def git(
        self,
        *args: str,
        network: bool = False,
        stdin: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> subprocess.CompletedProcess:
        cmd = [
            "git", f"--git-dir={self.clone}", "-c", "core.hooksPath=/dev/null",
            "-c", "commit.gpgsign=false", *args,
        ]  # fmt: skip
        try:
            return subprocess.run(
                cmd,
                input=stdin,
                stdin=None if stdin is not None else subprocess.DEVNULL,
                capture_output=True,
                text=True,
                env=git_env(env),
                cwd=str(self.root),
                timeout=NETWORK_TIMEOUT_S if network else None,
            )
        except subprocess.TimeoutExpired:
            raise _Unreachable()
        except OSError:
            raise StoreError("git failed to start")

    def must(self, *args: str, **kw: Any) -> str:
        proc = self.git(*args, **kw)
        if proc.returncode != 0:
            raise StoreError(f"git {args[0]} failed")
        return proc.stdout

    def config(self, name: str) -> List[str]:
        proc = self.git("config", "--get-all", name)
        return proc.stdout.splitlines() if proc.returncode == 0 else []

    def usable(self) -> bool:
        if not self.clone.is_dir():
            return False
        bare = self.git("rev-parse", "--is-bare-repository")
        if bare.returncode != 0 or bare.stdout.strip() != "true":
            return False
        return self.config("remote.origin.url") == [self.remote]

    def url_problem(self) -> Optional[str]:
        """None when every effective fetch and push URL of origin names the
        store remote, else what differs. `git remote get-url` applies
        pushurl and the insteadOf/pushInsteadOf rewrites of every config
        file, which the raw remote.origin.* values do not show."""
        for what, flags in (("fetch", ()), ("push", ("--push",))):
            proc = self.git("remote", "get-url", *flags, "--all", "origin")
            urls = proc.stdout.splitlines() if proc.returncode == 0 else []
            if not urls or not all(
                same_remote(u, self.remote, port=True) for u in urls
            ):
                return (
                    f"the clone's {what} URL differs from the store remote"
                    " (remote.origin.pushurl, or a url.<base>.insteadOf or"
                    " pushInsteadOf rewrite)"
                )
        return None

    def origin_ok(self) -> bool:
        """Local git only: the clone exists, its origin is the store remote and
        no pushurl or URL rewrite sends a fetch or push elsewhere. The gate's
        check; no network."""
        return self.usable() and self.url_problem() is None

    def ls_remote(self) -> bool:
        """True when the remote answers `git ls-remote`, False on any failure."""
        try:
            proc = self.git("ls-remote", "-q", "--heads", "origin", network=True)
        except _Unreachable:
            return False
        return proc.returncode == 0

    def ensure_clone(self) -> None:
        if self.usable():
            return
        if self.clone.is_symlink() or self.clone.is_file():
            self.clone.unlink()
        elif self.clone.exists():
            shutil.rmtree(self.clone)
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            proc = subprocess.run(
                ["git", "init", "-q", "--bare", str(self.clone)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                env=git_env(),
                cwd=str(self.root),
            )
        except OSError:
            raise StoreError("git failed to start")
        if proc.returncode != 0:
            raise StoreError("git init failed")
        self.must("remote", "add", "origin", self.remote)

    def fetch(self) -> Optional[str]:
        """The remote's main after a fetch, None when the remote is empty.
        StoreError when a pushurl or URL rewrite points origin elsewhere, so
        nothing is read from, or decided on, a substituted repo."""
        problem = self.url_problem()
        if problem:
            raise StoreError(problem)
        refspec = "+refs/heads/*:refs/remotes/origin/*"
        proc = self.git(
            "fetch", "-q", "--prune", "--no-tags", "--depth=1", "origin", refspec,
            network=True,
        )  # fmt: skip
        if proc.returncode != 0:
            # A shallow fetch of an empty remote fails silently (git 2.53)
            # where a full one succeeds. Fall back to a full fetch rather than
            # listing the remote to prove it empty: another host's first push
            # can land between that listing and this fetch, and a lost race
            # would then read as `unreachable`.
            proc = self.git(
                "fetch", "-q", "--prune", "--no-tags", "origin", refspec,
                network=True,
            )  # fmt: skip
            if proc.returncode != 0:
                raise _Unreachable()
        tip = self.git("rev-parse", "--verify", "-q", TIP)
        if tip.returncode == 0:
            return tip.stdout.strip()
        if self.must("for-each-ref", "refs/remotes/origin").strip():
            # Branches but no main: never invent one beside them.
            raise StoreError("the store remote has branches but no main")
        return None

    def read(self, tip: Optional[str], path: str) -> str:
        if tip is None or self.git("cat-file", "-e", f"{tip}:{path}").returncode:
            return ""
        return self.must("cat-file", "blob", f"{tip}:{path}")

    def commit(self, tip: Optional[str], path: str, text: str, message: str) -> str:
        blob = self.must("hash-object", "-w", "--stdin", stdin=text).strip()
        index = self.root / f"store-index.{os.getpid()}"
        env = {"GIT_INDEX_FILE": str(index)}
        try:
            index.unlink()
        except FileNotFoundError:
            pass
        try:
            if tip is None:
                self.must("read-tree", "--empty", env=env)
            else:
                self.must("read-tree", tip, env=env)
            self.must(
                "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env
            )
            tree = self.must("write-tree", env=env).strip()
        finally:
            try:
                index.unlink()
            except FileNotFoundError:
                pass
        parents = ["-p", tip] if tip else []
        return self.must(
            "commit-tree", tree, *parents, "-m", message, env=AUTHOR
        ).strip()

    def push(self, sha: str) -> bool:
        """True when pushed, False when another host won the race."""
        # Read right before the push: a URL that differs from the store
        # remote would send the reservation elsewhere.
        if self.config("remote.origin.url") != [self.remote]:
            raise StoreError("the clone's origin is not the store remote")
        problem = self.url_problem()
        if problem:
            raise StoreError(problem)
        proc = self.git(
            "push", "-q", "origin", f"{sha}:refs/heads/{BRANCH}", network=True
        )
        if proc.returncode == 0:
            return True
        return push_failure(proc.stderr)

    # the CAS loop ------------------------------------------------------------------

    def locked(self) -> Optional[IO[str]]:
        """The held store.lock, or None when another run keeps it past
        LOCK_TIMEOUT_S. Only a held lock is waited on: any other OSError (a
        filesystem without flock) is raised at once."""
        self.root.mkdir(parents=True, exist_ok=True)
        fh = (self.root / "store.lock").open("a")
        deadline = time.monotonic() + LOCK_TIMEOUT_S
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fh
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    fh.close()
                    return None
                time.sleep(0.05)
            except OSError:
                fh.close()
                raise

    def _cas(
        self,
        path: str,
        decide: Callable[[List[Event]], Tuple[str, Dict[str, Any], Optional[Event]]],
        message: Callable[[Event], str],
    ) -> Dict[str, Any]:
        """Run `decide` on the fetched tip; when it returns an event, commit
        and push it, retrying on a lost race. `decide` returns
        (outcome, result, event-or-None)."""
        try:
            lock = self.locked()
        except OSError as exc:
            return {
                "outcome": "error",
                "reason": f"cannot lock the reservation store: {exc}",
            }
        if lock is None:
            return {"outcome": "contended", "reason": "another run holds store.lock"}
        with lock:
            try:
                self.ensure_clone()
                for attempt in range(MAX_ATTEMPTS):
                    tip = self.fetch()
                    text = self.read(tip, path)
                    events = parse_events(text)
                    outcome, result, event = decide(events)
                    if event is None:
                        return dict(result, outcome=outcome)
                    if text and not text.endswith("\n"):
                        text += "\n"
                    sha = self.commit(
                        tip, path, text + dumps(event) + "\n", message(event)
                    )
                    if self.push(sha):
                        if self.after_push is not None:
                            self.after_push(event)
                        return dict(result, outcome=outcome)
                    backoff = min(1.0, 0.05 * 2**attempt) * random.uniform(0.5, 1.5)
                    self.sleep(backoff)
                return {"outcome": "contended", "reason": "push lost every race"}
            except _Unreachable:
                return {"outcome": "unreachable", "reason": "store remote unreachable"}
            except StoreError as exc:
                return {"outcome": "error", "reason": str(exc)}

    def events(self, trial_version: str, reviewer: str) -> List[Event]:
        """The fetched event list, for get_pair/list_pairs. Raises StoreError,
        or StoreError("unreachable") when the fetch fails."""
        path = store_path(trial_version, reviewer)
        try:
            lock = self.locked()
        except OSError as exc:
            raise StoreError(f"cannot lock the reservation store: {exc}")
        if lock is None:
            raise StoreError("another run holds store.lock")
        with lock:
            try:
                self.ensure_clone()
                return parse_events(self.read(self.fetch(), path))
            except _Unreachable:
                raise StoreError("unreachable")

    def reserve(
        self,
        pk: PairKey,
        target: int,
        capture_digest: str,
        deadline_seconds: int,
        key: bytes,
        model: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """The outcome and its result, by outcome:

        - reserved, existing: {"outcome", "pair"}; the position and target are
          inside the pair.
        - refused: {"outcome", "pair": None, "reserved": <reserve events>}.
        - unreachable, contended, error: {"outcome", "reason"}.
        """
        try:
            make_pair_key(**pk)
            path = store_path(pk["trial_version"], pk["reviewer"])
        except StoreError as exc:
            return {"outcome": "error", "reason": str(exc)}

        def decide(
            events: List[Event],
        ) -> Tuple[str, Dict[str, Any], Optional[Event]]:
            kind, pair, event = decide_reserve(
                events,
                pk,
                target,
                capture_digest,
                deadline_seconds,
                key,
                self.now(),
                model,
            )
            if kind == "existing":
                return "existing", {"pair": pair}, None
            if kind == "refused":
                return (
                    "refused",
                    {"pair": None, "reserved": reserve_count(events)},
                    None,
                )
            if event is None:
                raise StoreError("decide_reserve returned no event")
            new_pair = get_pair(events + [event], pk)
            return "reserved", {"pair": new_pair}, event

        def message(event: Event) -> str:
            return f"reserve {pk['reviewer']} #{event['position']} {pk['host']} {pk['run_id']}"

        return self._cas(path, decide, message)

    def update_child(
        self,
        pk: PairKey,
        child: str,
        disposition: str,
        data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """{"outcome": updated|noop|rejected|unreachable|contended|error, ...}."""
        try:
            make_pair_key(**pk)
            path = store_path(pk["trial_version"], pk["reviewer"])
        except StoreError as exc:
            return {"outcome": "error", "reason": str(exc)}

        def decide(
            events: List[Event],
        ) -> Tuple[str, Dict[str, Any], Optional[Event]]:
            kind, reason, event = decide_child_update(
                events, pk, child, disposition, data, self.now()
            )
            if kind == "rejected":
                return "rejected", {"reason": reason}, None
            if kind == "noop":
                return "noop", {"pair": get_pair(events, pk)}, None
            if event is None:
                raise StoreError("decide_child_update returned no event")
            return "updated", {"pair": get_pair(events + [event], pk)}, event

        def message(event: Event) -> str:
            return f"child {pk['reviewer']} {pk['host']} {pk['run_id']} {child} {disposition}"

        return self._cas(path, decide, message)
