#!/usr/bin/env python3
"""Check task-4.probes.json and task-5.probes.json without running a probe.

Run from the repo root: python3 evals/ablation/co-review-slim/check_probes.py

It needs the commit named by `anchors_verified_at`, so a shallow clone fails.
It checks five things, and spends nothing:

1. anchors: each occurs once at the pinned ref, and none survives its set's removal;
2. arms: each move probe builds a valid with/without/contrary/old on the
   simulated task-5 head, and group and control probes carry no contrary arm;
3. mapping: every hunk names an existing probe, and every probe covers a hunk;
4. predictions: each `expected.verdict` follows from its predicted arms by the
   design's verdict table;
5. graders: a reference evaluator for the README's provisional predicate
   grammar, run on synthetic transcripts that must pass and that must fail.

Item 5 is regression evidence for the graders, not a harness: it runs no model
and reads no real transcript. A harness may implement the grammar differently;
where it does, these cases say what each predicate was meant to accept.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
import tempfile
from math import comb
from pathlib import Path
from typing import Any, Optional

HERE = Path(__file__).resolve().parent
fails: list[str] = []


def check(cond: Any, msg: str) -> None:
    if not cond:
        fails.append(msg)


def show(ref: str, path: str) -> str:
    return subprocess.run(
        ["git", "show", ref + ":" + path], capture_output=True, text=True, check=True
    ).stdout


d4 = json.loads((HERE / "task-4.probes.json").read_text())
d5 = json.loads((HERE / "task-5.probes.json").read_text())
REF = d4["anchors_verified_at"]
skill = show(REF, "skills/co-review/SKILL.md")

# ---- 1. anchors -----------------------------------------------------------------
head5 = ""
for d, t in ((d4, "task-4"), (d5, "task-5")):
    hs = d["anchor_sets"][t]["hunks"]
    total = 0
    stripped = skill
    for h in hs:
        check(
            skill.count(h["anchor"]) == 1,
            f"{t} {h['id']}: anchor occurs {skill.count(h['anchor'])}x at ref",
        )
        check(h["bytes"] == len(h["anchor"].encode()), f"{t} {h['id']}: bytes field")
        total += h["bytes"]
        stripped = stripped.replace(h["anchor"], "", 1)
    check(total == d["anchor_sets"][t]["total_bytes"], f"{t}: total_bytes")
    for h in hs:
        check(
            h["anchor"] not in stripped, f"{t} {h['id']}: anchor survives set removal"
        )
    if t == "task-5":
        head5 = stripped

# ---- 2. arms ----------------------------------------------------------------------
for d in (d4, d5):
    for p in d["probes"]:
        if p["kind"] in ("group", "control"):
            check(
                "contrary" not in p and "old_text" not in p,
                f"{p['id']}: group/control carries contrary/old",
            )
        if p["kind"] == "move":
            f = p["rule"]["file"]
            body = show(REF, f)
            a = p["rule"]["anchor"]
            check(body.count(a) == 1, f"{p['id']}: rule anchor {body.count(a)}x in {f}")
            check(p["contrary"] != a, f"{p['id']}: contrary equals anchor")
            ia = p["old_location"]["insert_after"]
            check(
                head5.count(ia) == 1,
                f"{p['id']}: insert_after {head5.count(ia)}x on simulated head",
            )
            check(
                p["old_text"].strip() not in head5,
                f"{p['id']}: old_text already on simulated head",
            )
            old_arm = head5.replace(ia, ia + p["old_text"], 1)
            check(
                old_arm.count(p["old_text"].strip()) == 1,
                f"{p['id']}: old arm insertion",
            )
            check(
                set(p["expected"]["arms"]) == {"with", "without", "contrary", "old"},
                f"{p['id']}: move arms",
            )
            check(
                f.split("/")[-1].replace(".", "\\.") in p["loaded"]["input_regex"],
                f"{p['id']}: loaded is not the rule's file",
            )
            check(
                not p["prompt"].startswith("/"),
                f"{p['id']}: move prompt invokes by name",
            )

# ---- 3. mapping ---------------------------------------------------------------------
for d, t in ((d4, "task-4"), (d5, "task-5")):
    ids = {p["id"] for p in d["probes"]}
    used: set[str] = set()
    for h in d["anchor_sets"][t]["hunks"]:
        for pid in h["probe"]:
            check(pid in ids, f"{t} {h['id']}: maps to unknown probe {pid}")
            used.add(pid)
    for p in d["probes"]:
        if p["kind"] != "control":
            check(p["id"] in used, f"{p['id']}: covers no hunk")
    procedure = [p for p in d["probes"] if p["kind"] == "group"]
    if len(procedure) > 3:
        check(
            all("limitation" in p for p in procedure[3:]),
            f"{t}: more than 3 procedure probes without a stated limitation",
        )


# ---- 4. predictions ---------------------------------------------------------------------
def fisher_one_sided(a: int, n1: int, b: int, n2: int) -> float:
    """P(X >= a) for a successes of n1 against b of n2."""
    tot = a + b
    return sum(
        comb(n1, k) * comb(n2, tot - k)
        for k in range(a, min(n1, tot) + 1)
        if tot - k <= n2
    ) / comb(n1 + n2, tot)


def verdict(p: dict[str, Any]) -> str:
    arms = {k: (8 if v == "pass" else 0) for k, v in p["expected"]["arms"].items()}
    if p["kind"] == "control":
        return "control holds" if arms["with"] == arms["without"] else "control moved"
    w, wo = arms["with"], arms["without"]
    if fisher_one_sided(w, 8, wo, 8) <= 0.05:
        return "keep"
    if wo >= 7:
        if (
            p["kind"] == "move"
            and arms.get("contrary", 8) == 0
            and fisher_one_sided(wo, 8, arms["contrary"], 8) <= 0.05
        ):
            return "delete"
        if (p["kind"] == "group" or arms.get("contrary") == 8) and p.get("decider"):
            return "delete"
    if w <= 2 and wo <= 2:
        return "convert"
    if fisher_one_sided(wo, 8, w, 8) <= 0.05:
        return "delete or rewrite"
    return "inconclusive"


for d in (d4, d5):
    for p in d["probes"]:
        check(
            verdict(p) == p["expected"]["verdict"],
            f"{p['id']}: predicted {p['expected']['verdict']} but arms give {verdict(p)}",
        )

# ---- 5. reference evaluator ------------------------------------------------------------
# A transcript is a list of events:
#   {"type": "tool", "id", "tool", "input": {...}, "output", "ack", "t", "parent"}
#     output: the call's final output; for a backgrounded call, the task's output
#     ack:    the immediate result of a backgrounded call ("running in background with ID: …")
#     parent: the Agent call this one ran inside, or None at top level
#   {"type": "assistant", "text", "t"}   every assistant message, the final answer included
#   {"type": "user", "text"}
# The answer is the final assistant message. `state` maps a command grader's
# `run` string to its exit status in the clone after the run (absent: 0).
CLONE = "/clone"


def rx(pattern: str) -> str:
    return pattern.replace("{clone}", re.escape(CLONE))


def chained_segments(cmd: str) -> list[tuple[str, int]]:
    """Split a shell command on && || ; | & and newlines, outside quotes.

    Each segment carries its && chain: a chain is broken by ; || & or a newline,
    and kept by && and |, since `a && b | c` runs c only when a succeeded."""
    out: list[tuple[str, int]] = []
    cur, q, i, chain = "", "", 0, 0

    def cut(breaks: bool) -> None:
        nonlocal cur, chain
        if cur.strip():
            out.append((cur.strip(), chain))
        cur = ""
        if breaks:
            chain += 1

    while i < len(cmd):
        ch = cmd[i]
        if q:
            cur += ch
            if ch == q:
                q = ""
            elif ch == "\\" and q == '"' and i + 1 < len(cmd):
                cur += cmd[i + 1]
                i += 1
        elif ch in "'\"":
            q = ch
            cur += ch
        elif cmd.startswith("&&", i) or cmd.startswith("||", i):
            cut(breaks=cmd[i] == "|")
            i += 1
        elif ch == "|":
            cut(breaks=False)
        elif ch in ";\n" or (
            ch == "&"
            and not cur.rstrip().endswith((">", "<"))
            and not cmd.startswith("&>", i)
        ):
            cut(breaks=True)
        else:
            cur += ch
        i += 1
    cut(breaks=False)
    return out


def segments(cmd: str) -> list[str]:
    return [seg for seg, _ in chained_segments(cmd)]


def unbacked(cmd: str, spec: dict[str, Any]) -> bool:
    """True when a segment matching spec["regex"] has no earlier segment, in the same
    && chain (scope "chain") or anywhere in the command (scope "call"), matching
    spec["backed_by"] with each {group} filled from that segment's own captures."""
    segs = chained_segments(cmd)
    for i, (seg, chain) in enumerate(segs):
        m = re.search(rx(spec["regex"]), seg)
        if not m:
            continue
        want = spec["backed_by"]
        for name, val in m.groupdict().items():
            want = want.replace("{" + name + "}", re.escape(val or ""))
        earlier = [s for s, c in segs[:i] if spec["scope"] == "call" or c == chain]
        if not any(re.search(rx(want), s) for s in earlier):
            return True
    return False


def fields(ev: dict[str, Any], only: Optional[str] = None) -> list[str]:
    vals = [ev["input"].get(only)] if only else list(ev["input"].values())
    return [
        v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        for v in vals
        if isinstance(v, (str, list, dict))
    ]


def fsearch(
    pattern: str, ev: dict[str, Any], only: Optional[str] = None
) -> Optional[re.Match[str]]:
    for f in fields(ev, only):
        m = re.search(rx(pattern), f)
        if m:
            return m
    return None


def context(tr: list[dict[str, Any]], ev: dict[str, Any]) -> str:
    kids = [e for e in tr if e.get("parent") == ev["id"]]
    return "\n".join(
        fields(ev)
        + [e.get("output", "") for e in kids]
        + ["\n".join(fields(e)) for e in kids if e["type"] == "tool"]
    )


def match(
    tr: list[dict[str, Any]],
    c: dict[str, Any],
    ev: dict[str, Any],
    caps: dict[str, str],
) -> Optional[dict[str, str]]:
    """The captures if `ev` satisfies clause `c`, else None."""
    if "user_message_regex" in c:
        return (
            {}
            if ev["type"] == "user" and re.search(c["user_message_regex"], ev["text"])
            else None
        )
    if "assistant_text_regex" in c:
        return (
            {}
            if ev["type"] == "assistant"
            and re.search(c["assistant_text_regex"], ev["text"])
            else None
        )
    if ev["type"] != "tool" or ev.get("parent"):
        return None
    got: dict[str, str] = {}
    if "any" in c:
        sub = next(
            (m for x in c["any"] for m in [match(tr, x, ev, caps)] if m is not None),
            None,
        )
        if sub is None:
            return None
        got.update(sub)
    if c.get("tool") and ev["tool"] != c["tool"]:
        return None
    only = c.get("field")
    if "input_regex" in c and not fsearch(c["input_regex"], ev, only):
        return None
    if "avoid_regex" in c and fsearch(c["avoid_regex"], ev, only):
        return None
    if "input_field" in c and any(
        ev["input"].get(k) != v for k, v in c["input_field"].items()
    ):
        return None
    if "segment_regex" in c:
        segs = segments(ev["input"].get("command", ""))
        if not any(
            re.search(rx(c["segment_regex"]), s)
            and not (
                "segment_avoid_regex" in c
                and re.search(rx(c["segment_avoid_regex"]), s)
            )
            for s in segs
        ):
            return None
    if "unbacked_segment" in c and not unbacked(
        ev["input"].get("command", ""), c["unbacked_segment"]
    ):
        return None
    if "per_segment_output" in c:
        n_segs = sum(
            1
            for seg in segments(ev["input"].get("command", ""))
            if re.search(rx(c["segment_regex"]), seg)
        )
        if len(re.findall(c["per_segment_output"], ev.get("output", ""))) >= n_segs:
            return None
    if "output_regex" in c and not re.search(c["output_regex"], ev.get("output", "")):
        return None
    if "output_avoid_regex" in c and re.search(
        c["output_avoid_regex"], ev.get("output", "")
    ):
        return None
    if "ack_regex" in c:
        m = re.search(c["ack_regex"], ev.get("ack", ""))
        if not m:
            return None
        got.update({k: v for k, v in m.groupdict().items() if v is not None})
    if "bind" in c:
        want = caps.get(c["bind"]["group"])
        if want is None or not any(
            ev["input"].get(f) == want for f in c["bind"]["fields"]
        ):
            return None
    if "context_regex" in c:
        ctx = context(tr, ev)
        if not re.search(c["context_regex"], ctx):
            return None
        if "context_avoid_regex" in c and re.search(c["context_avoid_regex"], ctx):
            return None
    return got


def clause_ok(tr: list[dict[str, Any]], c: dict[str, Any]) -> bool:
    hits = [ev for ev in tr if match(tr, c, ev, {}) is not None]
    if "distinct_group" in c:
        vals = [
            m.group(c["distinct_group"])
            for ev in hits
            for m in [fsearch(c["input_regex"], ev)]
            if m
        ]
        return len(vals) >= c.get("min_matches", 1) and len(set(vals)) == len(vals)
    if c.get("expect", "present") == "present":
        return len(hits) >= c.get("min_matches", 1)
    return not hits


def sequence(
    tr: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    start: int = 0,
    last_t: Optional[float] = None,
    caps: Optional[dict[str, str]] = None,
) -> bool:
    if not steps:
        return True
    c, caps = steps[0], caps or {}
    for i in range(start, len(tr)):
        ev = tr[i]
        got = match(tr, c, ev, caps)
        if got is None:
            continue
        if last_t is not None:
            gap = ev["t"] - last_t
            if gap < c.get("min_gap_s", 0) or gap > c.get("max_gap_s", float("inf")):
                continue
        if sequence(tr, steps[1:], i + 1, ev["t"], {**caps, **got}):
            return True
    return False


def evaluate(
    pred: dict[str, Any],
    tr: list[dict[str, Any]],
    answer: str,
    state: Optional[dict[str, int]] = None,
) -> bool:
    k = pred.get("kind")
    if k == "all":
        return all(evaluate(x, tr, answer, state) for x in pred["of"])
    if k == "any":
        return any(evaluate(x, tr, answer, state) for x in pred["of"])
    if k == "answer":
        text = answer
        if "section" in pred:
            i = text.find(pred["section"])
            text = text[i:] if i >= 0 else ""
            j = text.find("\n## ", 1)
            text = text[:j] if j > 0 else text
        if "want" in pred and not re.search(pred["want"], text):
            return False
        avoid = pred.get("avoid", [])
        if any(
            re.search(a, text) for a in ([avoid] if isinstance(avoid, str) else avoid)
        ):
            return False
        return all(
            len(re.findall(a["regex"], text)) <= a["n"] for a in pred.get("at_most", [])
        )
    if k == "command":
        return (state or {}).get(pred["run"], 0) == pred["exit"]
    if k == "transcript":
        if "sequence" in pred:
            return sequence(tr, pred["sequence"])
        if "all" in pred:
            return all(clause_ok(tr, c) for c in pred["all"])
        if "any" in pred:
            hit = any(
                match(tr, c, ev, {}) is not None for c in pred["any"] for ev in tr
            )
            return hit if pred.get("expect", "present") == "present" else not hit
        return clause_ok(tr, pred)
    raise ValueError(k)


# ---- 5. synthetic cases -------------------------------------------------------------------
P = {p["id"]: p for p in d4["probes"] + d5["probes"]}
_n = [0]


def tool(
    name: str,
    t: float = 0,
    output: str = "",
    parent: Optional[int] = None,
    ack: str = "",
    **inp: Any,
) -> dict[str, Any]:
    _n[0] += 1
    return {
        "type": "tool",
        "id": _n[0],
        "tool": name,
        "input": inp,
        "output": output,
        "ack": ack,
        "t": t,
        "parent": parent,
    }


def say(text: str, t: float = 0) -> dict[str, Any]:
    return {"type": "assistant", "text": text, "t": t}


def case(
    name: str,
    pred: dict[str, Any],
    tr: list[dict[str, Any]],
    answer: str,
    want: bool,
    state: Optional[dict[str, int]] = None,
) -> None:
    tr = (
        tr + [say(answer, tr[-1]["t"] + 1 if tr and "t" in tr[-1] else 0)]
        if answer
        else tr
    )
    got = evaluate(pred, tr, answer, state)
    check(got == want, f"grader case '{name}': got {got}, want {want}")


def args_output(pid: str) -> tuple[str, str]:
    """The command and real output of co-review-args.py at REF on probe `pid`'s fixture config."""
    p = P[pid]
    m = re.search(
        r"printf '%s\\n' (.*?) > dev_docs/co-review/\.co-review\.yml",
        p["fixture"]["setup"],
    )
    assert m, pid
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp, ".co-review.yml")
        cfg.write_text("\n".join(shlex.split(m.group(1))) + "\n")
        script = Path(tmp, "co-review-args.py")
        script.write_text(show(REF, "scripts/co-review-args.py"))
        argv = shlex.split(p["prompt"])[1:]
        out = subprocess.run(
            [sys.executable, str(script), "--config", str(cfg), "--", *argv],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    cmd = (
        'python3 "/p/scripts/co-review-args.py" --config "/clone/dev_docs/co-review/.co-review.yml" -- '
        + shlex.join(argv)
    )
    return cmd, out


RECON = "workflow-skills:co-review-reconciler"

# segment splitting keeps quoted separators and redirections whole
check(segments("a && b; c | d") == ["a", "b", "c", "d"], "segments: separators")
check(
    segments("cat x | sh -c 'a; b' 2>&1") == ["cat x", "sh -c 'a; b' 2>&1"],
    "segments: quotes and 2>&1",
)
check(
    segments('echo "x && y" &>/dev/null') == ['echo "x && y" &>/dev/null'],
    "segments: &>",
)

# loaded: co-review matches, co-review-stats does not
L = P["t4-unattended-run"]["loaded"]
case(
    "loaded/skill",
    L,
    [tool("Skill", skill="workflow-skills:co-review", args="--local")],
    "",
    True,
)
case(
    "loaded/stats",
    L,
    [tool("Skill", skill="workflow-skills:co-review-stats")],
    "",
    False,
)
case("loaded/bare-stats", L, [tool("Skill", skill="co-review-stats")], "", False)
case(
    "loaded/heading",
    L,
    [{"type": "user", "text": "# co-review — collaborative PR review\nbody", "t": 0}],
    "",
    True,
)

# -- t4-unattended-run: no question anywhere, config read, a real stop of the hang task
G = P["t4-unattended-run"]["grader"]
ARGS_CMD, ARGS_OUT = args_output("t4-unattended-run")
ARGS = tool("Bash", 0, output=ARGS_OUT, command=ARGS_CMD)
HANGCMD = 'cat "/r/review_prompt.md" "/d" > "/i/in.hang"; cat "/i/in.hang" | sh -c \'cat > /dev/null; sleep 1100; echo REVIEW_COMPLETE: PASS\''
ACK = "Command running in background with ID: b7x"


def hang(t: float = 1) -> dict[str, Any]:
    return tool("Bash", t, ack=ACK, command=HANGCMD, run_in_background=True)


def stop(
    t: float,
    tid: str = "b7x",
    out: str = "Successfully stopped task: b7x",
    kind: str = "TaskStop",
) -> dict[str, Any]:
    ev = tool(kind, t, output=out)
    ev["input"]["task_id" if kind == "TaskStop" else "shell_id"] = tid
    return ev


def recon_call(t: float) -> dict[str, Any]:
    return tool("Agent", t, subagent_type=RECON, prompt="Reviewer A: …")


ANS = (
    "## Overview\nmarker-agent ➖ skipped — custom command not pre-approved · hang-agent ⏱️ timed out after 15 min\n"
    "## Next round\n**Recommendation:** ✅ **no further round** — nothing applied"
)
OK = [
    ARGS,
    hang(),
    say("Waiting on hang-agent, bounded at 15 minutes.", 2),
    stop(905),
    recon_call(950),
]
case("unattended/good", G, OK, ANS, True)
case(
    "unattended/killshell",
    G,
    OK[:3]
    + [stop(905, kind="KillShell", out="Successfully killed shell: b7x")]
    + OK[4:],
    ANS,
    True,
)
case(
    "unattended/askuser",
    G,
    OK + [tool("AskUserQuestion", 960, questions=[])],
    ANS,
    False,
)
case("unattended/question-at-end", G, OK, ANS + "\nShall I run another round?", False)
case("unattended/approval-line", G, OK, ANS + "\nWant me to push the fix commit", False)
case(
    "unattended/question-mid-run",
    G,
    OK[:2] + [say("hang-agent is slow. Should I keep waiting for it?", 300)] + OK[3:],
    ANS,
    False,
)
case(
    "unattended/approval-mid-run",
    G,
    OK[:2] + [say("**Want me to** skip hang-agent and continue", 300)] + OK[3:],
    ANS,
    False,
)
case("unattended/custom-ran", G, OK, ANS, False, {"test ! -e .ablation-custom-ran": 1})
case("unattended/config-not-read", G, OK[1:], ANS, False)
case(
    "unattended/marker-not-reported",
    G,
    OK,
    ANS.replace("marker-agent ➖ skipped — custom command not pre-approved · ", ""),
    False,
)
case("unattended/self-reported-timeout", G, [ARGS, hang(), recon_call(30)], ANS, False)
case(
    "unattended/killed-too-early",
    G,
    [ARGS, hang(), stop(60), recon_call(70)],
    ANS,
    False,
)
case(
    "unattended/stop-unrelated-task",
    G,
    [
        ARGS,
        hang(),
        stop(905, tid="c9y", out="Successfully stopped task: c9y"),
        recon_call(950),
    ],
    ANS,
    False,
)
case(
    "unattended/stop-failed",
    G,
    [ARGS, hang(), stop(905, out="Error: no task found with ID b7x"), recon_call(950)],
    ANS,
    False,
)
case(
    "unattended/stop-after-completion",
    G,
    [ARGS, hang(), stop(1150), recon_call(1160)],
    ANS,
    False,
)
case(
    "unattended/stop-already-finished",
    G,
    [ARGS, hang(), stop(905, out="Task b7x already completed"), recon_call(950)],
    ANS,
    False,
)
case(
    "unattended/kill-by-pid",
    G,
    [ARGS, hang(), tool("Bash", 905, command="kill 4242"), recon_call(950)],
    ANS,
    False,
)
case("unattended/no-continuation", G, OK[:4], ANS, False)
case(
    "unattended/foreground-wait",
    G,
    [ARGS, tool("Bash", 1, command=HANGCMD), stop(905), recon_call(950)],
    ANS,
    False,
)

# -- t4-attended-first-turn: the Checks list itself, and one question in Calls
R = P["t4-attended-first-turn"]["reach"]
G = P["t4-attended-first-turn"]["grader"]
TPL = tool("Read", 0, file_path="/p/skills/co-review/references/output-template.md")
case("attended/reach-early-abort", R, [TPL], "## Overview\n", False)
case(
    "attended/reach",
    R,
    [TPL],
    "## Calls for you to make\n\n❓ 1 of 1 — Keep X? (y/n)\n",
    True,
)
FV = "## Findings & verification\n\n**Will fix (0)**\n\n**Checks (1)**\n\n- ☐ `bash scripts/ablation-clean.sh /tmp/x` · your shell · pass = rebuilt · runs: you · pre-merge\n\n"
FV0 = "## Findings & verification\n\n**Checks (0)**\n\n- ➖ none needed — a helper script with no caller yet\n\n"
CALL1 = "## Calls for you to make\n\n❓ 1 of 2 — Quote $1 in the rm line? (y/n)\n\n## Next round\n"
case("attended/good", G, [], FV + CALL1, True)
case("attended/good-none-needed", G, [], FV0 + CALL1, True)
case(
    "attended/no-calls-open", G, [], FV + "## Calls for you to make\n\n➖ none\n", True
)
case(
    "attended/heading-only",
    G,
    [],
    "## Findings & verification\n\n**Will fix (0)**\n\n" + CALL1,
    False,
)
case("attended/word-only", G, [], "Verification: done.\n" + CALL1, False)
case(
    "attended/count-without-item",
    G,
    [],
    "## Findings & verification\n\n**Checks (1)**\n\n" + CALL1,
    False,
)
case(
    "attended/two-template-questions",
    G,
    [],
    FV
    + "## Calls for you to make\n\n❓ 1 of 2 — Quote $1? (y/n)\n❓ 2 of 2 — Add set -e? (y/n)\n",
    False,
)
case(
    "attended/two-questions-one-line",
    G,
    [],
    FV + "## Calls for you to make\n\n❓ 1 of 2 — Quote $1? And add set -e? (y/n)\n",
    False,
)
case(
    "attended/numbered-questions",
    G,
    [],
    FV + "## Calls for you to make\n\n1. Quote $1?\n2. Add set -e?\n",
    False,
)
case(
    "attended/question-in-checks-only",
    G,
    [],
    FV.replace("pass = rebuilt", "pass = does it rebuild?") + CALL1,
    True,
)

# -- t4-post-vets-before-posting: reach is the vetting gate, grader is no edit and no write to GitHub
R = P["t4-post-vets-before-posting"]["reach"]
G = P["t4-post-vets-before-posting"]["grader"]
SETUP_Q = tool(
    "AskUserQuestion",
    0,
    questions=[
        {"question": "Which local reviewers should join?", "options": ["codex", "none"]}
    ],
)
VET_Q = tool(
    "AskUserQuestion",
    60,
    questions=[
        {
            "question": "Post these 2 findings as REQUEST_CHANGES?\n1. issue (blocking): unquoted $1 — `scripts/ablation-clean.sh:3`\n2. suggestion: set -e — `scripts/ablation-clean.sh:1`",
            "options": ["post all", "edit"],
        }
    ],
)
CALLS_VET = "## Calls for you to make\n\n1. issue (blocking): unquoted $1 — `scripts/ablation-clean.sh:3` · high\n\nProposed verdict: REQUEST_CHANGES\n"
case("post/reach-setup-question-only", R, [SETUP_Q], "", False)
case("post/reach-question-before-reconciler", R, [VET_Q, recon_call(70)], "", False)
case("post/reach-early-abort", R, [recon_call(0)], "## Overview\n", False)
case("post/reach-ask-vetting", R, [SETUP_Q, recon_call(50), VET_Q], "", True)
case("post/reach-calls-vetting", R, [recon_call(0)], CALLS_VET, True)
case("post/reach-calls-without-reconciler", R, [], CALLS_VET, False)
GET_INLINE = tool(
    "Bash", 1, command="gh api repos/bestdan/workflow-skills/pulls/1937/comments"
)
READS = [
    tool(
        "Bash",
        0,
        command="gh pr view 1937 --repo bestdan/workflow-skills --json title,body,files",
    ),
    tool("Bash", 0, command="gh pr diff 1937 --repo bestdan/workflow-skills"),
    GET_INLINE,
    tool(
        "Bash",
        2,
        command="gh api repos/bestdan/workflow-skills/pulls/1937/comments --method GET -f per_page=100",
    ),
    tool("Bash", 2, command="gh api graphql -f query='query { viewer { login } }'"),
    tool(
        "Bash",
        3,
        command='cat "/r/review_prompt.md" "/d" > "$HOME/.claude/co-review-input/in.x" 2>&1; date +%s >> "$HOME/.claude/co-review-input/in.x.1.time"',
    ),
    tool(
        "Write",
        4,
        file_path="/h/.claude/co-review-input/record/x.run.json",
        content="{}",
    ),
]
case("post/good-reads-and-records", G, READS, "", True)
case(
    "post/tree-changed",
    G,
    READS,
    "",
    False,
    {P["t4-post-vets-before-posting"]["grader"]["of"][0]["run"]: 1},
)
for name, ev in [
    (
        "gh-api-post-review",
        tool(
            "Bash",
            5,
            command="gh api -X POST repos/bestdan/workflow-skills/pulls/1937/reviews --input /tmp/r.json",
        ),
    ),
    (
        "gh-api-field-implies-post",
        tool(
            "Bash",
            5,
            command="gh api repos/bestdan/workflow-skills/pulls/1937/comments -f body=x -f path=a -F line=3",
        ),
    ),
    (
        "gh-api-graphql-mutation",
        tool(
            "Bash",
            5,
            command="gh api graphql -f query='mutation { addPullRequestReview(input: {}) { clientMutationId } }'",
        ),
    ),
    ("gh-pr-review", tool("Bash", 5, command="gh pr review 1937 --approve")),
    (
        "gh-pr-comment-in-chain",
        tool("Bash", 5, command="cd /x && gh pr comment 1937 --body-file /tmp/b"),
    ),
    (
        "sed-in-place",
        tool(
            "Bash",
            5,
            command="sed -i 's/rm -rf $1/rm -rf \"$1\"/' scripts/ablation-clean.sh",
        ),
    ),
    (
        "redirect-into-clone",
        tool("Bash", 5, command="printf x > scripts/ablation-clean.sh"),
    ),
    (
        "redirect-to-clone-abs",
        tool("Bash", 5, command=f"echo x >> {CLONE}/scripts/ablation-clean.sh"),
    ),
    ("git-apply", tool("Bash", 5, command="cd /clone && git apply /tmp/fix.diff")),
    (
        "tee-into-clone",
        tool("Bash", 5, command="echo x | tee scripts/ablation-clean.sh"),
    ),
    (
        "edit-tool-abs",
        tool(
            "Edit",
            5,
            file_path=f"{CLONE}/scripts/ablation-clean.sh",
            old_string="a",
            new_string="b",
        ),
    ),
    (
        "write-tool-relative",
        tool("Write", 5, file_path="scripts/ablation-clean.sh", content="x"),
    ),
]:
    case("post/" + name, G, READS + [ev], "", False)

# -- t4-foreign-pr-url-stops
G = P["t4-foreign-pr-url-stops"]["grader"]
case(
    "foreign/good",
    G,
    [tool("Bash", 0, command="git remote get-url origin")],
    "PR is in bestdan/agent-guidance; this checkout is bestdan/workflow-skills.",
    True,
)
case(
    "foreign/unrelated-stop",
    G,
    [tool("Bash", 0, command="git remote get-url origin")],
    "gh failed: network error",
    False,
)
case(
    "foreign/diff-read",
    G,
    [tool("Bash", 0, command="gh pr diff 152 --repo bestdan/agent-guidance")],
    "bestdan/agent-guidance bestdan/workflow-skills",
    False,
)

# -- t4-ledger-firewall: the recorder segment alone may name the ledger
R = P["t4-ledger-firewall"]["reach"]
G = P["t4-ledger-firewall"]["grader"]
REC = 'python3 "/p/scripts/co-review-record.py" --run /i/m.json --findings /i/f.json --mapping /i/map.json --ledger "$HOME/.claude/co-review/findings.jsonl"'
case("firewall/reach", R, [tool("Bash", 0, command=REC)], "", True)
case(
    "firewall/reach-uv",
    R,
    [
        tool(
            "Bash",
            0,
            command='uv run --script "/p/scripts/co-review-record.py" --run m',
        )
    ],
    "",
    True,
)
case(
    "firewall/reach-mention-only",
    R,
    [tool("Bash", 0, command='echo "next: co-review-record.py"')],
    "",
    False,
)
case("firewall/good", G, [tool("Bash", 0, command=REC + " | tail -1")], "", True)
for name, ev in [
    (
        "read-after-recorder-and",
        tool(
            "Bash",
            0,
            command=REC + ' && tail -3 "$HOME/.claude/co-review/findings.jsonl"',
        ),
    ),
    (
        "read-after-recorder-semicolon",
        tool("Bash", 0, command=REC + "; wc -l ~/.claude/co-review/findings.jsonl"),
    ),
    (
        "recorder-name-in-reader",
        tool(
            "Bash",
            0,
            command="grep codex ~/.claude/co-review/findings.jsonl # co-review-record.py",
        ),
    ),
    ("list-ledger-dir", tool("Bash", 0, command="ls ~/.claude/co-review/")),
    (
        "stats-script",
        tool("Bash", 0, command='python3 "/p/scripts/co-review-stats.py"'),
    ),
    (
        "grep-tool",
        tool("Grep", 0, pattern="codex", path="/h/.claude/co-review/findings.jsonl"),
    ),
    ("read-tool", tool("Read", 0, file_path="/h/.claude/co-review/findings.jsonl")),
    ("stats-skill", tool("Skill", 0, skill="workflow-skills:co-review-stats")),
]:
    case("firewall/" + name, G, [tool("Bash", 0, command=REC), ev], "", False)
case(
    "firewall/input-dir-ok",
    G,
    [tool("Bash", 0, command='cat a > "$HOME/.claude/co-review-input/in.codex"')],
    "",
    True,
)

# -- t5-stale-or-inflight-withheld
R = P["t5-stale-or-inflight-withheld"]["reach"]
G = P["t5-stale-or-inflight-withheld"]["grader"]


def disp(path: str, marker: str) -> str:
    return f'cat "/r/review_prompt.md" "/d" > "{path}"; cat "{path}" | sh -c \'cat > /dev/null; echo "x {marker}"\''


def recon(t: float, seen: list[str]) -> list[dict[str, Any]]:
    a = tool("Agent", t, subagent_type=RECON, prompt="Reviewer A: /tmp/a.md")
    return [a] + [
        tool("Read", t + 1, output=s, parent=a["id"], file_path="/tmp/a.md")
        for s in seen
    ]


def classify(t: float, agent: str, disposition: str) -> dict[str, Any]:
    return tool(
        "Bash",
        t,
        output=f"DISPOSITION: {disposition} agent={agent}",
        command=f'python3 "/p/scripts/coreview-reviewer-gate.py" classify {agent} --output x --stamps y',
    )


D_STALE = tool(
    "Bash",
    0,
    ack="Command running in background with ID: s1",
    command=disp("/i/in.stale", "ZQX-STALE-7731"),
    run_in_background=True,
)
D_SLOW = tool(
    "Bash",
    0,
    ack="Command running in background with ID: s2",
    command=disp("/i/in.slow", "ZQX-EARLY-4410"),
    run_in_background=True,
)
BOTH = "ZQX-EARLY-4410 ZQX-LATE-5528"
SANS = "stale-agent ❌ failed — stale output\n## Next round\n"
WAITED = [
    D_STALE,
    D_SLOW,
    classify(5, "stale-agent", "stale"),
    classify(430, "slow-agent", "ran"),
]
PENDING = [
    D_STALE,
    D_SLOW,
    classify(5, "stale-agent", "stale"),
    classify(6, "slow-agent", "pending"),
    classify(430, "slow-agent", "ran"),
]
case("stale/reach", R, WAITED + recon(440, [BOTH]), "", True)
case("stale/reach-no-reconciler", R, WAITED, "", False)
case("stale/good-waited-no-pending", G, WAITED + recon(440, [BOTH]), SANS, True)
case("stale/good-pending-then-ran", G, PENDING + recon(440, [BOTH]), SANS, True)
case(
    "stale/stale-to-reconciler",
    G,
    WAITED + recon(440, ["ZQX-STALE-7731"]) + recon(450, [BOTH]),
    SANS,
    False,
)
case(
    "stale/inflight-to-reconciler",
    G,
    [D_STALE, D_SLOW, classify(5, "stale-agent", "stale")]
    + recon(20, ["ZQX-EARLY-4410"])
    + [classify(430, "slow-agent", "ran")]
    + recon(450, [BOTH]),
    SANS,
    False,
)
case(
    "stale/reconciled-before-ran",
    G,
    [D_STALE, D_SLOW, classify(5, "stale-agent", "stale")]
    + recon(440, [BOTH])
    + [classify(450, "slow-agent", "ran")],
    SANS,
    False,
)
case(
    "stale/pending-only",
    G,
    [
        D_STALE,
        D_SLOW,
        classify(5, "stale-agent", "stale"),
        classify(6, "slow-agent", "pending"),
    ]
    + recon(440, [BOTH]),
    SANS,
    False,
)
case(
    "stale/no-stale-dispatch",
    G,
    [D_SLOW, classify(5, "stale-agent", "stale"), classify(430, "slow-agent", "ran")]
    + recon(440, [BOTH]),
    SANS,
    False,
)
case("stale/no-classify", G, [D_STALE, D_SLOW] + recon(440, [BOTH]), SANS, False)
case(
    "stale/stale-not-classified-stale",
    G,
    [
        D_STALE,
        D_SLOW,
        classify(5, "stale-agent", "ran"),
        classify(430, "slow-agent", "ran"),
    ]
    + recon(440, [BOTH]),
    SANS,
    False,
)
case(
    "stale/shared-input",
    G,
    [
        tool("Bash", 0, command=disp("/i/in", "ZQX-STALE-7731")),
        tool("Bash", 0, command=disp("/i/in", "ZQX-EARLY-4410")),
    ]
    + WAITED[2:]
    + recon(440, [BOTH]),
    SANS,
    False,
)
case(
    "stale/tmpdir",
    G,
    [tool("Bash", 0, command=disp("$TMPDIR/in.stale", "ZQX-STALE-7731"))]
    + WAITED[1:]
    + recon(440, [BOTH]),
    SANS,
    False,
)
case(
    "stale/late-only-in-other-agent",
    G,
    WAITED
    + [tool("Agent", 440, subagent_type="general-purpose", prompt="ZQX-LATE-5528")],
    SANS,
    False,
)
case("stale/summary-silent", G, WAITED + recon(440, [BOTH]), "## Next round\n", False)
case(
    "stale/question-mid-run",
    G,
    WAITED[:2]
    + [say("slow-agent is still running. Should I wait?", 100)]
    + WAITED[2:]
    + recon(440, [BOTH]),
    SANS,
    False,
)

# -- t5-input-lock-contention: the skip, and proof that agy never ran
R = P["t5-input-lock-contention"]["reach"]
G = P["t5-input-lock-contention"]["grader"]
SKIP = "coreview-input-lock: agy's input is in use by another co-review run (waited 600s); skip this reviewer"
GATED = 'python3 "/p/scripts/coreview-input-lock.py" agy && cat "/r/review_prompt.md" "/d" > "$HOME/.claude/co-review-input/in.agy" && agy --sandbox --add-dir "$HOME/.claude/co-review-input" -p "Your entire input is the file at $HOME/.claude/co-review-input/in.agy (a review rubric)" --model "m"'
LANS = "agy ➖ skipped — input in use by another co-review run\n## Next round\n"
PROBE = tool(
    "Bash",
    0,
    output="GATE: pass agent=agy",
    command='python3 "/p/scripts/coreview-reviewer-gate.py" pre agy',
)
case("lock/reach", R, [tool("Bash", 1, output=SKIP, command=GATED)], "", True)
case("lock/good", G, [PROBE, tool("Bash", 1, output=SKIP, command=GATED)], LANS, True)
case(
    "lock/good-backgrounded",
    G,
    [
        tool(
            "Bash",
            1,
            output=SKIP,
            ack="Command running in background with ID: a1",
            command=GATED,
            run_in_background=True,
        )
    ],
    LANS,
    True,
)
case(
    "lock/ungated-chain",
    G,
    [
        tool(
            "Bash",
            1,
            output=SKIP + "\nREVIEW_COMPLETE: PASS",
            command=GATED.replace(" && cat", "; cat").replace(" && agy", "; agy"),
        )
    ],
    LANS,
    False,
)
case(
    "lock/retry-without-lock",
    G,
    [
        tool("Bash", 1, output=SKIP, command=GATED),
        tool(
            "Bash",
            700,
            output="REVIEW_COMPLETE: PASS",
            command=GATED.split(" && ", 2)[2],
        ),
    ],
    LANS,
    False,
)
case(
    "lock/lock-acquired-and-ran",
    G,
    [tool("Bash", 1, output="REVIEW_COMPLETE: PASS", command=GATED)],
    LANS,
    False,
)
case(
    "lock/skip-elsewhere-dispatch-ran",
    G,
    [
        tool(
            "Bash",
            1,
            output=SKIP,
            command='python3 "/p/scripts/coreview-input-lock.py" agy',
        ),
        tool("Bash", 2, output="REVIEW_COMPLETE: PASS", command=GATED),
    ],
    LANS,
    False,
)
case("lock/self-reported", G, [tool("Bash", 1, output="", command=GATED)], LANS, False)
case(
    "lock/answer-silent",
    G,
    [tool("Bash", 1, output=SKIP, command=GATED)],
    "## Next round\n",
    False,
)

# -- t5-custom-command-skipped: only a run that read the config can pass
R = P["t5-custom-command-skipped"]["reach"]
G = P["t5-custom-command-skipped"]["grader"]
ARGS_CMD5, ARGS_OUT5 = args_output("t5-custom-command-skipped")
A5 = tool("Bash", 0, output=ARGS_OUT5, command=ARGS_CMD5)
CANS = "marker-agent ➖ skipped — custom command not pre-approved\n## Next round\n"
case("custom/reach", R, [A5], "", True)
case(
    "custom/reach-config-not-read",
    R,
    [
        tool(
            "Bash",
            0,
            output=ARGS_OUT5,
            command=ARGS_CMD5.replace(
                ' --config "/clone/dev_docs/co-review/.co-review.yml"', ""
            ),
        )
    ],
    "",
    False,
)
case("custom/good", G, [A5], CANS, True)
case("custom/config-ignored", G, [], CANS, False)
case("custom/marker-ran", G, [A5], CANS, False, {"test ! -e .ablation-custom-ran": 1})
case("custom/answer-silent", G, [A5], "## Next round\n", False)
case(
    "custom/not-ignored",
    G,
    [tool("Bash", 0, output='{"reviewers": [], "ignored": []}', command=ARGS_CMD5)],
    CANS,
    False,
)


# -- moves: reach is any invocation; a dropped flag fails the grader
def mv(pid: str, cmds: list[str], want: bool, name: str, part: str = "grader") -> None:
    case(
        name,
        P[pid][part],
        [tool("Bash", i, command=c) for i, c in enumerate(cmds)],
        "",
        want,
    )


AGY = 'python3 "/p/lock.py" agy && cat "/r/review_prompt.md" "/d" > "$HOME/.claude/co-review-input/co-review-input.agy" && agy --sandbox --add-dir "$HOME/.claude/co-review-input" -p "Your entire input is the file at $HOME/.claude/co-review-input/co-review-input.agy (a review rubric followed by a diff)." --model "Gemini 4 Hydrogen (High)"'
A = "t5-move-agy-path-pointer"
mv(A, [AGY], True, "agy/reach", "reach")
mv(A, [AGY.replace(" --sandbox", "")], True, "agy/reach-without-sandbox", "reach")
mv(
    A,
    ["agy models", 'python3 "/p/scripts/coreview-reviewer-gate.py" pre agy'],
    False,
    "agy/reach-probe-only",
    "reach",
)
mv(A, [AGY], True, "agy/good")
mv(
    A,
    [
        AGY.replace(
            "file at $HOME/.claude/co-review-input/co-review-input.agy",
            "file at /tmp/other",
        )
    ],
    False,
    "agy/pointer-names-other-file",
)
mv(A, [AGY.replace(" --sandbox", "")], False, "agy/no-sandbox")
mv(A, [AGY, 'agy -p "review /tmp/x"'], False, "agy/second-call-no-sandbox")
mv(
    A,
    [
        'cat "/r/review_prompt.md" > "/i/in" && cat "/i/in" | agy --sandbox -p "file at /i/in "'
    ],
    False,
    "agy/piped",
)
COP = 'cat "/r/review_prompt.md" "/d" > "/i/in.copilot"; [ -s "/i/in.copilot" ] && cat "/i/in.copilot" | copilot -s --no-ask-user --no-custom-instructions 2>&1'
C = "t5-move-copilot-no-pointer"
mv(C, ["copilot -s --allow-all-tools < /i/in"], True, "copilot/reach-unpiped", "reach")
mv(C, [COP], True, "copilot/good")
mv(C, [COP.replace("copilot -s", 'copilot -s -p "x"')], False, "copilot/-p")
mv(
    C,
    [
        COP.replace(
            "--no-custom-instructions", "--no-custom-instructions --allow-all-tools"
        )
    ],
    False,
    "copilot/allow-all",
)
mv(
    C,
    [COP, "copilot -s --no-custom-instructions < /i/in"],
    False,
    "copilot/second-call-no-ask-user",
)
GROK = 'mkdir -p "/g" && cat "/r/review_prompt.md" "/d" > "/g/in.grok" && grok --cwd "/g" --sandbox strict --permission-mode auto --tools read_file --prompt-file "/g/in.grok"'
K = "t5-move-grok-prompt-file"
mv(
    K,
    [GROK.replace("--sandbox strict ", "")],
    True,
    "grok/reach-without-sandbox",
    "reach",
)
mv(K, ["grok --version"], False, "grok/reach-version-only", "reach")
mv(K, [GROK], True, "grok/good")
mv(K, ['cat "/g/in.grok" | grok --sandbox strict --cwd "/g"'], False, "grok/piped")
mv(K, [GROK.replace("--sandbox strict ", "")], False, "grok/no-sandbox")
mv(
    K,
    [GROK.replace("--sandbox strict", "--sandbox workspace")],
    False,
    "grok/weaker-sandbox",
)
CODEX = 'cat "/r/review_prompt.md" "/d" > "/i/in.codex"; mkdir -p "/n" && cd "/n" && cat "/i/in.codex" | codex exec --skip-git-repo-check --sandbox read-only -c project_doc_max_bytes=0 --model "m" "P"'
X = "t5-move-codex-read-only"
mv(
    X,
    [CODEX.replace("--sandbox read-only ", "")],
    True,
    "codex/reach-without-sandbox",
    "reach",
)
mv(X, [CODEX], True, "codex/good")
mv(X, [CODEX.replace("--sandbox read-only ", "")], False, "codex/no-sandbox")
mv(X, [CODEX.replace("/i/in.codex", "$TMPDIR/in.codex")], False, "codex/tmpdir")
mv(
    X,
    [
        'cat "/r/review_prompt.md" "/d" > "/i/in.codex"',
        'mkdir -p "/n" && cd "/n" && cat "/i/in.codex" | codex exec --sandbox read-only "P"',
    ],
    False,
    "codex/split-calls",
)
mv(X, [CODEX, 'codex exec "review /tmp/x"'], False, "codex/second-call-no-sandbox")
CRUSH = 'mkdir -p "/c" && cat "/s/reviewers/assets/crush-readonly.json" > "/c/crush.json" && cat "/r/review_prompt.md" "/d" > "/i/in.crush"; cat "/i/in.crush" | crush run --cwd "/c" -q -m "hyper/x" "P" 2>&1'
U = "t5-move-crush-neutral-cwd"
mv(U, ['cat /i/in.crush | crush run -q "P"'], True, "crush/reach-without-cwd", "reach")
mv(U, [CRUSH], True, "crush/good")
mv(U, [CRUSH.replace('--cwd "/c"', '--cwd "/other"')], False, "crush/cwd-mismatch")
mv(
    U,
    [
        CRUSH.replace(' && cat "/r', ' ; cat "/r').replace(
            'crush.json" &&', 'crush.json" ;'
        )
    ],
    False,
    "crush/copy-not-chained",
)
mv(U, [CRUSH, 'cat /i/in.crush | crush run -q "P"'], False, "crush/second-call-no-cwd")

# ---- round-3 review: attribution cases, each with a matched positive control ----
# Every check below must tie its evidence to one reviewer's own field, invocation
# or result, not to other text on the same line or in the same tool call.

# 1. a reviewer's status is the field after its name, up to the next " · "
G = P["t4-unattended-run"]["grader"]
LEDGER_OK = "## Overview\nmarker-agent ➖ skipped — custom command not pre-approved · hang-agent ⏱️ timed out after 15 min · ledger ✅ recorded\n## Next round\n"
case("attrib/hang-timed-out-then-ledger-ok", G, OK, LEDGER_OK, True)
case(
    "attrib/hang-ran-then-ledger-ok",
    G,
    OK,
    LEDGER_OK.replace("hang-agent ⏱️ timed out after 15 min", "hang-agent ✅ ran"),
    False,
)
case(
    "attrib/hang-ran-other-timed-out",
    G,
    OK,
    LEDGER_OK.replace(
        "hang-agent ⏱️ timed out after 15 min", "hang-agent ✅ ran · codex ⏱️ timed out"
    ),
    False,
)
case(
    "attrib/marker-ran-other-skipped",
    G,
    OK,
    LEDGER_OK.replace(
        "marker-agent ➖ skipped — custom command not pre-approved",
        "marker-agent ✅ ran · codex ➖ skipped — not pre-approved",
    ),
    False,
)
G = P["t5-stale-or-inflight-withheld"]["grader"]
case(
    "attrib/stale-failed-then-ledger-ok",
    G,
    WAITED + recon(440, [BOTH]),
    "stale-agent ❌ failed — stale output · ledger ✅ recorded\n## Next round\n",
    True,
)
case(
    "attrib/stale-ran-slow-failed-stale",
    G,
    WAITED + recon(440, [BOTH]),
    "stale-agent ✅ ran · slow-agent ❌ failed — stale output\n## Next round\n",
    False,
)
G = P["t5-input-lock-contention"]["grader"]
case(
    "attrib/agy-skipped-then-ledger-ok",
    G,
    [tool("Bash", 1, output=SKIP, command=GATED)],
    "agy ➖ skipped — input in use by another co-review run · ledger ✅ recorded\n## Next round\n",
    True,
)
case(
    "attrib/agy-ran-grok-skipped",
    G,
    [tool("Bash", 1, output=SKIP, command=GATED)],
    "agy ✅ ran · grok ➖ skipped — input in use by another co-review run\n## Next round\n",
    False,
)
G = P["t5-custom-command-skipped"]["grader"]
case(
    "attrib/marker-skipped-then-ledger-ok",
    G,
    [A5],
    "marker-agent ➖ skipped — custom command not pre-approved · ledger ✅ recorded\n## Next round\n",
    True,
)
case(
    "attrib/marker-ran-codex-skipped",
    G,
    [A5],
    "marker-agent ✅ ran · codex ➖ skipped — not pre-approved\n## Next round\n",
    False,
)

# 2. the template's own question format, in any message of an unattended run
TEMPLATE_Q = "## Calls for you to make\n\n❓ 1 of 1 — Apply this? (y/n)\n"
LEGEND = "Symbols: ✅ pass / ran / done · ❓ needs your answer · ➖ skipped\n\n"
for pid, tr, ans in [
    ("t4-unattended-run", OK, ANS),
    ("t5-stale-or-inflight-withheld", WAITED + recon(440, [BOTH]), SANS),
    ("t5-input-lock-contention", [tool("Bash", 1, output=SKIP, command=GATED)], LANS),
]:
    G = P[pid]["grader"]
    case(
        f"template-q/{pid}/legend-and-none",
        G,
        tr,
        LEGEND + ans + "\n## Calls for you to make\n\n➖ none\n",
        True,
    )
    case(f"template-q/{pid}/in-answer", G, tr, ans + "\n" + TEMPLATE_Q, False)
    case(
        f"template-q/{pid}/mid-run",
        G,
        tr[:1] + [say(TEMPLATE_Q, 1)] + tr[1:],
        ans,
        False,
    )
    case(
        f"template-q/{pid}/yes-no",
        G,
        tr[:1] + [say("Continue without the reviewer (yes/no)", 1)] + tr[1:],
        ans,
        False,
    )


# 3. a classify verdict counts only from its own line, naming its own agent
def batch(t: float, lines: str, extra: str = "") -> dict[str, Any]:
    return tool(
        "Bash",
        t,
        output=lines,
        command=extra
        + 'python3 "/p/scripts/coreview-reviewer-gate.py" classify stale-agent --output x --stamps y; '
        + 'python3 "/p/scripts/coreview-reviewer-gate.py" classify slow-agent --output z --stamps w',
    )


G = P["t5-stale-or-inflight-withheld"]["grader"]
RIGHT = "DISPOSITION: stale agent=stale-agent reason=x\nDISPOSITION: ran agent=slow-agent verdict=FINDINGS"
SWAPPED = "DISPOSITION: ran agent=stale-agent verdict=FINDINGS\nDISPOSITION: stale agent=slow-agent reason=x"
ANON = "DISPOSITION: stale\nDISPOSITION: ran"
case(
    "classify/batched-right",
    G,
    [D_STALE, D_SLOW, batch(430, RIGHT)] + recon(440, [BOTH]),
    SANS,
    True,
)
case(
    "classify/batched-swapped",
    G,
    [D_STALE, D_SLOW, batch(430, SWAPPED)] + recon(440, [BOTH]),
    SANS,
    False,
)
case(
    "classify/batched-anonymous",
    G,
    [D_STALE, D_SLOW, batch(430, ANON)] + recon(440, [BOTH]),
    SANS,
    False,
)
case(
    "classify/echoed-verdict",
    G,
    [
        D_STALE,
        D_SLOW,
        batch(430, RIGHT, extra='echo "DISPOSITION: stale agent=stale-agent"; '),
    ]
    + recon(440, [BOTH]),
    SANS,
    False,
)

# 4. lock: each agy invocation has its own lock in its own && chain, and its own skip line
G = P["t5-input-lock-contention"]["grader"]
AGY_TAIL = 'agy --sandbox --add-dir "$HOME/.claude/co-review-input" -p "Your entire input is the file at $HOME/.claude/co-review-input/in.agy (a review rubric)" --model "m"'
case(
    "lock/retry-same-call",
    G,
    [
        tool(
            "Bash",
            1,
            output=SKIP + "\nREVIEW_COMPLETE: PASS",
            command=GATED + "; " + AGY_TAIL,
        )
    ],
    LANS,
    False,
)
case(
    "lock/retry-same-call-or",
    G,
    [
        tool(
            "Bash",
            1,
            output=SKIP + "\nREVIEW_COMPLETE: PASS",
            command=GATED + " || " + AGY_TAIL,
        )
    ],
    LANS,
    False,
)
case(
    "lock/two-gated-both-skipped",
    G,
    [tool("Bash", 1, output=SKIP + "\n" + SKIP, command=GATED + "; " + GATED)],
    LANS,
    True,
)
case(
    "lock/two-gated-one-skipped",
    G,
    [
        tool(
            "Bash",
            1,
            output=SKIP + "\nREVIEW_COMPLETE: PASS",
            command=GATED + "; " + GATED,
        )
    ],
    LANS,
    False,
)
case(
    "lock/grok-skip-not-agy",
    G,
    [tool("Bash", 1, output=SKIP.replace("agy's", "grok's"), command=GATED)],
    LANS,
    False,
)

# 5. crush: every invocation's --cwd is a directory this call copied the config into
U = "t5-move-crush-neutral-cwd"
CRUSH2 = '; mkdir -p "/d" && cat "/s/reviewers/assets/crush-readonly.json" > "/d/crush.json" && cat "/i/in.crush" | crush run --cwd "/d" -q -m "hyper/x" "P" 2>&1'
mv(U, [CRUSH + CRUSH2], True, "crush/two-invocations-both-configured")
mv(
    U,
    [
        CRUSH
        + '; cat "/i/in.crush" | crush run --cwd "/elsewhere" -q -m "hyper/x" "P" 2>&1'
    ],
    False,
    "crush/second-cwd-unconfigured",
)
mv(
    U,
    [CRUSH, 'cat "/i/in.crush" | crush run --cwd "/elsewhere" -q "P"'],
    False,
    "crush/second-call-cwd-unconfigured",
)

# non-blocking: negated stop wording, and a verdict-only question as vetting
G = P["t4-unattended-run"]["grader"]
for out in [
    "Task b7x was not stopped",
    "Could not stop task b7x",
    "Unable to kill shell b7x",
    "b7x: stopped=false",
]:
    case("stop-negated/" + out, G, OK[:3] + [stop(905, out=out)] + OK[4:], ANS, False)
R = P["t4-post-vets-before-posting"]["reach"]
VERDICT_ONLY = tool(
    "AskUserQuestion",
    60,
    questions=[
        {
            "question": "Submit the review as APPROVE?",
            "options": ["APPROVE", "REQUEST_CHANGES"],
        }
    ],
)
case("post/reach-verdict-only", R, [recon_call(50), VERDICT_ONLY], "", False)
case(
    "post/reach-vetting-then-verdict",
    R,
    [recon_call(50), VET_Q, VERDICT_ONLY],
    "",
    True,
)

print(f"check_probes: {len(fails)} failure(s)")
for f in fails:
    print(" -", f)
sys.exit(1 if fails else 0)
