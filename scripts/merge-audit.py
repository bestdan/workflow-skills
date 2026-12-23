#!/usr/bin/env python3
"""Audit landed PRs: the co-review gate, the shadow lander's record, and the
agent's real landings.

Three modes, all read-only:

- `review` lists every PR merged since `--since` whose final head carries no
  `co-review` `success` commit status. Each one is named by how it got in,
  from the base branch's ruleset evaluations (`rulesets/rule-suites`, matched
  on the merge commit):
    owner    the owner's login pushed past the rules (the admin bypass)
    bypass   any other actor pushed past the rules; an alarm, since only the
             owner is meant to hold the bypass
    ungated  the rules passed the merge, though its head shows no `co-review`
             success now; usually the check was not yet required
    unknown  no evaluation found; GitHub keeps them for about a month
  Every line names the actor: the rule suite's `actor_name` for a bypass,
  otherwise the PR's `mergedBy`. The owner is `--owner`, by default the
  repo's owner segment. Agents act as a non-admin bot, so `owner` means the
  owner's own credential was used: their browser session or a per-command
  approval. The list should be empty apart from `owner` lines.
  Reading rule suites needs Administration (read) on the repo. A run without
  it, such as one as a Write-role bot, cannot tell a bypass from an ungated
  merge, so every gap reads `unknown`; it still names who merged it.
  `--rule-suites <file>` reads a saved response instead, so an admin fetches
  the suites once and anyone runs the audit:
    gh api 'repos/<o>/<r>/rulesets/rule-suites?time_period=month&per_page=100' \
      --paginate --slurp > suites.json
  Where the admin's token sits behind a per-command approval, they run that
  one fetch themselves; this script never asks for the credential.

- `shadow` reads the `land-pr.sh --dry-run` comment on each PR merged since
  `--since` and reports the would-land count against the 30 graduation needs.
  A PR counts when its comment's holds, read with AGENT_LAND taken as on, are
  empty: the AGENT_LAND hold is dropped, since every shadow comment carries
  it, and each `check X is pending` hold is replaced by that check's state on
  the judged head now, because the dry run usually posts before CI finishes.
  A check the comment did not name (one created after it, or one that was
  green then and has since failed) holds the PR when it is not green now.
  For each would-land PR it lists the commits pushed after the head that
  comment judged, and every fix or revert PR merged within 7 days that says it
  fixes or reverts it. A follow-up is found by its Conventional Commit title
  (`fix:` or `revert:`) and a citation that links it: a closing keyword,
  `revert`, `undo`, `roll back`, `follow-up to` or `regression from` before
  `#N`, or any `#N` in a `revert:` PR. A revert made with GitHub's Revert button needs retitling as
  `revert: ...` to be counted. A fix PR that cites `#N` without such a word
  ("same approach as #N") is listed as a mention and not counted. A
  would-land PR is `clean` when nothing was pushed after the judged head,
  apart from commits a co-review round made to apply its findings (backfill's
  rule), and no follow-up cites it. Otherwise it is `owner-call`, listed with
  each later commit other than co-review fix commits, and each follow-up,
  including when the judged head is not among
  the PR's commits. The report never counts an `owner-call` PR; the owner adds
  any they rule harmless to the tally by hand. A PR whose comments, checks,
  tier or commits cannot be read is `unknown`; one whose comments cannot be
  read is not known to be shadowed, so `unknown` can count PRs that
  `shadowed` does not. Only `clean` PRs reach the
  would-land count, since graduation needs 30 clean would-land PRs.
  With `--policy <file>`, each shadowed PR is re-tiered by merge-tier.py under
  that candidate policy (with AGENT_LAND on) instead of trusting the posted
  verdict. It counts as would-land when the candidate tiers it `auto` and the
  posted comment had no hold besides the tier's.
  In both forms a `PR is a draft` hold does not count against a PR. A PR is
  often still a draft when co-review shadows it, and that says where the PR is
  in its life, not whether the lander judged it well. Without `--policy`, a
  `no` whose only hold is the draft counts as would-land.
  Every shadowed PR that would not land is held, and a `HOLDS:` line before
  the summary tallies why: `held=H` and, per category, `<category>=N/K`, where
  N PRs have at least one hold of that category and K have it as their only
  category. A PR counts once per category however many of its holds fall in
  it, so the Ns can add up to more than H. A PR counted `unknown` is not in
  `held`. The categories are `tier-size`,
  `tier-always-human`, `tier-no-auto-glob` and `tier-other` (the tier holds,
  from the comment or the `--policy` re-tier), `evidence-findings`,
  `evidence-verification`, `evidence-preference`, `evidence-stack`,
  `evidence-consult` and `evidence-round` (co-review's evidence record),
  `no-evidence`, `co-review-status`, `checks`, `other` (a hold no category
  matches) and `unparsed` (a `no` with no hold this script can read). With
  `--holds`, each held PR is also listed with its categories and holds.

- `backfill` judges every PR merged since `--since` after the fact, shadowed or
  not, for the graduation count. A PR is eligible when `--policy` (required)
  tiers it `auto` with AGENT_LAND on, its merged head carries `co-review`
  `success`, and every check on that head is green. An eligible PR is `clean`
  when nothing was pushed after the first head that carried `co-review`
  success, apart from commits a co-review round made to apply its findings,
  and no fix or revert PR cites it within 7 days. Otherwise it is
  `owner-call`, listed with each later commit other than co-review fix
  commits, and each follow-up; the report never
  counts it, and the owner adds any they rule harmless by hand. Only `clean` PRs reach the would-land
  count. Ineligible PRs are counted by reason, not listed.

- `landed` lists every PR merged since `--since` whose merge commit carries
  the `Landed-by: land-pr.sh` trailer, with each follow-up fix or revert found
  by the same rule as `shadow`'s. `/revert-landing` titles its revert so that
  rule finds it. It also names any such merge that lacks the `landed-by-agent`
  label. Whether a follow-up's defect was one a gate could have caught, and so
  shrinks the auto slice, is the owner's call. A landing less than 7 days old
  can still collect a follow-up; set `--since` 14 days back to audit a full
  window each week.

Usage:
  python3 scripts/merge-audit.py --repo <owner/name> --since YYYY-MM-DD \
    --mode review|shadow|landed|backfill [--policy <file>] [--holds] \
    [--owner <login>] [--rule-suites <file>]

Ends with one summary line: `AUDIT: review merged=N lacking=M owner=O
bypass=B ungated=U unknown=K`, `AUDIT: shadow shadowed=S clean=C
owner-call=O unknown=K would-land=C/30` (after the `HOLDS:` line),
`AUDIT: landed landed=L followed-up=F unlabeled=U unknown=K`, or
`AUDIT: backfill clean=C owner-call=O unknown=K would-land=C/30`.
Exit 0 for any finding, 1 when the merged-PR list cannot be read, 2 for a
usage error. A read error on one PR is reported against that PR, never a crash.

Run it weekly; this repo adds no scheduler of its own. From a session with
`gh` auth, for example:
  /loop 7d python3 scripts/merge-audit.py --repo bestdan/workflow-skills \
    --mode review \
    --since "$(python3 -c 'import datetime as d; print(d.date.today() - d.timedelta(7))')"
The `--since` is computed on each run, so every week audits the latest 7 days.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import re
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    assert spec is not None and spec.loader is not None, f"cannot load {filename}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The lander owns the gh seam, the reads, and the comment format; reuse them so
# a test that replaces land.run_gh reaches every call made here.
land = _load("land_pr", "land-pr.py")
ReadError = land.ReadError

GRADUATION = 30
PR_LIMIT = 1000
RULE_SUITE_DAYS = 30
FOLLOW_UP_DAYS = 7
FOLLOW_UP_TYPES = ("fix", "revert")
# Words that, right before `#N`, say a PR fixes or reverts N rather than only
# mentioning it.
FOLLOW_UP_LINK = (
    r"\b(?:close[sd]?|fix(?:e[sd]|ing|\s+for)?|resolve[sd]?|revert(?:s|ed|ing)?"
    r"|und(?:o(?:es|ing)?|id)|roll(?:s|ed|ing)?\s+back"
    r"|follow[- ]?ups?\s+(?:to|for|on|of)"
    r"|regression\s+(?:from|in|introduced\s+(?:by|in)))"
)
LANDED_TRAILER = "Landed-by: land-pr.sh"
# Posted hold reasons that come from the tier, which --policy recomputes.
TIER_HOLDS = (
    "tier human: ",
    "tier not computed: ",
    "cannot read AGENT_LAND",
    "AGENT_LAND is ",
)
# Holds that say where a PR is in its lifecycle, not whether the lander judged
# it well. PRs often stay drafts until hand-off, so many shadow runs see one,
# and counting that hold would keep graduation at zero for no reason.
LIFECYCLE_HOLDS = ("PR is a draft",)
# Hold categories for shadow's tally, in print order, each with the prefixes of
# the land-pr.py hold lines it covers. A hold matching none is `other`; a `no`
# comment with no hold this script can read is `unparsed`.
HOLD_CATEGORIES = (
    ("tier-size", ("tier human: ",), ("over size_cap",)),
    (
        "tier-always-human",
        ("tier human: ",),
        ("matches always_human", "part of the landing gate"),
    ),
    ("tier-no-auto-glob", ("tier human: ",), ("matches no auto glob",)),
    ("tier-other", TIER_HOLDS),
    (
        "evidence-findings",
        ("evidence: ",),
        # Comments posted before v2.325.0 say "unresolved finding(s)".
        ("unresolved blocking finding", "unresolved finding"),
    ),
    ("evidence-verification", ("evidence: ",), ("verification item",)),
    ("evidence-preference", ("evidence: a preference call",)),
    ("evidence-stack", ("evidence: a stack-reaching call",)),
    ("evidence-consult", ("evidence: a consult call",)),
    ("evidence-round", ("evidence: co-review recommends another round",)),
    ("no-evidence", ("no co-review evidence", "evidence unreadable")),
    ("co-review-status", ("`co-review` status",)),
    (
        "checks",
        (
            "check `",
            "required check `",
            "no checks have reported",
            "cannot read checks",
            "cannot read commit statuses",
        ),
    ),
)
HOLD_NAMES = [c[0] for c in HOLD_CATEGORIES] + ["other", "unparsed"]
VERDICT_RE = re.compile(r"would land: \*\*(yes|no)\*\*")
HEAD_RE = re.compile(r"dry run on `([0-9a-f]{7,40})`")
SWITCH_OFF_HOLD = "tier human: AGENT_LAND=off: agent landing is switched off"
# A commit from a co-review round applying its findings says so ("Apply
# co-review fixes", "Co-review round 1", or a body line opening "Co-review:").
# Such a commit is the review loop at work, not a change made after review. A
# bare mention, such as a `fix(co-review):` scope, is not.
CO_REVIEW_FIX_RE = re.compile(
    r"\bco-review (?:fix(?:es)?|round)\b|^co-review:", re.IGNORECASE | re.MULTILINE
)
PENDING_RE = re.compile(r"check `([^`]+)` is pending")
CHECK_RE = re.compile(r"check `([^`]+)` is .+")
TYPE_RE = re.compile(r"^([a-z]+)(?:\([^)]*\))?!?: ")


def _when(stamp):
    return dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))


# --- reads ------------------------------------------------------------------


def read_merged(repo, since):
    prs = land.gh_json(
        [
            "pr",
            "list",
            "-R",
            repo,
            "--state",
            "merged",
            "--search",
            f"merged:>={since}",
            "--limit",
            str(PR_LIMIT),
            "--json",
            "number,title,body,url,mergedAt,headRefOid,baseRefName,mergeCommit,labels,mergedBy",
        ]
    )
    if not isinstance(prs, list):
        raise ReadError("pr list: expected a list")
    if len(prs) >= PR_LIMIT:
        # GitHub search stops at 1000 results, so paging cannot get past it.
        raise ReadError(f"pr list: hit the {PR_LIMIT}-PR search limit; narrow --since")
    return sorted(
        (p for p in prs if isinstance(p, dict) and p.get("mergedAt")),
        key=lambda p: p["mergedAt"],
    )


def read_rule_results(repo, base):
    """{merge sha: (result, actor)} from the base branch's rule evaluations.

    `result` is 'pass', 'bypass' and so on; `actor` is the suite's
    `actor_name`, or None.
    """
    ref = urllib.parse.quote(f"refs/heads/{base}", safe="")
    return index_rule_suites(
        land._pages(
            [
                f"repos/{repo}/rulesets/rule-suites?ref={ref}&time_period=month&per_page=100"
            ]
        )
    )


def index_rule_suites(pages, repo=None, ref=None):
    """{after_sha: (result, actor_name)} from pages of rule suites.

    With `repo`, a suite whose `repository_name` differs is an error. Only the
    name is compared, not the owner, so this catches a file saved from another
    of the owner's repos. With `ref`, suites for other refs are skipped, so a
    `pass` on another branch cannot hide a `bypass` on this one.
    """
    results: dict = {}
    for page in pages:
        if not isinstance(page, list):
            raise ReadError("rule suites: a page is not a list")
        for suite in page:
            if not (isinstance(suite, dict) and suite.get("after_sha")):
                continue
            name = suite.get("repository_name")
            if repo and name and name.lower() != repo.split("/")[1].lower():
                raise ReadError(f"rule suites: a suite is for {name}, not {repo}")
            if ref and suite.get("ref") and suite["ref"] != ref:
                continue
            results.setdefault(
                suite["after_sha"], (suite.get("result"), suite.get("actor_name"))
            )
    return results


def load_rule_suites(path, repo):
    """Pages of a saved `gh api …/rule-suites` response: one page, or a
    `--paginate --slurp` list of pages. Checked here, indexed per base later."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        raise ReadError(f"cannot read --rule-suites {path}: {exc}") from exc
    if not isinstance(data, list):
        raise ReadError(f"--rule-suites {path}: expected a JSON list")
    pages = data if data and all(isinstance(x, list) for x in data) else [data]
    index_rule_suites(pages, repo)
    return pages


def read_lander_comment(repo, pr):
    """The oldest land-pr comment on the PR, or None."""
    found = []
    for page in land._pages([f"repos/{repo}/issues/{pr}/comments"]):
        if not isinstance(page, list):
            raise ReadError("issue comments: a page is not a list")
        for c in page:
            body = (c.get("body") or "") if isinstance(c, dict) else ""
            if body.lstrip().startswith(land.MARKER):
                found.append(c)
    return min(found, key=lambda c: c.get("id", 0)) if found else None


def read_commits(repo, pr):
    commits: list = []
    for page in land._pages([f"repos/{repo}/pulls/{pr}/commits"]):
        if not isinstance(page, list):
            raise ReadError("pull commits: a page is not a list")
        commits.extend(c for c in page if isinstance(c, dict) and c.get("sha"))
    return commits


# --- review -----------------------------------------------------------------


def review(repo, prs, since, owner, suites=None):
    if dt.date.today() - dt.date.fromisoformat(since) > dt.timedelta(
        days=RULE_SUITE_DAYS
    ):
        print(
            f"note: rule suites cover about the last {RULE_SUITE_DAYS} days; "
            "an older PR lacking co-review reads as unknown"
        )
    lacking, rule_cache, unreadable = [], {}, set()
    for p in prs:
        head = p.get("headRefOid") or ""
        merged_by = (p.get("mergedBy") or {}).get("login") or "unknown"
        try:
            state = land.read_statuses(repo, head).get(land.CO_REVIEW)
        except ReadError as exc:
            lacking.append(
                (p, "unknown", f"cannot read statuses: {exc}; merged by {merged_by}")
            )
            continue
        if state == "success":
            continue
        base = p.get("baseRefName") or ""
        if suites is not None:
            # A saved file holds every ref; keep only this base's suites.
            if base not in rule_cache:
                rule_cache[base] = index_rule_suites(suites, ref=f"refs/heads/{base}")
        elif base not in rule_cache:
            try:
                rule_cache[base] = read_rule_results(repo, base)
            except ReadError as exc:
                rule_cache[base] = exc
        rules = rule_cache[base]
        merge_sha = (p.get("mergeCommit") or {}).get("oid") or ""
        status_note = f"`co-review` {state or 'missing'} on {head[:7]}"
        if isinstance(rules, ReadError):
            if base not in unreadable:
                unreadable.add(base)
                hint = (
                    " (needs Administration read)"
                    if getattr(rules, "not_found", False)
                    else ""
                )
                print(
                    f"note: cannot read rule suites for {base or '?'}{hint}, "
                    f"so its gaps read unknown: {rules}"
                )
            lacking.append(
                (
                    p,
                    "unknown",
                    f"{status_note}; merged by {merged_by}; rule suites unreadable",
                )
            )
            continue
        result, actor = rules.get(merge_sha, (None, None))
        if result == "bypass":
            # No actor on the suite: name mergedBy, and say it was inferred.
            # With neither, say so rather than credit an absent source.
            has_merged_by = bool((p.get("mergedBy") or {}).get("login"))
            who = actor or (
                f"{merged_by} (from mergedBy)" if has_merged_by else "an unknown actor"
            )
            actor = actor or (merged_by if has_merged_by else None)
            kind = "owner" if actor and actor.lower() == owner.lower() else "bypass"
            lacking.append((p, kind, f"{status_note}; bypassed by {who}"))
            continue
        kind = "ungated" if result == "pass" else "unknown"
        lacking.append((p, kind, f"{status_note}; merged by {merged_by}"))
    for p, kind, note in lacking:
        print(f"#{p['number']} {kind:8} {note} — {p.get('title', '')}")
    counts = {
        k: sum(1 for _, kind, _ in lacking if kind == k)
        for k in ("owner", "bypass", "ungated", "unknown")
    }
    print(
        f"AUDIT: review merged={len(prs)} lacking={len(lacking)} "
        f"owner={counts['owner']} bypass={counts['bypass']} "
        f"ungated={counts['ungated']} unknown={counts['unknown']}"
    )


# --- shadow -----------------------------------------------------------------


def parse_comment(body):
    """(verdict 'yes'|'no'|None, judged head prefix or None, reason lines)."""
    verdict = VERDICT_RE.search(body)
    head = HEAD_RE.search(body)
    reasons = [line[2:] for line in body.splitlines() if line.startswith("- ")]
    return (
        (verdict.group(1) if verdict else None),
        (head.group(1) if head else None),
        reasons,
    )


def retier(repo, p, policy_text):
    """merge-tier.py's verdict for the merged PR under a candidate policy."""
    facts = {"title": p.get("title"), "body": p.get("body"), "labels": p.get("labels")}
    files = land.read_files(repo, p["number"])
    land.add_registry_texts(
        repo, p.get("baseRefName") or "", p["headRefOid"], files, policy_text
    )
    verdict, reasons, _, _ = land.tier(facts, files, policy_text, "on")
    return verdict, reasons


def _is_switch(reason):
    """A hold that exists only because AGENT_LAND is off, which shadow assumes on.

    Matched exactly, not by substring: a check or path named for AGENT_LAND
    lands in a hold too, and dropping that one would count a real hold away.
    """
    return reason == SWITCH_OFF_HOLD or reason.startswith(
        ("cannot read AGENT_LAND", "AGENT_LAND is ")
    )


def hold_category(reason):
    for name, prefixes, *needles in HOLD_CATEGORIES:
        if reason.startswith(prefixes) and (
            not needles or any(n in reason for n in needles[0])
        ):
            return name
    return "other"


def print_hold_tally(held, listing):
    """Print each held PR's holds when listing, then the HOLDS tally line."""
    with_hold = dict.fromkeys(HOLD_NAMES, 0)
    only = dict.fromkeys(HOLD_NAMES, 0)
    for p, holds in held:
        kinds = sorted(
            {hold_category(r) for r in holds} or {"unparsed"}, key=HOLD_NAMES.index
        )
        for kind in kinds:
            with_hold[kind] += 1
        if len(kinds) == 1:
            only[kinds[0]] += 1
        if listing:
            print(f"#{p['number']} held: {', '.join(kinds)} — {p.get('title', '')}")
            for reason in holds:
                print(f"    {reason}")
    tally = " ".join(f"{k}={with_hold[k]}/{only[k]}" for k in HOLD_NAMES)
    print(f"HOLDS: held={len(held)} {tally}")


def settle_checks(repo, p, judged, holds):
    """Settle the comment's check holds against the judged head's checks now.

    The dry run posts at hand-off, usually before CI finishes, so the checks a
    comment names say when it was written, not whether the head was green. A
    pending check that has since passed drops out; one that failed, or no
    longer reports at all, stays a hold. A check the comment did not name is
    read too, whether it was created after the comment or was green then and
    has since failed: if it is not green now it becomes a hold, so a late
    failure cannot count a PR as would-land.
    """
    if not judged:
        return holds
    head = p["headRefOid"] if p["headRefOid"].startswith(judged) else judged
    statuses = land.read_statuses(repo, head)
    runs = land.read_check_runs(repo, head)
    seen = set(statuses) | {r.get("name") or "?" for r in runs}
    now = {
        m.group(1): r
        for r in land.check_holds(statuses, runs, set())
        if (m := CHECK_RE.fullmatch(r))
    }
    pending = {m.group(1) for r in holds if (m := PENDING_RE.fullmatch(r))}
    out = [r for r in holds if not PENDING_RE.fullmatch(r)]
    named = {m.group(1) for r in holds if (m := CHECK_RE.fullmatch(r))}
    for name in sorted(pending):
        if name not in seen:
            out.append(f"check `{name}` is pending")
        elif name in now:
            out.append(now[name])
    out.extend(r for name, r in sorted(now.items()) if name not in named)
    return out


def later_commits(commits, judged):
    if not judged:
        return None
    for i, c in enumerate(commits):
        if c["sha"].startswith(judged):
            return commits[i + 1 :]
    return None


def follow_ups(p, prs, repo):
    """(follow-ups, mentions): fix or revert PRs merged within the window that cite P.

    A follow-up says it fixes or reverts P: a closing keyword, `revert`,
    `undo`, `roll back`, `follow-up to` or `regression from` right before
    `#P`, or any `#P` in a `revert:` PR. A bare `#P` ("same approach as #P") is only a mention. It is
    listed so a loosely worded fix still reaches the owner, but it does not
    make P an owner call. `#P` may be written `<repo>#P` for this repo only,
    as GitHub's Revert button writes it; another repo's `#P` is not P.
    """
    merged = _when(p["mergedAt"])
    n = p["number"]
    ref = rf"(?<![\w/.-])(?:{re.escape(repo)})?#{n}\b"
    cite = re.compile(ref, re.IGNORECASE)
    link = re.compile(rf"{FOLLOW_UP_LINK}\s*:?\s+{ref}", re.IGNORECASE)
    fixes, mentions = [], []
    for q in prs:
        if q is p:
            continue
        gap = _when(q["mergedAt"]) - merged
        kind = TYPE_RE.match(q.get("title") or "")
        if not (
            dt.timedelta(0) < gap <= dt.timedelta(days=FOLLOW_UP_DAYS)
            and kind
            and kind.group(1) in FOLLOW_UP_TYPES
        ):
            continue
        text = f"{q.get('title') or ''}\n{q.get('body') or ''}"
        if link.search(text) or (kind.group(1) == "revert" and cite.search(text)):
            fixes.append(q)
        elif cite.search(text):
            mentions.append(q)
    return fixes, mentions


def mention_line(q):
    return (
        f"mention #{q['number']} merged {q['mergedAt'][:10]}: {q.get('title', '')}"
        " (cites it without saying it fixes or reverts it; not counted)"
    )


def shadow(repo, prs, policy_text, listing=False):
    shadowed, landing, held = 0, [], []
    counts = {"clean": 0, "owner-call": 0, "unknown": 0}
    for p in prs:
        try:
            comment = read_lander_comment(repo, p["number"])
        except ReadError as exc:
            print(f"#{p['number']} unknown  cannot read comments: {exc}")
            counts["unknown"] += 1
            continue
        if comment is None:
            continue
        shadowed += 1
        verdict, judged, reasons = parse_comment(comment.get("body") or "")
        holds = (
            []
            if verdict == "yes"
            else [r for r in reasons if not _is_switch(r) and r not in LIFECYCLE_HOLDS]
        )
        try:
            holds = settle_checks(repo, p, judged, holds)
        except ReadError as exc:
            print(f"#{p['number']} unknown  cannot re-read checks: {exc}")
            counts["unknown"] += 1
            continue
        if policy_text is None:
            # A `no` with no parsed reasons is a comment this script could not
            # read, not one with nothing holding it.
            would = (verdict == "yes" or (verdict == "no" and bool(reasons))) and (
                not holds
            )
            remaining = holds
            if verdict == "yes":
                why = "posted verdict yes"
            elif reasons and all(r in LIFECYCLE_HOLDS for r in reasons):
                why = "held only as a draft"
            else:
                why = "no hold besides AGENT_LAND, a draft and settled checks"
        else:
            other_holds = [r for r in holds if not r.startswith(TIER_HOLDS)]
            try:
                tier, tier_reasons = retier(repo, p, policy_text)
            except ReadError as exc:
                print(f"#{p['number']} unknown  cannot re-tier: {exc}")
                counts["unknown"] += 1
                continue
            would = tier == "auto" and not other_holds and verdict is not None
            why = f"candidate policy: {tier_reasons[0]}"
            remaining = other_holds + (
                [] if tier == "auto" else [f"tier human: {r}" for r in tier_reasons]
            )
        if would:
            landing.append((p, judged, why))
        else:
            held.append((p, remaining))

    for p, judged, why in landing:
        notes, unknown = [], False
        try:
            later = later_commits(read_commits(repo, p["number"]), judged)
        except ReadError as exc:
            notes.append(f"commits: unknown ({exc})")
            unknown = True
        else:
            if later is None:
                notes.append(
                    f"commits: the judged head {judged or '(none)'} is not among the PR's commits"
                )
            for c in later or []:
                message = (c.get("commit") or {}).get("message") or ""
                if CO_REVIEW_FIX_RE.search(message):
                    continue
                who = (c.get("author") or {}).get("login") or (
                    c.get("commit") or {}
                ).get("author", {}).get("name", "?")
                headline = message.splitlines()[:1]
                notes.append(
                    f"later commit {c['sha'][:7]} by {who}: {headline[0] if headline else ''}"
                )
        fixes, mentions = follow_ups(p, prs, repo)
        notes += [
            f"follow-up #{q['number']} merged {q['mergedAt'][:10]}: {q.get('title', '')}"
            for q in fixes
        ]
        kind = "unknown" if unknown else "owner-call" if notes else "clean"
        counts[kind] += 1
        print(f"#{p['number']} would-land, {kind} ({why}) — {p.get('title', '')}")
        for note in notes + [mention_line(q) for q in mentions]:
            print(f"    {note}")
    print_hold_tally(held, listing)
    print(
        f"AUDIT: shadow shadowed={shadowed} clean={counts['clean']} "
        f"owner-call={counts['owner-call']} unknown={counts['unknown']} "
        f"would-land={counts['clean']}/{GRADUATION}"
    )


# --- landed -----------------------------------------------------------------


def read_message(repo, sha):
    return land.gh(["api", f"repos/{repo}/commits/{sha}", "--jq", ".commit.message"])


def landed(repo, prs):
    count, followed, unlabeled, unknown = 0, 0, 0, 0
    for p in prs:
        sha = (p.get("mergeCommit") or {}).get("oid") or ""
        if not sha:
            continue
        try:
            message = read_message(repo, sha)
        except ReadError as exc:
            unknown += 1
            print(f"#{p['number']} unknown  cannot read {sha[:7]}: {exc}")
            continue
        if LANDED_TRAILER not in [line.strip() for line in message.splitlines()]:
            continue
        count += 1
        print(f"#{p['number']} landed {p['mergedAt'][:10]} — {p.get('title', '')}")
        labels = {(lb or {}).get("name") for lb in p.get("labels") or []}
        if land.LANDED_LABEL not in labels:
            unlabeled += 1
            print(f"    lacks the `{land.LANDED_LABEL}` label")
        fixes, mentions = follow_ups(p, prs, repo)
        followed += bool(fixes)
        for q in fixes:
            print(
                f"    follow-up #{q['number']} merged {q['mergedAt'][:10]}: {q.get('title', '')}"
            )
        for q in mentions:
            print(f"    {mention_line(q)}")
    print(
        f"AUDIT: landed landed={count} followed-up={followed} "
        f"unlabeled={unlabeled} unknown={unknown}"
    )


def backfill_verdict(repo, p, prs, policy_text):
    """(kind, notes) for one merged PR judged after the fact.

    kind is `clean`, `owner-call` (not counted; the owner adds it by hand
    after ruling the notes harmless), or `ineligible: <why>`.
    """
    tier, _ = retier(repo, p, policy_text)
    if tier != "auto":
        return "ineligible: not auto", []
    head = p["headRefOid"]
    statuses = land.read_statuses(repo, head)
    if statuses.get(land.CO_REVIEW) != "success":
        return "ineligible: no co-review success on the merged head", []
    if land.check_holds(statuses, land.read_check_runs(repo, head), set()):
        return "ineligible: checks on the merged head not green", []
    commits = read_commits(repo, p["number"])
    first_green = next(
        (
            i
            for i, c in enumerate(commits)
            if c["sha"] == head
            or land.read_statuses(repo, c["sha"]).get(land.CO_REVIEW) == "success"
        ),
        len(commits) - 1,
    )
    notes = []
    for c in commits[first_green + 1 :]:
        message = (c.get("commit") or {}).get("message") or ""
        if not CO_REVIEW_FIX_RE.search(message):
            headline = message.splitlines()[:1]
            text = headline[0] if headline else ""
            notes.append(f"after review passed: {c['sha'][:7]} {text}")
    fixes, mentions = follow_ups(p, prs, repo)
    notes += [f"follow-up #{q['number']}: {q.get('title', '')}" for q in fixes]
    kind = "owner-call" if notes else "clean"
    return kind, notes + [mention_line(q) for q in mentions]


def backfill(repo, prs, policy_text):
    counts = {"clean": 0, "owner-call": 0, "unknown": 0}
    ineligible: dict = {}
    for p in prs:
        try:
            kind, notes = backfill_verdict(repo, p, prs, policy_text)
        except ReadError as exc:
            print(f"#{p['number']} unknown  {exc}")
            counts["unknown"] += 1
            continue
        if kind.startswith("ineligible"):
            ineligible[kind] = ineligible.get(kind, 0) + 1
            continue
        counts[kind] += 1
        print(f"#{p['number']} {kind} — {p.get('title', '')}")
        for note in notes:
            print(f"    {note}")
    for why, n in sorted(ineligible.items()):
        print(f"{n} {why}")
    print(
        f"AUDIT: backfill clean={counts['clean']} owner-call={counts['owner-call']} "
        f"unknown={counts['unknown']} "
        f"would-land={counts['clean']}/{GRADUATION}"
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--repo", required=True, help="owner/name")
    p.add_argument("--since", required=True, help="YYYY-MM-DD, merged on or after")
    p.add_argument(
        "--mode", required=True, choices=("review", "shadow", "landed", "backfill")
    )
    p.add_argument(
        "--policy",
        help="shadow and backfill: a candidate merge-policy.yml (backfill requires it)",
    )
    p.add_argument(
        "--holds",
        action="store_true",
        help="shadow only: list each held PR with its holds",
    )
    p.add_argument(
        "--owner",
        help="review only: the login whose bypass is expected (default: the repo owner)",
    )
    p.add_argument(
        "--rule-suites",
        help="review only: a saved rule-suites response to read instead of the API",
    )
    args = p.parse_args(argv)
    if "/" not in args.repo:
        p.error("--repo must be owner/name")
    try:
        dt.date.fromisoformat(args.since)
    except ValueError:
        p.error("--since must be YYYY-MM-DD")
    if args.policy and args.mode not in ("shadow", "backfill"):
        p.error("--policy applies to --mode shadow and backfill only")
    if args.mode == "backfill" and not args.policy:
        p.error("--mode backfill needs --policy")
    if args.holds and args.mode != "shadow":
        p.error("--holds applies to --mode shadow only")
    if args.owner and args.mode != "review":
        p.error("--owner applies to --mode review only")
    if args.rule_suites and args.mode != "review":
        p.error("--rule-suites applies to --mode review only")
    suites = None
    if args.rule_suites:
        try:
            suites = load_rule_suites(args.rule_suites, args.repo)
        except ReadError as exc:
            p.error(str(exc))
    policy_text = None
    if args.policy:
        try:
            policy_text = Path(args.policy).read_text()
        except OSError as exc:
            p.error(f"cannot read --policy: {exc}")

    try:
        prs = read_merged(args.repo, args.since)
    except ReadError as exc:
        print(f"AUDIT: error reason={exc}")
        return 1
    if args.mode == "review":
        review(
            args.repo, prs, args.since, args.owner or args.repo.split("/")[0], suites
        )
    elif args.mode == "landed":
        landed(args.repo, prs)
    elif args.mode == "backfill":
        backfill(args.repo, prs, policy_text)
    else:
        shadow(args.repo, prs, policy_text, args.holds)
    return 0


if __name__ == "__main__":
    sys.exit(main())
