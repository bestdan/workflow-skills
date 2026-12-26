#!/usr/bin/env python3
"""Run agy on past reviews under several access settings and record the cost.

  measure.py select               pick the reviews (private: stays in the work dir)
  measure.py prepare              export each reviewed commit to its own copy
  measure.py batch <setting> <Rnn>...  run them side by side, reading the quota
                                  before and after; appends to rows.jsonl and
                                  batches.jsonl
  measure.py reparse              rebuild rows.jsonl from the saved streams

Everything goes under $AGY_COST_WORK (default ~/.cache/agy-access-cost), which
holds private code: never commit it. Only the numbers in the two .jsonl files
are published, rows.jsonl as runs.jsonl.
Reads the ledger, the opt-in list and the trial's run ids (to leave its reviews
out). Reads no finding, verdict or grade, and writes nothing in the trial or
co-review directories.
"""

import collections
import concurrent.futures
import glob
import json
import os
import random
import re
import subprocess
import sys
import time

H = os.path.expanduser("~/.claude/")
WORK = os.environ.get("AGY_COST_WORK") or os.path.expanduser("~/.cache/agy-access-cost")
FLOOR = float(os.environ.get("AGY_COST_FLOOR", "0.35"))  # of the 5-hour quota
SETTLE = 45  # seconds; 10 in the first two windows
HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(HERE, "../../../../scripts")
ENV = dict(os.environ, AGY_CLI_DISABLE_AUTO_UPDATE="true")

# The access clause of review_prompt.md, and what the trial put in its place.
CLAUSE = (
    "Review only what is below:\n"
    "do not explore the filesystem or retrieve any prior conversation or memory."
)
REPO_CLAUSE = (
    "Review what is below. You may\n"
    "also read files of the reviewed repository's snapshot, through the access your\n"
    "instructions name, but only to check a premise the change relies on: do not\n"
    "explore the filesystem any other way or retrieve any prior conversation or memory."
)
TAIL = (
    " Do NOT explore any other file, run commands, or retrieve any prior "
    "conversation or memory. If that file is missing or empty, output exactly NO "
    "INPUT and stop. Output findings as file:line, the issue, and a suggested "
    "fix. Read only."
)
HEAD = "Your entire input is the file at <INPUT> (a review rubric followed by a diff)."
POINTER = {
    "diff": HEAD + " Read that file and review ONLY it." + TAIL,
    "repo": HEAD
    + " Review ONLY that file, plus files under <EXPORT>, a read-only snapshot of "
    "the reviewed repository, and read those only to check a premise the diff "
    "relies on." + TAIL,
    "reader": HEAD
    + " Review ONLY that file, plus files of the reviewed repository read through "
    "the snapshot MCP server's tools (list_files, read_file), and read those only "
    "to check a premise the diff relies on." + TAIL,
}
FOCUS = (
    " First decide, from the diff alone, which findings you would report. Then "
    "open only the code that one of those findings rests on, and only the lines "
    "you need, and drop the finding if the code disproves it. If no finding rests "
    "on code outside the diff, open nothing."
)
HIGH, MEDIUM, LOW = (f"gemini-4-hydrogen-{e}" for e in ("high", "medium", "low"))
# setting: (access, model, focused prompt)
SETTINGS = {
    "diff": ("diff", HIGH, False),
    "repo": ("repo", HIGH, False),
    "repo-medium": ("repo", MEDIUM, False),
    "repo-low": ("repo", LOW, False),
    "repo-focus": ("repo", HIGH, True),
    "reader": ("reader", HIGH, False),
    "diff-medium": ("diff", MEDIUM, False),
    "diff-low": ("diff", LOW, False),
    "repo-medium-focus": ("repo", MEDIUM, True),
    "repo-low-focus": ("repo", LOW, True),
    "reader-medium-focus": ("reader", MEDIUM, True),
    "reader-low-focus": ("reader", LOW, True),
}


def load(name):
    with open(os.path.join(WORK, name)) as f:
        return json.load(f)


def save(path, obj):
    with open(path, "w") as f:
        json.dump(obj, f, indent=1)


def repo_dir(name):
    return os.path.expanduser("~/src/" + name.split("/")[1])


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    return r.stdout if r.returncode == 0 else None


def eligible():
    with open(H + "co-review-trial/consent.json") as f:
        consent = {k for k, v in json.load(f).items() if "agy" in v}
    trial = set()
    for p in glob.glob(H + "co-review-trial/runs/*/*/launch.json"):
        with open(p) as f:
            trial.add(json.load(f)["pair_key"]["run_id"])
    out = []
    with open(H + "co-review/findings.jsonl") as f:
        for line in f:
            r = json.loads(line)
            if (
                r["type"] != "run"
                or r.get("repo") not in consent
                or r["ts"] < "2026-12-06"
                or r["run_id"] in trial
                or r["mode"].get("local")
                or r["mode"].get("post")
                or not r.get("pr")
                or not any(
                    v["name"] == "agy" and v["disposition"] == "ran"
                    for v in r["reviewers"]
                )
            ):
                continue
            src = H + "co-review-input/co-review-input." + r["run_id"]
            if not os.path.isfile(src):
                continue
            with open(src, errors="replace") as g:
                text = g.read()
            head, base = r.get("head_sha"), r.get("base_sha")
            if text.count(CLAUSE) != 1 or not head or not base:
                continue
            if git(repo_dir(r["repo"]), "cat-file", "-e", head + "^{commit}") is None:
                continue
            out.append(
                dict(
                    run_id=r["run_id"],
                    repo=r["repo"],
                    pr=r["pr"],
                    head=head,
                    base=base,
                    bytes=len(text.encode()),
                )
            )
    return out


def select():
    """One random review per PR; then R01-R07 at even ranks of the lower 95% by
    input size, R08-R10 from the top 5% of all reviews (smallest, middle,
    largest of them), and R00, a probe near the median that is not among them."""
    rng = random.Random(2189)
    every = eligible()
    by = collections.defaultdict(list)
    for e in every:
        by[e["repo"], e["pr"]].append(e)
    ones = sorted((rng.choice(g) for g in by.values()), key=lambda e: e["bytes"])
    cut = sorted(e["bytes"] for e in every)[int(0.95 * len(every))]
    body = [e for e in ones if e["bytes"] < cut]
    top = [e for e in ones if e["bytes"] >= cut]
    picks = [body[int((i + 0.5) * len(body) / 7)] for i in range(7)]
    picks += [top[0], top[len(top) // 2], top[-1]]
    probe = next(e for e in body[len(body) // 2 :] if e not in picks)
    out = {f"R{i:02}": e for i, e in enumerate([probe, *picks])}
    os.makedirs(WORK, mode=0o700, exist_ok=True)
    save(os.path.join(WORK, "reviews.json"), out)
    print(f"{len(every)} eligible reviews of {len(ones)} PRs; top 5% from {cut} bytes")
    for k, e in out.items():
        print(k, e["bytes"])


def prepare():
    """co-review-snapshot.py's capture and export, with a store of our own."""
    revs = load("reviews.json")
    for k, e in revs.items():
        repo = repo_dir(e["repo"])
        base = (git(repo, "merge-base", e["base"], e["head"]) or b"").decode().strip()
        raw = os.path.join(WORK, k + ".raw")
        diff = git(repo, "diff", "--full-index", base, e["head"])
        assert base and diff, k
        with open(raw, "wb") as f:
            f.write(diff)
        snap = [
            sys.executable,
            os.path.join(SCRIPTS, "co-review-snapshot.py"),
            "--store",
            os.path.join(WORK, "captures"),
            "--exports",
            os.path.join(WORK, "exports"),
        ]
        cap = subprocess.run(
            [*snap, "capture", "--mode", "pr", "--head", e["head"]]
            + ["--raw-diff", raw, "--repo", repo],
            capture_output=True,
            text=True,
            check=True,
        )
        exp = subprocess.run(
            [*snap, "export", "--purpose", "reviewer"]
            + ["--capture", json.loads(cap.stdout)["capture_id"]],
            capture_output=True,
            text=True,
            check=True,
        )
        got = json.loads(exp.stdout)
        e.update(export=got["path"], files=got["files"])
        print(k, "files", got["files"], "omitted", len(got["omitted"]))
    save(os.path.join(WORK, "reviews.json"), revs)


def quota():
    r = subprocess.run(["agy", "usage", "--json"], capture_output=True, text=True)
    groups = json.loads(r.stdout)["command"]["data"]["groups"]
    return {
        b["id"]: [b["remaining_fraction"], b.get("reset_time")]
        for g in groups
        for b in g["buckets"]
        if b["id"].startswith("gemini")
    }


def settled():
    """The quota once three readings in a row agree: a single reading can be
    stale by a run or more."""
    last = []
    for _ in range(40):
        last = [*last[-2:], quota()]
        if len(last) == 3 and last[0] == last[1] == last[2]:
            return last[0]
        time.sleep(4)
    raise SystemExit("the quota reading never settled")


def conversations():
    d = os.path.expanduser("~/.gemini/antigravity-cli/conversations")
    return {n.split(".")[0] for n in os.listdir(d)}


def paths_in(value):
    """Every absolute path in a tool call's parameters."""
    text = json.dumps(value)
    return {p.rstrip("/.") for p in re.findall(r'(?<![\w.])/[^\s"\'`,;:)\\]+', text)}


def run(setting, key):
    access, model, focus = SETTINGS[setting]
    rev = load("reviews.json")[key]
    d = os.path.join(WORK, "runs", f"{key}.{setting}.{int(time.time())}")
    inp, cwd = os.path.join(d, "input"), os.path.join(d, "cwd")
    os.makedirs(inp, mode=0o700)
    os.makedirs(cwd, mode=0o700)
    with open(H + "co-review-input/co-review-input." + rev["run_id"], "rb") as f:
        text = f.read().decode("utf-8", "replace")
    pointer = POINTER[access]
    if access != "diff":
        text = text.replace(CLAUSE, REPO_CLAUSE)
    if focus:
        pointer = pointer.replace(TAIL, FOCUS + TAIL)
    path = os.path.join(inp, "input")
    with open(path, "w") as f:
        f.write(text)
    argv = ["agy", "--sandbox", "--add-dir", inp]
    if access == "repo":
        argv += ["--add-dir", rev["export"]]
    if access == "reader":
        os.makedirs(os.path.join(inp, ".agents"))
        server = dict(
            command=sys.executable,
            args=[os.path.join(HERE, "small_reader.py"), rev["export"], d + "/reads"],
            tools={t: {"eager": True} for t in ("list_files", "read_file")},
        )
        save(
            os.path.join(inp, ".agents/mcp_config.json"),
            dict(mcpServers=dict(snapshot=server)),
        )
        grant = dict(permissions=dict(allow=["mcp(snapshot/*)"]))
        argv += ["--settings", json.dumps(grant)]
    pointer = pointer.replace("<INPUT>", path).replace("<EXPORT>", rev["export"])
    argv += ["-p", pointer, "--model", model, "--output-format", "stream-json"]
    argv += ["--print-timeout", "20m"]

    t0 = time.time()
    with open(d + "/stream", "wb") as out, open(d + "/err", "wb") as err:
        code = subprocess.run(argv, cwd=cwd, env=ENV, stdout=out, stderr=err).returncode
    took = time.time() - t0

    with open(d + "/stream", errors="replace") as f:
        events = [json.loads(x) for x in f if x.startswith("{")]
    row = dict(review=key, setting=setting, exit=code, seconds=round(took, 1))
    row.update(parse(events, inp, rev["export"] if access != "diff" else None))
    row["conversation"] = events[0].get("conversation_id") if events else None
    return row


def append(name, row):
    with open(os.path.join(WORK, name), "a") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps(row), flush=True)


def batch(setting, *keys):
    """`others` counts agy conversations started here meanwhile that are not
    ours: a live review would add its own use to the batch's quota."""
    seen, before = conversations(), settled()
    left = before["gemini-5h"][0]
    if left < FLOOR:
        raise SystemExit(f"only {left:.0%} of the 5-hour quota left; not starting")
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        rows = list(pool.map(lambda k: run(setting, k), keys))
    time.sleep(SETTLE)  # charges can arrive late
    after = settled()
    own = {row.pop("conversation") for row in rows}
    for row in rows:
        append("rows.jsonl", row)
    out = dict(setting=setting, reviews=keys, others=len(conversations() - seen - own))
    for b in before:
        same = before[b][1] == after[b][1]
        out[b] = round(before[b][0] - after[b][0], 7) if same else None
    append("batches.jsonl", out)


def reparse():
    revs = load("reviews.json")
    with open(os.path.join(WORK, "rows.jsonl")) as f:
        rows = [json.loads(x) for x in f]
    for row in rows:
        (d,) = glob.glob(f"{WORK}/runs/{row['review']}.{row['setting']}.*")
        export = revs[row["review"]]["export"]
        with open(d + "/stream", errors="replace") as f:
            events = [json.loads(x) for x in f if x.startswith("{")]
        access = SETTINGS[row["setting"]][0]
        row.pop("response_bytes", None)
        row.update(parse(events, d + "/input", export if access != "diff" else None))
    with open(os.path.join(WORK, "rows.jsonl"), "w") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows)


def lines_read(path, params):
    """Bytes of the lines a read_file call asked for. agy reports only the
    file's size, and shows 800 lines when no end is given."""
    try:
        with open(path, "rb") as f:
            lines = f.readlines()
    except OSError:
        return 0
    first = params.get("StartLine") or 1
    last = params.get("EndLine") or first + 799
    return sum(map(len, lines[first - 1 : last]))


def parse(events, inp, export):
    steps = [e["step_update"] for e in events if e["event"] == "step_update"]
    done = [s for s in steps if s.get("state") == "DONE"]
    result = [e["result"] for e in events if e["event"] == "result"]
    usage = result[-1]["usage"] if result else {}
    said = (result[-1].get("response") or "") if result else ""
    tools, files, outside = collections.Counter(), set(), set()
    reads = repo_bytes = 0
    for s in done:
        if s.get("step_type") != "tool":
            continue
        info = s.get("tool_info") or {}
        name = s.get("tool_name") or info.get("name")
        tools[name] += 1
        params = info.get("parameters") or {}
        for p in paths_in(params):
            if export and (p + "/").startswith(export + "/"):
                files.add(p)
            elif not (p + "/").startswith(inp + "/"):
                outside.add(p)
        path = params.get("Path") or ""
        if name == "mcp_snapshot_read_file" and not info.get("error"):
            files.add(os.path.normpath(os.path.join(export, params.get("path", ""))))
            reads += 1
            repo_bytes += len(str(info.get("output") or "").encode())
        elif name == "read_file" and export and path.startswith(export + "/"):
            reads += 1
            repo_bytes += lines_read(path, params)
    return dict(
        status=result[-1]["status"] if result else None,
        uncached=usage.get("input_tokens"),
        cached=usage.get("cache_read_tokens"),
        output=usage.get("output_tokens"),
        thinking=usage.get("thinking_tokens"),
        model_steps=sum(1 for s in done if s.get("step_type") == "agent_response"),
        tools=dict(tools),
        paths=len(files),
        outside=len(outside),
        repo_reads=reads,
        repo_bytes=repo_bytes,
        verdict=(re.findall(r"REVIEW_COMPLETE:\s*(\w+)", said) or [None])[-1],
    )


if __name__ == "__main__":
    what, rest = sys.argv[1], sys.argv[2:]
    dict(select=select, prepare=prepare, batch=batch, reparse=reparse)[what](*rest)
