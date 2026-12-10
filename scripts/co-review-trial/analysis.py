"""Repo-access trial: the primary-analysis statistics, as pure functions.

This module is the trial's analysis as frozen in its protocol: nothing here
reads a file, the network, the reservation store or the clock, and the
standard library is its only dependency. Callers build `Pair` records (from
the trial ledger and the reservation store) and pass them in; every number a
function returns is a function of those records and its arguments alone. The
design is dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md, sections
"Outcomes", "Analysis and safety look" and "Decision and freeze".

scripts/co-review-stats.py loads this file by path (its directory has a
hyphen) as `trial_analysis`.

## Records

A `Pair` is one enrolled pair: one reviewer, one reviewed input, two children.
The arms are named "diff" (control: diff-only) and "repo" (treatment: repo
access). Every contrast is repo minus diff. Pass a reviewer's pairs in
enrollment order; the safety look reads the first 50 in list order.

A `Child` is one arm's assignment:

  grades    the verdict labels the grading reconcilers gave the findings
            counted for this child, one label per finding ("high", "wrong",
            "not-applicable", "out-of-scope", or any other label).
  outcome   "ok", or the failure kind: "failed", "timed_out", "abandoned",
            "no_result". Anything but "ok" is an operational failure.
  reason    why it failed; required, non-empty, when outcome is not "ok".
  terminal  whether the child reached a terminal disposition. A non-terminal
            child is missing data: metrics still count what it holds, but
            `decide` returns "undefined" while any child is non-terminal.

A known failure with no output is a Child with a failure outcome and no
grades: it contributes zero findings and one failure. A failed child that has
grades anyway counts those grades as given (the design counts every graded
finding whose source label appears in the child's grading packet) and still
counts one failure.

## Exactness

Counts are integers and every ratio is a `fractions.Fraction`, so a point
estimate, a bootstrap percentile and every threshold comparison in `decide`
and `safety_look` is exact: a difference of exactly 5 or 10 percentage points
is never pushed over its threshold by float rounding. Only the Newcombe score
interval, which needs square roots and a normal quantile, is float; it is
reported, never compared against a threshold.

## Percentiles

`percentile_interval` uses the nearest-rank rule of co-review-stats.py's
`nearest_rank`: the p-quantile of B values is the ceil(p*B)-th smallest (and
at least the 1st). Here p is an exact Fraction (1/40 and 39/40), so with
B = 10,000 the 95% interval is exactly the 250th and the 9,750th smallest
draws; a float p would put 0.025*10000 at 250.00000000000003 and move the
lower bound to the 251st.
"""

from __future__ import annotations

import math
import random
import statistics
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from typing import (
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    Union,
)

ARMS = ("diff", "repo")
CONTROL = "diff"
TREATMENT = "repo"
OK = "ok"
FAILURE_OUTCOMES = ("failed", "timed_out", "abandoned", "no_result")
OUTCOMES = (OK,) + FAILURE_OUTCOMES
WRONG = "wrong"
HIGH = "high"

# Pair bootstrap ("Analysis and safety look").
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 20261206
LOWER_QUANTILE = Fraction(1, 40)  # 0.025
UPPER_QUANTILE = Fraction(39, 40)  # 0.975

# Newcombe's paired score interval: the two-sided 95% normal quantile.
Z_975 = statistics.NormalDist().inv_cdf(0.975)

# Safety look: the first 50 enrolled pairs; pause when the repo arm's failure
# proportion exceeds the diff arm's by MORE than 10 percentage points.
SAFETY_LOOK_PAIRS = 50
SAFETY_PAUSE_EXCESS = Fraction(1, 10)

# Decision ("Decision and freeze"). Qualify needs all three:
#   primary interval upper bound <  PRIMARY_UPPER_BELOW
#   yield interval lower bound   >  YIELD_LOWER_ABOVE
#   observed failure increase    <= FAILURE_INCREASE_MAX
PRIMARY_UPPER_BELOW = Fraction(0)
YIELD_LOWER_ABOVE = Fraction(-1, 10)
FAILURE_INCREASE_MAX = Fraction(1, 20)
# Harm (see `decide`): primary lower bound > PRIMARY_HARM_LOWER_ABOVE, or yield
# upper bound < YIELD_HARM_UPPER_BELOW, or failure increase > the maximum above.
PRIMARY_HARM_LOWER_ABOVE = Fraction(0)
YIELD_HARM_UPPER_BELOW = Fraction(0)

Estimate = Union[Fraction, float]
Statistic = Callable[[Sequence["Pair"]], Optional[Estimate]]


# --------------------------------------------------------------------------
# Records
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Child:
    """One arm's assignment in a pair. See the module docstring, "Records"."""

    grades: Tuple[str, ...]
    outcome: str
    reason: Optional[str]
    terminal: bool
    # Derived counts, fixed at construction so the bootstrap's inner loop
    # reads integers instead of rescanning `grades`.
    wrong: int = field(init=False, repr=False, compare=False)
    high: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.grades, tuple) or not all(
            isinstance(g, str) and g for g in self.grades
        ):
            raise ValueError("grades must be a tuple of non-empty strings")
        if self.outcome not in OUTCOMES:
            raise ValueError(
                f"outcome must be one of {', '.join(OUTCOMES)}: {self.outcome!r}"
            )
        if self.reason is not None and not isinstance(self.reason, str):
            raise ValueError("reason must be a string or None")
        if self.outcome != OK and not (self.reason and self.reason.strip()):
            raise ValueError(f"outcome {self.outcome!r} needs a non-empty reason")
        if type(self.terminal) is not bool:
            raise ValueError("terminal must be a bool")
        object.__setattr__(self, "wrong", self.grades.count(WRONG))
        object.__setattr__(self, "high", self.grades.count(HIGH))

    @property
    def failed(self) -> bool:
        """True for an operational failure: any outcome other than "ok"."""
        return self.outcome != OK


@dataclass(frozen=True)
class Pair:
    """One enrolled pair: a reviewer's diff-only and repo-access children."""

    pair_id: str
    reviewer: str
    diff: Child
    repo: Child

    def __post_init__(self) -> None:
        for name in ("pair_id", "reviewer"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise ValueError(f"{name} must be a non-empty string")
        for arm in ARMS:
            if not isinstance(getattr(self, arm), Child):
                raise ValueError(f"{arm} must be a Child")

    def child(self, arm: str) -> Child:
        if arm == CONTROL:
            return self.diff
        if arm == TREATMENT:
            return self.repo
        raise ValueError(f"arm must be one of {', '.join(ARMS)}: {arm!r}")


_CHILD_KEYS = frozenset(("grades", "outcome", "reason", "terminal"))
_PAIR_KEYS = frozenset(("pair_id", "reviewer") + ARMS)


def _child_from_dict(arm: str, data: object) -> Child:
    if not isinstance(data, Mapping):
        raise ValueError(f"{arm}: expected an object")
    keys = set(data)
    if keys != _CHILD_KEYS:
        missing = sorted(_CHILD_KEYS - keys)
        extra = sorted(keys - _CHILD_KEYS)
        raise ValueError(f"{arm}: missing keys {missing}, unknown keys {extra}")
    grades = data["grades"]
    if not isinstance(grades, (list, tuple)):
        raise ValueError(f"{arm}: grades must be a list")
    try:
        return Child(
            grades=tuple(grades),
            outcome=data["outcome"],
            reason=data["reason"],
            terminal=data["terminal"],
        )
    except ValueError as exc:
        raise ValueError(f"{arm}: {exc}") from None


def pair_from_dict(data: object) -> Pair:
    """Build a Pair from its plain-dict form, raising ValueError on bad input.

    The form is {"pair_id": str, "reviewer": str, "diff": child, "repo":
    child}, each child {"grades": [str, ...], "outcome": str, "reason": str or
    null, "terminal": bool}. Every key is required and an unknown key is an
    error, so a misspelt field fails loudly instead of reading as absent.
    """
    if not isinstance(data, Mapping):
        raise ValueError("pair: expected an object")
    keys = set(data)
    if keys != _PAIR_KEYS:
        missing = sorted(_PAIR_KEYS - keys)
        extra = sorted(keys - _PAIR_KEYS)
        raise ValueError(f"pair: missing keys {missing}, unknown keys {extra}")
    return Pair(
        pair_id=data["pair_id"],
        reviewer=data["reviewer"],
        diff=_child_from_dict(CONTROL, data["diff"]),
        repo=_child_from_dict(TREATMENT, data["repo"]),
    )


def group_by_reviewer(pairs: Sequence[Pair]) -> Dict[str, List[Pair]]:
    """Each reviewer's pairs, in input order, keyed by reviewer name sorted.

    The trial analyzes each reviewer separately; run `reviewer_report` (or the
    bootstrap) on each group with the same seed.
    """
    groups: Dict[str, List[Pair]] = {}
    for pair in pairs:
        groups.setdefault(pair.reviewer, []).append(pair)
    return {name: groups[name] for name in sorted(groups)}


def _check_one_reviewer(reviewer: str, pairs: Sequence[Pair]) -> None:
    seen = set()
    for pair in pairs:
        if pair.reviewer != reviewer:
            raise ValueError(
                f"pair {pair.pair_id}: reviewer {pair.reviewer!r}, expected {reviewer!r}"
            )
        if pair.pair_id in seen:
            raise ValueError(f"duplicate pair_id {pair.pair_id!r}")
        seen.add(pair.pair_id)


# --------------------------------------------------------------------------
# Per-arm metrics and point estimates
# --------------------------------------------------------------------------


def _ratio(num: int, den: int) -> Optional[Fraction]:
    return Fraction(num, den) if den else None


def _diff(repo: Optional[Fraction], diff: Optional[Fraction]) -> Optional[Fraction]:
    if repo is None or diff is None:
        return None
    return repo - diff


@dataclass(frozen=True)
class ArmMetrics:
    """One arm's metrics over one reviewer's pairs.

    assignments    number of pairs (each pair assigns each arm once).
    grades         total grades over the arm's children (the primary's
                   denominator, reported so a change in mix is visible).
    wrong, high    grades equal to "wrong" / "high".
    primary        wrong / grades; None when grades == 0.
    useful_yield   high / assignments; None when assignments == 0.
    failures       children whose outcome is not "ok".
    failure_rate   failures / assignments; None when assignments == 0.
    failure_reasons  Counter of (outcome, reason) over the failed children.
    nonterminal    children not at a terminal disposition (missing data).
    """

    arm: str
    assignments: int
    grades: int
    wrong: int
    high: int
    primary: Optional[Fraction]
    useful_yield: Optional[Fraction]
    failures: int
    failure_rate: Optional[Fraction]
    failure_reasons: "Counter[Tuple[str, str]]"
    nonterminal: int


def arm_metrics(pairs: Sequence[Pair], arm: str) -> ArmMetrics:
    """The `ArmMetrics` of `arm` ("diff" or "repo") over `pairs`."""
    children = [pair.child(arm) for pair in pairs]
    n = len(children)
    grades = sum(len(c.grades) for c in children)
    wrong = sum(c.wrong for c in children)
    high = sum(c.high for c in children)
    failures = sum(1 for c in children if c.failed)
    reasons: "Counter[Tuple[str, str]]" = Counter(
        (c.outcome, c.reason or "") for c in children if c.failed
    )
    return ArmMetrics(
        arm=arm,
        assignments=n,
        grades=grades,
        wrong=wrong,
        high=high,
        primary=_ratio(wrong, grades),
        useful_yield=_ratio(high, n),
        failures=failures,
        failure_rate=_ratio(failures, n),
        failure_reasons=reasons,
        nonterminal=sum(1 for c in children if not c.terminal),
    )


@dataclass(frozen=True)
class Contrasts:
    """repo − diff for each metric; None when either side is undefined."""

    primary: Optional[Fraction]
    useful_yield: Optional[Fraction]
    failure_rate: Optional[Fraction]


def contrasts(pairs: Sequence[Pair]) -> Contrasts:
    """Point estimates of repo − diff for primary, useful yield and failure rate.

    Each arm's figure is pooled over all its children (the primary is total
    wrong over total grades, not a mean of per-child shares), so a child with
    no findings adds nothing to the primary's numerator or denominator.
    """
    n = len(pairs)
    d_grades = d_wrong = d_high = d_fail = 0
    r_grades = r_wrong = r_high = r_fail = 0
    for pair in pairs:
        d, r = pair.diff, pair.repo
        d_grades += len(d.grades)
        d_wrong += d.wrong
        d_high += d.high
        d_fail += d.outcome != OK
        r_grades += len(r.grades)
        r_wrong += r.wrong
        r_high += r.high
        r_fail += r.outcome != OK
    return Contrasts(
        primary=_diff(_ratio(r_wrong, r_grades), _ratio(d_wrong, d_grades)),
        useful_yield=_diff(_ratio(r_high, n), _ratio(d_high, n)),
        failure_rate=_diff(_ratio(r_fail, n), _ratio(d_fail, n)),
    )


def primary_difference(pairs: Sequence[Pair]) -> Optional[Fraction]:
    """repo − diff of the pooled wrong share; None when either arm has no grades."""
    return contrasts(pairs).primary


def yield_difference(pairs: Sequence[Pair]) -> Optional[Fraction]:
    """repo − diff of high grades per assignment; None for zero pairs."""
    return contrasts(pairs).useful_yield


def failure_difference(pairs: Sequence[Pair]) -> Optional[Fraction]:
    """repo − diff of the failure proportion; None for zero pairs."""
    return contrasts(pairs).failure_rate


# --------------------------------------------------------------------------
# Pair bootstrap
# --------------------------------------------------------------------------


def bootstrap_indices(
    n_pairs: int, draws: int = BOOTSTRAP_DRAWS, seed: int = BOOTSTRAP_SEED
) -> List[Tuple[int, ...]]:
    """The resampled pair indices: `draws` tuples of `n_pairs` indices each.

    One `random.Random(seed)` generates every draw in order; draw k is
    tuple(rng.randrange(n_pairs) for each of n_pairs positions), sampling
    pairs with replacement. The result depends only on (n_pairs, draws,
    seed), so every contrast computed from the same indices uses the same
    resamples. Raises ValueError for n_pairs < 1 or draws < 1: with no pairs
    there is nothing to resample, and the interval is undefined instead.
    """
    if n_pairs < 1:
        raise ValueError("no pairs to resample")
    if draws < 1:
        raise ValueError("draws must be at least 1")
    rng = random.Random(seed)
    return [tuple(rng.randrange(n_pairs) for _ in range(n_pairs)) for _ in range(draws)]


def bootstrap_statistic(
    pairs: Sequence[Pair],
    statistic: Statistic,
    indices: Sequence[Tuple[int, ...]],
) -> List[Optional[Estimate]]:
    """`statistic` on each resample: [statistic([pairs[i] for i in draw]) ...].

    Each resampled pair carries both children whole (all their grades and any
    failure). A None in the result is a draw where the statistic is undefined.
    """
    return [statistic([pairs[i] for i in draw]) for draw in indices]


@dataclass(frozen=True)
class Interval:
    """A percentile interval over bootstrap draws.

    lower, upper    the bounds; both None when the interval is undefined.
    draws           number of draws.
    undefined_draws draws whose statistic was None. Any undefined draw makes
                    the whole interval undefined: dropping those draws would
                    condition the interval on the denominator not vanishing.
    """

    lower: Optional[Estimate]
    upper: Optional[Estimate]
    draws: int
    undefined_draws: int

    @property
    def defined(self) -> bool:
        return self.lower is not None and self.upper is not None


UNDEFINED_NO_PAIRS = Interval(lower=None, upper=None, draws=0, undefined_draws=0)


def nearest_rank(ordered: Sequence[Estimate], p: Fraction) -> Estimate:
    """The ceil(p*n)-th smallest of the sorted `ordered` (at least the 1st)."""
    if not ordered:
        raise ValueError("no values")
    rank = max(1, math.ceil(p * len(ordered)))
    return ordered[rank - 1]


def percentile_interval(
    values: Sequence[Optional[Estimate]],
    lower: Fraction = LOWER_QUANTILE,
    upper: Fraction = UPPER_QUANTILE,
) -> Interval:
    """Nearest-rank percentile interval of the draws' values.

    With B draws, lower = the ceil(B/40)-th smallest value and upper = the
    ceil(39B/40)-th smallest, by default. Undefined (bounds None) when there
    are no draws or any draw is None; `undefined_draws` counts the Nones.
    """
    missing = sum(1 for v in values if v is None)
    if not values or missing:
        return Interval(None, None, len(values), missing)
    ordered = sorted(v for v in values if v is not None)
    return Interval(
        nearest_rank(ordered, lower), nearest_rank(ordered, upper), len(values), 0
    )


@dataclass(frozen=True)
class BootstrapIntervals:
    """Percentile 95% intervals of repo − diff from one set of pair draws."""

    primary: Interval
    useful_yield: Interval
    failure_rate: Interval
    draws: int
    seed: int


def bootstrap_intervals(
    pairs: Sequence[Pair],
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> BootstrapIntervals:
    """Pair-bootstrap intervals for the primary, yield and failure contrasts.

    Pass one reviewer's pairs. All three contrasts are computed from the same
    `bootstrap_indices(len(pairs), draws, seed)` resamples, by `contrasts`,
    the function that gives the point estimates. Zero pairs gives three
    undefined intervals with zero draws.
    """
    if not pairs:
        return BootstrapIntervals(
            UNDEFINED_NO_PAIRS, UNDEFINED_NO_PAIRS, UNDEFINED_NO_PAIRS, 0, seed
        )
    results = [
        contrasts([pairs[i] for i in draw])
        for draw in bootstrap_indices(len(pairs), draws, seed)
    ]
    return BootstrapIntervals(
        primary=percentile_interval([c.primary for c in results]),
        useful_yield=percentile_interval([c.useful_yield for c in results]),
        failure_rate=percentile_interval([c.failure_rate for c in results]),
        draws=draws,
        seed=seed,
    )


# --------------------------------------------------------------------------
# Paired failure difference: Newcombe's score interval, method 10
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class FailureTable:
    """Pairs by which children failed (outcome not "ok")."""

    neither: int
    diff_only: int
    repo_only: int
    both: int

    @property
    def n(self) -> int:
        return self.neither + self.diff_only + self.repo_only + self.both


def failure_table(pairs: Sequence[Pair]) -> FailureTable:
    """Count pairs with neither, diff-only, repo-only and both children failing."""
    counts = Counter((p.diff.failed, p.repo.failed) for p in pairs)
    return FailureTable(
        neither=counts[(False, False)],
        diff_only=counts[(True, False)],
        repo_only=counts[(False, True)],
        both=counts[(True, True)],
    )


def wilson_interval(x: int, n: int, z: float = Z_975) -> Tuple[float, float]:
    """Wilson score interval for x/n, no continuity correction (n > 0)."""
    p = x / n
    centre = 2 * n * p + z * z
    spread = z * math.sqrt(z * z + 4 * n * p * (1 - p))
    den = 2 * (n + z * z)
    return (centre - spread) / den, (centre + spread) / den


def newcombe_paired_interval(
    e: int, f: int, g: int, h: int, z: float = Z_975
) -> Optional[Tuple[float, float]]:
    """Newcombe (1998) method 10: score interval for a paired difference.

    Newcombe RG, "Improved confidence intervals for the difference between
    binomial proportions based on paired data", Statistics in Medicine
    1998;17:2635-2650. In the paper's notation e = both positive, f = first
    only, g = second only, h = neither, n = e+f+g+h, and the interval is for
    theta = pi1 - pi2 with estimate theta_hat = (f - g)/n.

    Method 8 (p. 2639): theta_hat - delta to theta_hat + epsilon, where
      (l1, u1) = Wilson score interval for (e+f)/n, (l2, u2) for (e+g)/n,
      dl1 = (e+f)/n - l1, du1 = u1 - (e+f)/n,
      dl2 = (e+g)/n - l2, du2 = u2 - (e+g)/n,
      delta   = sqrt(dl1^2 - 2*phi*dl1*du2 + du2^2),
      epsilon = sqrt(du1^2 - 2*phi*du1*dl2 + dl2^2),
      phi = (e*h - f*g) / sqrt((e+f)(g+h)(e+g)(f+h)), 0 if that product is 0.
    Method 10 is method 8 with phi's numerator replaced by
    max(e*h - f*g - n/2, 0) when e*h > f*g, and unchanged otherwise.

    Returns (lower, upper) as floats, or None when n = 0. The bounds are not
    clamped to [-1, 1]; the formula keeps them there up to float rounding.
    """
    for name, value in (("e", e), ("f", f), ("g", g), ("h", h)):
        if type(value) is not int or value < 0:
            raise ValueError(f"{name} must be a non-negative int")
    n = e + f + g + h
    if n == 0:
        return None
    p1 = (e + f) / n
    p2 = (e + g) / n
    l1, u1 = wilson_interval(e + f, n, z)
    l2, u2 = wilson_interval(e + g, n, z)
    dl1, du1 = p1 - l1, u1 - p1
    dl2, du2 = p2 - l2, u2 - p2
    numerator = float(e * h - f * g)
    if e * h > f * g:
        numerator = max(e * h - f * g - n / 2, 0.0)
    product = (e + f) * (g + h) * (e + g) * (f + h)
    phi = numerator / math.sqrt(product) if product else 0.0
    delta = math.sqrt(max(0.0, dl1 * dl1 - 2 * phi * dl1 * du2 + du2 * du2))
    epsilon = math.sqrt(max(0.0, du1 * du1 - 2 * phi * du1 * dl2 + dl2 * dl2))
    theta = (f - g) / n
    return theta - delta, theta + epsilon


def failure_difference_interval(
    table: FailureTable, z: float = Z_975
) -> Optional[Tuple[float, float]]:
    """95% score interval for the paired failure difference repo − diff.

    Maps the table onto Newcombe's notation with repo as the first proportion
    and diff as the second: e = both, f = repo_only, g = diff_only,
    h = neither. None when the table is empty.
    """
    return newcombe_paired_interval(
        table.both, table.repo_only, table.diff_only, table.neither, z
    )


# --------------------------------------------------------------------------
# Safety look
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class SafetyLook:
    """The one safety look at a reviewer's first 50 enrolled pairs.

    verdict   "waiting" (fewer than 50 pairs, or a non-terminal child among
              the first 50), "pause" or "continue".
    pairs     pairs inspected (min(len(pairs), 50)).
    diff_failures, repo_failures, diff_rate, repo_rate, difference
              observed failures per arm over the inspected pairs, their
              proportions and repo − diff; the rates are None while waiting.
    There is no efficacy output: the look reads failures only.
    """

    verdict: str
    pairs: int
    nonterminal: int
    diff_failures: int
    repo_failures: int
    diff_rate: Optional[Fraction]
    repo_rate: Optional[Fraction]
    difference: Optional[Fraction]


def safety_look(pairs: Sequence[Pair]) -> SafetyLook:
    """Safety look over the first SAFETY_LOOK_PAIRS pairs, in list order.

    Waits until there are 50 pairs and all 100 of their children are
    terminal. Then "pause" when repo's failure proportion exceeds diff's by
    MORE than 10 percentage points, compared exactly (so exactly 10 points,
    5 more failures in 50, is "continue"); otherwise "continue". Pairs after
    the 50th do not affect the result, but the whole list is still validated:
    every pair must share pairs[0]'s reviewer and pair_ids must be unique
    (ValueError otherwise).
    """
    if pairs:
        _check_one_reviewer(pairs[0].reviewer, pairs)
    window = list(pairs[:SAFETY_LOOK_PAIRS])
    nonterminal = sum(1 for p in window for c in (p.diff, p.repo) if not c.terminal)
    d_fail = sum(1 for p in window if p.diff.failed)
    r_fail = sum(1 for p in window if p.repo.failed)
    if len(window) < SAFETY_LOOK_PAIRS or nonterminal:
        return SafetyLook(
            "waiting", len(window), nonterminal, d_fail, r_fail, None, None, None
        )
    d_rate = Fraction(d_fail, len(window))
    r_rate = Fraction(r_fail, len(window))
    difference = r_rate - d_rate
    verdict = "pause" if difference > SAFETY_PAUSE_EXCESS else "continue"
    return SafetyLook(
        verdict, len(window), 0, d_fail, r_fail, d_rate, r_rate, difference
    )


# --------------------------------------------------------------------------
# Decision
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Decision:
    """The adoption decision for one reviewer.

    verdict         "qualify", "retain" or "undefined".
    classification  for "retain": "harm" or "inconclusive"; None otherwise.
    reasons         one line per condition that failed, harm signal seen, or
                    missing input; empty only for "qualify".
    """

    verdict: str
    classification: Optional[str]
    reasons: Tuple[str, ...]


def _exact(name: str, value: object) -> Fraction:
    # Floats are refused so a threshold comparison can never turn on rounding
    # noise; the bootstrap and point estimates here are all Fractions.
    if isinstance(value, bool) or not isinstance(value, (int, Fraction)):
        raise TypeError(
            f"{name} must be an int or Fraction, not {type(value).__name__}"
        )
    return Fraction(value)


def decide(
    primary: Interval,
    useful_yield: Interval,
    failure_increase: Optional[Fraction],
    missing_data: bool,
) -> Decision:
    """Apply the trial's decision rule to one reviewer.

    Inputs: the primary (wrong share, repo − diff) 95% interval, the useful
    yield (repo − diff) 95% interval, the OBSERVED failure-rate increase
    repo − diff (a point estimate, not an interval), and whether any data is
    missing (a non-terminal child, or loss the caller detected).

    undefined  missing_data, either interval undefined, or failure_increase
               None. Adoption is withheld.
    qualify    all three, exactly:
                 primary.upper   <  0
                 yield.lower     >  -1/10
                 failure_increase <= 1/20
    retain     otherwise, classified as
      harm         primary.lower > 0 (repo significantly raises the wrong
                   share), OR yield.upper < 0 (repo significantly lowers the
                   yield), OR failure_increase > 1/20 (the operational
                   threshold is exceeded). This definition of harm is this
                   module's, not the design's: the design asks only that
                   inconclusive results be reported apart from evidence of
                   harm. Harm is read off the same 95% intervals, so it means
                   the interval excludes "no difference" in the harmful
                   direction, except failures, where the design's own
                   threshold is on the observed increase.
      inconclusive any other retain.

    Interval bounds and failure_increase must be int or Fraction (TypeError
    for a float), so each comparison is exact; at exactly 1/20 the increase
    passes, at exactly -1/10 the yield bound fails.
    """
    reasons: List[str] = []
    if missing_data:
        reasons.append("missing data: a child is non-terminal or a grade is lost")
    if not primary.defined:
        reasons.append(
            f"primary interval undefined ({primary.undefined_draws} undefined draws)"
        )
    if not useful_yield.defined:
        reasons.append(
            f"yield interval undefined ({useful_yield.undefined_draws} undefined draws)"
        )
    if failure_increase is None:
        reasons.append("failure increase undefined")
    if reasons:
        return Decision("undefined", None, tuple(reasons))

    p_lo = _exact("primary.lower", primary.lower)
    p_hi = _exact("primary.upper", primary.upper)
    y_lo = _exact("useful_yield.lower", useful_yield.lower)
    y_hi = _exact("useful_yield.upper", useful_yield.upper)
    fail = _exact("failure_increase", failure_increase)

    if not p_hi < PRIMARY_UPPER_BELOW:
        reasons.append(f"primary upper bound {p_hi} is not below {PRIMARY_UPPER_BELOW}")
    if not y_lo > YIELD_LOWER_ABOVE:
        reasons.append(f"yield lower bound {y_lo} is not above {YIELD_LOWER_ABOVE}")
    if not fail <= FAILURE_INCREASE_MAX:
        reasons.append(f"failure increase {fail} exceeds {FAILURE_INCREASE_MAX}")
    if not reasons:
        return Decision("qualify", None, ())

    harm: List[str] = []
    if p_lo > PRIMARY_HARM_LOWER_ABOVE:
        harm.append(f"harm: primary lower bound {p_lo} is above 0")
    if y_hi < YIELD_HARM_UPPER_BELOW:
        harm.append(f"harm: yield upper bound {y_hi} is below 0")
    if fail > FAILURE_INCREASE_MAX:
        harm.append(f"harm: failure increase {fail} exceeds {FAILURE_INCREASE_MAX}")
    return Decision("retain", "harm" if harm else "inconclusive", tuple(reasons + harm))


# --------------------------------------------------------------------------
# One reviewer, end to end
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ReviewerReport:
    """Everything the primary analysis reports for one reviewer.

    nonterminal is the count of non-terminal children over both arms; any
    makes the decision "undefined".
    """

    reviewer: str
    pairs: int
    diff: ArmMetrics
    repo: ArmMetrics
    point: Contrasts
    bootstrap: BootstrapIntervals
    failures: FailureTable
    failure_interval: Optional[Tuple[float, float]]
    nonterminal: int
    decision: Decision


def reviewer_report(
    reviewer: str,
    pairs: Sequence[Pair],
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> ReviewerReport:
    """Run the metrics, the pair bootstrap and Newcombe's interval for one
    reviewer, and feed them to `decide`.

    Every pair must belong to `reviewer` and pair_ids must be unique
    (ValueError otherwise). Zero pairs is allowed and decides "undefined".
    """
    _check_one_reviewer(reviewer, pairs)
    diff = arm_metrics(pairs, CONTROL)
    repo = arm_metrics(pairs, TREATMENT)
    point = contrasts(pairs)
    boot = bootstrap_intervals(pairs, draws, seed)
    table = failure_table(pairs)
    nonterminal = diff.nonterminal + repo.nonterminal
    decision = decide(
        boot.primary, boot.useful_yield, point.failure_rate, nonterminal > 0
    )
    return ReviewerReport(
        reviewer=reviewer,
        pairs=len(pairs),
        diff=diff,
        repo=repo,
        point=point,
        bootstrap=boot,
        failures=table,
        failure_interval=failure_difference_interval(table),
        nonterminal=nonterminal,
        decision=decision,
    )
