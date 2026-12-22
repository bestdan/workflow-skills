"""Repo-access trial: the cost outcomes, elapsed time and tokens, as pure
functions over the reservation store's pairs.

scripts/co-review-stats.py loads this file by path (its directory has a
hyphen) as `trial_costs`, for its owner-run `--trial repo-access` report.
Nothing inside a co-review run imports it, and nothing here reads a file, the
network or the clock: the caller passes in whatever was read. The design is
dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md, "Outcomes" (elapsed
time, token consumption) and "Analysis and safety look"; the issues are #1852
and #1877.

## Inputs

A store pair, as store.py's `list_pairs` folds it. Each child's terminal
update carries the launcher's measurements in its `data`
(co-review-trial/launcher.py, "Timings" and the `usage` record):

- `elapsed_s`  the reservation's reserved_at to terminal: assignment through
               result or failure, snapshot preparation included
- `prep_s`     the child's setup, its snapshot export included
- `dispatch_s` the CLI's spawn to exit
- `usage`      "reported" | "zero" | "unknown", with `input_tokens` (cached
               input included), `cached_input_tokens` and `output_tokens`

## Elapsed time

Each terminal child falls in exactly one class, checked in this order:

- timed out   disposition `timed-out`. Its time is the deadline, so it is
              counted apart and kept out of the percentiles.
- no report   disposition `failed`, `abandoned` or `crossed-over`: the child
              ended without a reviewer result. Counted apart.
- missing     disposition `ran` with no `elapsed_s`. Counted apart.
- timed       disposition `ran` with an `elapsed_s`. Only these enter the
              median and p90 of elapsed, preparation and dispatch seconds;
              a timed child lacking `prep_s` or `dispatch_s` is left out of
              that column alone.

A child not yet terminal is counted as non-terminal and in no class. The
within-pair difference is repo minus diff `elapsed_s`, over the pairs whose
two children are both timed; its median gets a pair-bootstrap interval.

## Tokens

A terminal child's count is known when its `usage` is `zero` (a verified
pre-model failure, every count 0) or `reported` with that count an integer.
Anything else, an `unknown` status or a missing `usage` included, is unknown.
Each mean is over the children whose count is known, and carries `known` and
`assignments` (the arm's terminal children): when they differ the mean is
over partial coverage, and a report must say so. The within-pair difference
(repo minus diff) and the per-pair reviewer total (diff plus repo) are over
the pairs where both children's count is known; the difference's mean gets
a pair-bootstrap interval.

## Live co-review time

The live run a pair was enrolled from is its ledger run row, keyed by the
pair's (host, run_id) as waits.py's `read_run_rows` returns them. Its live
time is `reconciled_at` minus `invoked_at`, co-review-record.py's run timing
stamps. A pair whose row is not found, lacks either stamp, or has
`reconciled_at` before `invoked_at` is counted apart; the median and p90 are
over the rest.

## Within effort

Effort moves seconds and tokens directly, so a report gives both per effort
beside the pooled figures. `by_effort` splits the store pairs; the summaries
above then run on each group unchanged.

## Grading usage

records.py's `grading_usage` gives, per grading, the grader's and the
matcher's input (cached input included) and output tokens, each None when
unknown, and the number of pairs the grading enrolled. A pair is charged an
equal share of its grading's usage: the base run and the cross-reviewer
matching serve every enrolled pair at once. Each mean is over the pairs whose
grading's four counts are all known, out of the pairs given; it is kept apart
from the reviewer's own tokens above.

## Intervals and percentiles

Every interval resamples the contributing pairs with analysis.py's
`bootstrap_indices` and the protocol's draws and seed, and reads it with
`percentile_interval`, so a cost interval is built exactly as the yield and
failure intervals are; the primary's resamples pairs within strata instead
(analysis.py, "The stratified primary"). Percentiles are nearest-rank
(`analysis.nearest_rank`): the p-quantile of n values is the ceil(p*n)-th
smallest.
"""

from __future__ import annotations

import importlib.util
import math
import sys
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ARMS = ("diff", "repo")
RAN = "ran"
TIMED_OUT = "timed-out"
NO_REPORT = frozenset({"failed", "abandoned", "crossed-over"})
TERMINAL = frozenset({RAN, TIMED_OUT}) | NO_REPORT
MEDIAN = Fraction(1, 2)
P90 = Fraction(9, 10)
TOKEN_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")
# The two counts a pair contrast is drawn for; cached input is reported per
# arm only, as a part of input.
CONTRAST_FIELDS = ("input_tokens", "output_tokens")
REPORTED = "reported"
ZERO = "zero"

Number = Any  # int, float or Fraction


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


# --- reading one child --------------------------------------------------------


def _children(pair: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    raw = pair.get("children")
    raw = raw if isinstance(raw, dict) else {}
    out: Dict[str, Dict[str, Any]] = {}
    for arm in ARMS:
        child = raw.get(arm)
        out[arm] = child if isinstance(child, dict) else {}
    return out


def _data(child: Dict[str, Any]) -> Dict[str, Any]:
    data = child.get("data")
    return data if isinstance(data, dict) else {}


def _seconds(value: Any) -> Optional[float]:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        return None
    return float(value)


def _count(value: Any) -> Optional[int]:
    if isinstance(value, bool) or type(value) is not int or value < 0:
        return None
    return value


def disposition(child: Dict[str, Any]) -> Optional[str]:
    d = child.get("disposition")
    return d if isinstance(d, str) and d in TERMINAL else None


def elapsed_class(child: Dict[str, Any]) -> Optional[str]:
    """ "timed out" | "no report" | "missing" | "timed", or None for a child
    that is not terminal (module docstring, "Elapsed time")."""
    d = disposition(child)
    if d is None:
        return None
    if d == TIMED_OUT:
        return "timed out"
    if d in NO_REPORT:
        return "no report"
    return "timed" if _seconds(_data(child).get("elapsed_s")) is not None else "missing"


def token_count(child: Dict[str, Any], name: str) -> Optional[int]:
    """The child's `name` count, or None when it is unknown (module
    docstring, "Tokens"). A non-terminal child's count is unknown."""
    if disposition(child) is None:
        return None
    data = _data(child)
    status = data.get("usage")
    if status == ZERO:
        return 0
    if status == REPORTED:
        return _count(data.get(name))
    return None


# --- statistics ---------------------------------------------------------------


def percentile(values: Sequence[Number], p: Fraction) -> Optional[Number]:
    """Nearest-rank p-quantile of `values`, None when there are none."""
    if not values:
        return None
    return _analysis().nearest_rank(sorted(values), p)


def mean(values: Sequence[Number]) -> Optional[Fraction]:
    """Exact mean, None when there are no values."""
    if not values:
        return None
    if all(type(v) is int for v in values):
        # The bootstrap's inner loop: an integer sum, one Fraction.
        return Fraction(sum(values), len(values))
    return sum((Fraction(v) for v in values), Fraction(0)) / len(values)


def pair_interval(
    values: Sequence[Number],
    statistic: Callable[[Sequence[Number]], Optional[Number]],
    draws: int,
    seed: int,
) -> Any:
    """The pair-bootstrap 95% interval of `statistic` over per-pair values,
    resampled with analysis.py's own indices (module docstring)."""
    an = _analysis()
    if not values:
        return an.UNDEFINED_NO_PAIRS
    indices = an.bootstrap_indices(len(values), draws, seed)
    return an.percentile_interval(
        [statistic([values[i] for i in draw]) for draw in indices]
    )


# --- elapsed time -------------------------------------------------------------


@dataclass
class Spread:
    """Median and p90 of some seconds, and how many values they cover."""

    n: int
    median: Optional[float]
    p90: Optional[float]


def spread(values: Sequence[float]) -> Spread:
    return Spread(len(values), percentile(values, MEDIAN), percentile(values, P90))


@dataclass
class ArmElapsed:
    """One arm's elapsed time. `apart` counts the children outside the
    percentiles by class ("timed out", "no report", "missing") and
    "not terminal"."""

    arm: str
    assignments: int  # terminal children
    elapsed: Spread
    prep: Spread
    dispatch: Spread
    apart: Dict[str, int] = field(default_factory=dict)


@dataclass
class ElapsedSummary:
    pairs: int
    arms: Dict[str, ArmElapsed]
    within_pair: Spread  # repo − diff elapsed_s, over pairs both timed
    within_pair_interval: Any  # analysis.Interval of its median


APART = ("timed out", "no report", "missing", "not terminal")


def elapsed_summary(
    pairs: Sequence[Dict[str, Any]], draws: int, seed: int
) -> ElapsedSummary:
    """Elapsed time per arm and within pairs (module docstring)."""
    arms: Dict[str, ArmElapsed] = {}
    for arm in ARMS:
        apart = {k: 0 for k in APART}
        elapsed: List[float] = []
        prep: List[float] = []
        dispatch: List[float] = []
        assignments = 0
        for pair in pairs:
            child = _children(pair)[arm]
            cls = elapsed_class(child)
            if cls is None:
                apart["not terminal"] += 1
                continue
            assignments += 1
            if cls != "timed":
                apart[cls] += 1
                continue
            data = _data(child)
            elapsed.append(float(data["elapsed_s"]))
            for key, into in (("prep_s", prep), ("dispatch_s", dispatch)):
                value = _seconds(data.get(key))
                if value is not None:
                    into.append(value)
        arms[arm] = ArmElapsed(
            arm, assignments, spread(elapsed), spread(prep), spread(dispatch), apart
        )
    diffs: List[float] = []
    for pair in pairs:
        children = _children(pair)
        if all(elapsed_class(children[a]) == "timed" for a in ARMS):
            d, r = (float(_data(children[a])["elapsed_s"]) for a in ARMS)
            diffs.append(r - d)
    return ElapsedSummary(
        pairs=len(pairs),
        arms=arms,
        within_pair=spread(diffs),
        within_pair_interval=pair_interval(
            diffs, lambda vs: percentile(vs, MEDIAN), draws, seed
        ),
    )


# --- within effort ------------------------------------------------------------


def by_effort(
    pairs: Sequence[Dict[str, Any]], efforts: Sequence[Optional[str]]
) -> List[Tuple[Optional[str], List[Dict[str, Any]]]]:
    """The store pairs grouped by effort, in order within a group: efforts by
    name, None (unknown) last. `efforts` holds one per pair."""
    if len(pairs) != len(efforts):
        raise ValueError(f"{len(pairs)} pairs but {len(efforts)} efforts")
    groups: Dict[Optional[str], List[Dict[str, Any]]] = {}
    for pair, effort in zip(pairs, efforts):
        groups.setdefault(effort, []).append(pair)
    known: List[Optional[str]] = list(sorted(e for e in groups if e is not None))
    return [(e, groups[e]) for e in known + ([None] if None in groups else [])]


# --- tokens -------------------------------------------------------------------


@dataclass
class Mean:
    """A mean over the `known` of `assignments` children. `partial` is True
    when some terminal assignment's count is unknown: the mean is then over
    partial coverage."""

    value: Optional[Fraction]
    known: int
    assignments: int

    @property
    def partial(self) -> bool:
        return self.known < self.assignments


@dataclass
class ArmTokens:
    arm: str
    assignments: int
    reported: int
    zero: int
    unknown: int
    means: Dict[str, Mean]  # TOKEN_FIELDS -> mean per assignment


@dataclass
class PairTokens:
    """One count over the pairs where both children's count is known."""

    pairs: int
    difference: Optional[Fraction]  # mean repo − diff
    interval: Any  # analysis.Interval of that mean
    total: Optional[Fraction]  # mean diff + repo: the reviewer's cost per pair


@dataclass
class TokenSummary:
    pairs: int
    arms: Dict[str, ArmTokens]
    paired: Dict[str, PairTokens]  # CONTRAST_FIELDS -> paired figures


def _usage_status(child: Dict[str, Any]) -> str:
    status = _data(child).get("usage")
    return status if status in (REPORTED, ZERO) else "unknown"


def token_summary(
    pairs: Sequence[Dict[str, Any]], draws: int, seed: int
) -> TokenSummary:
    """Token means per arm and within pairs (module docstring)."""
    arms: Dict[str, ArmTokens] = {}
    for arm in ARMS:
        terminal = [
            c for c in (_children(p)[arm] for p in pairs) if disposition(c) is not None
        ]
        statuses = [_usage_status(c) for c in terminal]
        means: Dict[str, Mean] = {}
        for name in TOKEN_FIELDS:
            known = [
                v for v in (token_count(c, name) for c in terminal) if v is not None
            ]
            means[name] = Mean(mean(known), len(known), len(terminal))
        arms[arm] = ArmTokens(
            arm,
            len(terminal),
            statuses.count(REPORTED),
            statuses.count(ZERO),
            statuses.count("unknown"),
            means,
        )
    paired: Dict[str, PairTokens] = {}
    for name in CONTRAST_FIELDS:
        both: List[Tuple[int, int]] = []
        for pair in pairs:
            children = _children(pair)
            d, r = (
                token_count(children["diff"], name),
                token_count(children["repo"], name),
            )
            if d is not None and r is not None:
                both.append((d, r))
        diffs = [r - d for d, r in both]
        paired[name] = PairTokens(
            pairs=len(both),
            difference=mean(diffs),
            interval=pair_interval(diffs, mean, draws, seed),
            total=mean([d + r for d, r in both]),
        )
    return TokenSummary(len(pairs), arms, paired)


# --- live co-review time ------------------------------------------------------

RunKey = Tuple[str, str]  # host, run_id
LIVE_APART = ("run row not found", "not stamped")


@dataclass
class LiveTime:
    """Live co-review seconds, invocation to first reconciled report, over
    `spread.n` of `pairs` enrolled pairs; `apart` counts the rest by reason
    (module docstring, "Live co-review time")."""

    pairs: int
    spread: Spread
    apart: Dict[str, int] = field(default_factory=dict)


def live_time(
    pairs: Sequence[Dict[str, Any]], rows: Dict[RunKey, Dict[str, Any]]
) -> LiveTime:
    apart = {k: 0 for k in LIVE_APART}
    values: List[float] = []
    for pair in pairs:
        pk = pair.get("pair_key")
        pk = pk if isinstance(pk, dict) else {}
        host, run_id = pk.get("host"), pk.get("run_id")
        row = (
            rows.get((host, run_id))
            if isinstance(host, str) and isinstance(run_id, str)
            else None
        )
        if not isinstance(row, dict):
            apart["run row not found"] += 1
            continue
        start, end = _seconds(row.get("invoked_at")), _seconds(row.get("reconciled_at"))
        if start is None or end is None or end < start:
            apart["not stamped"] += 1
            continue
        values.append(end - start)
    return LiveTime(len(pairs), spread(values), apart)


# --- grading usage ------------------------------------------------------------

GRADING_FIELDS = (
    "grader_input_tokens",
    "grader_output_tokens",
    "matcher_input_tokens",
    "matcher_output_tokens",
)


@dataclass
class GradingCost:
    """Mean grading tokens per pair over `known` of `pairs` pairs: `input`
    and `output` are grader plus matcher, `means` each of GRADING_FIELDS."""

    pairs: int
    known: int
    input: Optional[Fraction]
    output: Optional[Fraction]
    means: Dict[str, Optional[Fraction]] = field(default_factory=dict)


def grading_cost(usage: Sequence[Optional[Dict[str, Any]]]) -> GradingCost:
    """`usage` holds, per enrolled pair, its grading's usage as records.py's
    `grading_usage` gives it, or None when the pair has no single grading
    (module docstring, "Grading usage")."""
    shares: List[Dict[str, Fraction]] = []
    for u in usage:
        if not isinstance(u, dict):
            continue
        enrolled = _count(u.get("enrolled"))
        counts = {name: _count(u.get(name)) for name in GRADING_FIELDS}
        if not enrolled or any(v is None for v in counts.values()):
            continue
        shares.append(
            {k: Fraction(v, enrolled) for k, v in counts.items() if v is not None}
        )
    means = {name: mean([s[name] for s in shares]) for name in GRADING_FIELDS}
    return GradingCost(
        pairs=len(usage),
        known=len(shares),
        input=mean(
            [s["grader_input_tokens"] + s["matcher_input_tokens"] for s in shares]
        ),
        output=mean(
            [s["grader_output_tokens"] + s["matcher_output_tokens"] for s in shares]
        ),
        means=means,
    )
