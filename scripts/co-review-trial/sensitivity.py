"""Repo-access trial: the secondary outcomes and robustness checks, as pure
functions over the loaded pairs.

scripts/co-review-stats.py loads this file by path (its directory has a
hyphen) as `trial_sensitivity`, for its owner-run `--trial repo-access`
report. Nothing inside a co-review run imports it, and nothing here reads a
file, the network or the clock: the caller passes in whatever was read, and
the standard library plus co-review-trial/analysis.py are its only
dependencies. The design is dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md,
"Outcomes" (other secondary outcomes) and "Analysis and safety look"; the
issue is #1853.

Pairs are analysis.py's `Pair`, one reviewer's analysed pairs in enrollment
order. The facts a `Pair` does not carry travel beside it, keyed by
`pair_id`: records.py's `unique_high` and `pair_runs`, and the repo and PR
read from the ledger's run rows. Every ratio is a `fractions.Fraction` and
every contrast is repo minus diff.

## Secondary outcomes

Per arm, over the pairs given:

  assignments       pairs (each pair assigns each arm once).
  grades            total grades over the arm's children: its findings.
  not-applicable    grades labelled `not-applicable`; the share is that
                    count over grades, None when grades is 0.
  out-of-scope      the same for `out-of-scope`.
  findings          grades per assignment: grades / assignments.
  unique-high       findings with verdict `high` whose `sources` is exactly
                    the arm's reviewer alone: the rule of co-review-stats.py's
                    ledger table. The trial ledger has no `human_corroborated`
                    field, so unlike that table this does not test it. The
                    count per child comes from records.py; per assignment it
                    is the count / assignments.

repo − diff is given for the two shares, findings per assignment and
unique-high per assignment, each with a percentile 95% interval from the
pair-bootstrap draws the caller passes in (analysis.py's `bootstrap_indices`,
the draws yield and failure use, not the stratified primary's), resampling
pairs with both children whole. A draw where a share's denominator is 0 is
undefined, which makes that interval undefined, as `percentile_interval`
treats it.

Findings on generated paths stubbed in the reviewer diff are not computable:
the synced grade rows carry no file, and `omitted_path` flags the exposure
policy rather than stubbed generated files, so it is not a proxy. Nothing
here reports them.

## Repo-specific counts

Each pair's repo is its ledger run row's `repo`, found by the pair's
(host, run_id). A pair with no run row, or a row with no repo, is in the
`unknown` bucket. Per repo and arm: pairs, grades, wrong, high and failures
(children whose outcome is not "ok"). Repos sort by name, `unknown` last.

## Standardized primary

The primary is the wrong share, wrong / grades, repo minus diff, stratified by
reviewer model and effort (analysis.py, "The stratified primary"). This check
stratifies by repo instead, and not by model or effort: each arm's share is
taken within a repo and the repos are averaged with the weights `w_r`, the
overall enrolled repo mix: the number of enrolled pairs in repo r over every
enrolled pair of the reviewer, missing-data pairs included (the caller passes the counts; only the ratio between them matters). A repo is
eligible when it has a weight and both arms have grades > 0 in it, over the
pairs given. For each arm:

  standardized wrong share = sum over eligible r of w_r * (wrong_r / grades_r)
                             / sum over eligible r of w_r

and the contrast is repo − diff of those. Reported with it: the eligible and
the excluded repos (a known repo with a weight that is not eligible), the
share of the mix covered (the eligible weight over the whole known-repo
weight), and the count of pairs with an unknown repo, which are left out. The
interval resamples pairs on the secondary outcomes' draws, re-evaluating
eligibility in each with the weights held fixed; a draw with no eligible repo
is undefined, which makes the interval undefined.

## First review per PR

A pair is PR-identifiable when its run row gives both a repo and an integer
`pr`. A host's own ledger has the `pr`; the synced copy drops it, so another
host's runs may be unidentifiable. "First" is in enrollment order over every
enrolled pair, missing-data pairs included, as the design says ("the first
enrolled review of each identifiable PR"): an analysed pair is kept only when
it is its PR's first enrolled review, so when that review is missing data the
PR's later reviews are dropped too, never promoted into its place.
Unidentifiable pairs are all kept. The caller re-runs the stratified primary
on the analysed pairs kept, with the strata formed again from those pairs.
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import (
    Any,
    Dict,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
)

ARMS = ("diff", "repo")
NOT_APPLICABLE = "not-applicable"
OUT_OF_SCOPE = "out-of-scope"
UNKNOWN = "unknown"
# The four secondary contrasts, in the order a report lists them.
METRICS = ("not_applicable_share", "out_of_scope_share", "findings", "unique_high")

Pair = Any  # co-review-trial/analysis.py's Pair
Draws = Sequence[Tuple[int, ...]]
Identity = Optional[Tuple[str, int]]  # (repo, pr)


def _analysis() -> Any:
    mod = sys.modules.get("co_review_trial_analysis")
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            "co_review_trial_analysis", Path(__file__).resolve().parent / "analysis.py"
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
    return mod


def draw_indices(n_pairs: int, draws: int, seed: int) -> Draws:
    """analysis.py's `bootstrap_indices`, or no draws for no pairs (which it
    refuses), so every interval below is undefined for an empty set."""
    return _analysis().bootstrap_indices(n_pairs, draws, seed) if n_pairs else []


def _ratio(num: int, den: int) -> Optional[Fraction]:
    return Fraction(num, den) if den else None


def _diff(repo: Optional[Fraction], diff: Optional[Fraction]) -> Optional[Fraction]:
    return None if repo is None or diff is None else repo - diff


# --- identity from the ledger's run rows ---------------------------------------


def run_identity(
    row: Optional[Mapping[str, Any]],
) -> Tuple[Optional[str], Optional[int]]:
    """(repo, pr) of one ledger run row: the repo when it is a non-empty
    string, the PR when it is an integer (a bool is not one); None for each
    that is absent."""
    if not isinstance(row, Mapping):
        return None, None
    repo, pr = row.get("repo"), row.get("pr")
    return (
        repo if isinstance(repo, str) and repo else None,
        pr if type(pr) is int else None,
    )


def identities(
    pair_runs: Mapping[str, Tuple[str, str]],
    run_rows: Mapping[Tuple[str, str], Mapping[str, Any]],
) -> Tuple[Dict[str, Optional[str]], Dict[str, Identity]]:
    """({pair_id: repo or None}, {pair_id: (repo, pr) or None}) from records.py's
    `pair_runs` and the ledger's run rows by (host, run_id). A pair is
    PR-identifiable only with both a repo and a PR."""
    repo_of: Dict[str, Optional[str]] = {}
    pr_of: Dict[str, Identity] = {}
    for pair_id, key in pair_runs.items():
        repo, pr = run_identity(run_rows.get(key))
        repo_of[pair_id] = repo
        pr_of[pair_id] = (repo, pr) if repo is not None and pr is not None else None
    return repo_of, pr_of


def repo_mix(
    pair_ids: Iterable[str], repo_of: Mapping[str, Optional[str]]
) -> Dict[str, int]:
    """Enrolled pairs per known repo: the standardization's weights."""
    mix: Dict[str, int] = {}
    for pair_id in pair_ids:
        repo = repo_of.get(pair_id)
        if repo is not None:
            mix[repo] = mix.get(repo, 0) + 1
    return mix


# --- secondary outcomes -----------------------------------------------------------


@dataclass(frozen=True)
class ArmSecondary:
    """One arm's secondary counts over the pairs given (module docstring,
    "Secondary outcomes")."""

    arm: str
    assignments: int
    grades: int
    not_applicable: int
    out_of_scope: int
    unique_high: int

    @property
    def not_applicable_share(self) -> Optional[Fraction]:
        return _ratio(self.not_applicable, self.grades)

    @property
    def out_of_scope_share(self) -> Optional[Fraction]:
        return _ratio(self.out_of_scope, self.grades)

    @property
    def findings(self) -> Optional[Fraction]:
        return _ratio(self.grades, self.assignments)

    @property
    def unique_high_per_assignment(self) -> Optional[Fraction]:
        return _ratio(self.unique_high, self.assignments)


@dataclass(frozen=True)
class SecondaryContrast:
    """repo − diff of one secondary metric and its pair-bootstrap interval."""

    point: Optional[Fraction]
    interval: Any  # analysis.Interval


@dataclass(frozen=True)
class SecondarySummary:
    pairs: int
    arms: Dict[str, ArmSecondary]
    contrasts: Dict[str, SecondaryContrast]  # keyed by METRICS
    draws: int


def _unique(
    unique_high: Mapping[str, Mapping[str, int]], pair_id: str, arm: str
) -> int:
    try:
        return unique_high[pair_id][arm]
    except KeyError:
        raise ValueError(
            f"pair {pair_id}: no unique-high count for arm {arm!r}"
        ) from None


def _secondary_row(
    pair: Pair, unique_high: Mapping[str, Mapping[str, int]]
) -> Tuple[int, ...]:
    """(grades, not-applicable, out-of-scope, unique-high) for the diff arm,
    then for the repo arm."""
    row: List[int] = []
    for arm in ARMS:
        grades = pair.child(arm).grades
        row += [
            len(grades),
            grades.count(NOT_APPLICABLE),
            grades.count(OUT_OF_SCOPE),
            _unique(unique_high, pair.pair_id, arm),
        ]
    return tuple(row)


def _secondary_values(sums: Sequence[int], n: int) -> Tuple[Optional[Fraction], ...]:
    """repo − diff of the four metrics from column sums over n pairs."""
    dg, dn, do, du, rg, rn, ro, ru = sums
    return (
        _diff(_ratio(rn, rg), _ratio(dn, dg)),
        _diff(_ratio(ro, rg), _ratio(do, dg)),
        _diff(_ratio(rg, n), _ratio(dg, n)),
        _diff(_ratio(ru, n), _ratio(du, n)),
    )


def secondary_summary(
    pairs: Sequence[Pair],
    unique_high: Mapping[str, Mapping[str, int]],
    indices: Draws,
) -> SecondarySummary:
    """The secondary outcomes of `pairs` (one reviewer's, enrollment order),
    with intervals from the pair draws `indices`. `unique_high` is records.py's
    {pair_id: {arm: count}}; a pair it lacks raises ValueError."""
    an = _analysis()
    rows = [_secondary_row(p, unique_high) for p in pairs]
    totals = [sum(col) for col in zip(*rows)] if rows else [0] * 8
    arms = {
        arm: ArmSecondary(arm, len(pairs), *totals[4 * k : 4 * k + 4])
        for k, arm in enumerate(ARMS)
    }
    point = _secondary_values(totals, len(pairs))
    per_draw = [
        _secondary_values(
            [sum(col) for col in zip(*(rows[i] for i in draw))], len(draw)
        )
        for draw in indices
    ]
    contrasts = {
        name: SecondaryContrast(
            point[k], an.percentile_interval([v[k] for v in per_draw])
        )
        for k, name in enumerate(METRICS)
    }
    return SecondarySummary(len(pairs), arms, contrasts, len(indices))


# --- repo-specific counts ---------------------------------------------------------


@dataclass(frozen=True)
class ArmCounts:
    grades: int
    wrong: int
    high: int
    failures: int


@dataclass(frozen=True)
class RepoRow:
    repo: str  # the repo, or UNKNOWN
    pairs: int
    arms: Dict[str, ArmCounts]


def repo_counts(
    pairs: Sequence[Pair], repo_of: Mapping[str, Optional[str]]
) -> List[RepoRow]:
    """Per repo, the pairs and each arm's grades, wrong, high and failures;
    repos by name, UNKNOWN (no row, or no repo) last."""
    acc: Dict[str, List[int]] = {}
    for pair in pairs:
        repo = repo_of.get(pair.pair_id) or UNKNOWN
        a = acc.setdefault(repo, [0] * 9)
        a[0] += 1
        for k, arm in enumerate(ARMS):
            c = pair.child(arm)
            for j, v in enumerate((len(c.grades), c.wrong, c.high, int(c.failed))):
                a[1 + 4 * k + j] += v
    names = sorted(r for r in acc if r != UNKNOWN) + (
        [UNKNOWN] if UNKNOWN in acc else []
    )
    return [
        RepoRow(
            name,
            acc[name][0],
            {
                arm: ArmCounts(*acc[name][1 + 4 * k : 5 + 4 * k])
                for k, arm in enumerate(ARMS)
            },
        )
        for name in names
    ]


# --- the standardized primary ------------------------------------------------------

# (repo or None, diff grades, diff wrong, repo grades, repo wrong)
_RepoRow = Tuple[Optional[str], int, int, int, int]


def _repo_rows(
    pairs: Sequence[Pair], repo_of: Mapping[str, Optional[str]]
) -> List[_RepoRow]:
    return [
        (
            repo_of.get(p.pair_id),
            len(p.diff.grades),
            p.diff.wrong,
            len(p.repo.grades),
            p.repo.wrong,
        )
        for p in pairs
    ]


def _standardize(
    rows: Iterable[_RepoRow], weights: Mapping[str, int]
) -> Tuple[Optional[Fraction], Optional[Fraction], Tuple[str, ...]]:
    """(diff share, repo share, eligible repos) over `rows`; the shares are
    None when no repo is eligible."""
    acc: Dict[str, List[int]] = {}
    for name, dg, dw, rg, rw in rows:
        if name is None:
            continue
        a = acc.setdefault(name, [0, 0, 0, 0])
        a[0] += dg
        a[1] += dw
        a[2] += rg
        a[3] += rw
    eligible = tuple(
        sorted(
            r for r, a in acc.items() if a[0] > 0 and a[2] > 0 and weights.get(r, 0) > 0
        )
    )
    total = sum(weights[r] for r in eligible)
    if not total:
        return None, None, eligible
    d_sum = sum(
        (weights[r] * Fraction(acc[r][1], acc[r][0]) for r in eligible), Fraction(0)
    )
    r_sum = sum(
        (weights[r] * Fraction(acc[r][3], acc[r][2]) for r in eligible), Fraction(0)
    )
    return d_sum / total, r_sum / total, eligible


@dataclass(frozen=True)
class Standardized:
    """The primary standardized to the enrolled repo mix (module docstring,
    "Standardized primary")."""

    diff: Optional[Fraction]
    repo: Optional[Fraction]
    contrast: Optional[Fraction]
    eligible: Tuple[str, ...]
    excluded: Tuple[str, ...]
    coverage: Optional[Fraction]  # eligible weight / known-repo weight
    unknown_pairs: int
    interval: Any  # analysis.Interval


def standardized_primary(
    pairs: Sequence[Pair],
    repo_of: Mapping[str, Optional[str]],
    weights: Mapping[str, int],
    indices: Draws,
) -> Standardized:
    """The standardized primary over `pairs`, weighted by `weights` (the
    enrolled pairs per known repo) and bootstrapped on `indices`."""
    an = _analysis()
    rows = _repo_rows(pairs, repo_of)
    diff, repo, eligible = _standardize(rows, weights)
    draws: List[Optional[Fraction]] = []
    for draw in indices:
        d, r, _ = _standardize((rows[i] for i in draw), weights)
        draws.append(None if d is None or r is None else r - d)
    known = {r for r, w in weights.items() if w > 0}
    total = sum(weights[r] for r in known)
    return Standardized(
        diff=diff,
        repo=repo,
        contrast=_diff(repo, diff),
        eligible=eligible,
        excluded=tuple(sorted(known - set(eligible))),
        coverage=_ratio(sum(weights[r] for r in eligible), total),
        unknown_pairs=sum(1 for row in rows if row[0] is None),
        interval=an.percentile_interval(draws),
    )


# --- first review per PR -----------------------------------------------------------


@dataclass(frozen=True)
class FirstReviews:
    """The pairs kept, and how many were kept (every pair in `pairs`,
    unidentifiable ones included), dropped, and unidentifiable."""

    pairs: List[Pair]
    kept: int
    dropped: int
    unidentifiable: int


def first_review_per_pr(
    pairs: Sequence[Pair],
    identity: Mapping[str, Identity],
    enrolled: Optional[Sequence[str]] = None,
) -> FirstReviews:
    """Keep each identifiable (repo, pr)'s first enrolled review, drop its
    repeats, and keep every unidentifiable pair (module docstring, "First
    review per PR"). `enrolled` is every enrolled pair_id in enrollment order,
    missing-data pairs included; omitted, it is the order of `pairs`."""
    order = [p.pair_id for p in pairs] if enrolled is None else enrolled
    first: Dict[Tuple[str, int], str] = {}
    for pair_id in order:
        who = identity.get(pair_id)
        if who is not None:
            first.setdefault(who, pair_id)
    kept: List[Pair] = []
    dropped = unidentifiable = 0
    for pair in pairs:
        who = identity.get(pair.pair_id)
        if who is None:
            unidentifiable += 1
            kept.append(pair)
        elif first.get(who, pair.pair_id) == pair.pair_id:
            kept.append(pair)
        else:
            dropped += 1
    return FirstReviews(kept, len(kept), dropped, unidentifiable)
