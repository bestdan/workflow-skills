#!/usr/bin/env python3
"""Resolve a co-review reviewer's model against the route that will dispatch it.

A reviewer ships with one pinned model. The CLI route runs that pin as written.
The T3 route (`delegate_task`) serves only what `orchestrator_capabilities`
lists, so the same pin can be served by one route and refused by the other.
This helper decides, from the capabilities result, whether the T3 route can run
the reviewer and with which model.

    co-review-route.py resolve --reviewer codex --pin gpt-5.6-terra \
        --capabilities caps.json [--approve gpt-6.1-terra] [--searched MODEL]
    co-review-route.py count --run run.json

`resolve` prints one JSON object and exits 0 when the reviewer can be
dispatched (`status` is `ok` or `replaced`), 3 when it cannot, 2 on bad input.
`status` is one of:

  ok                    the requested model is served; `model` is that ID.
  replaced              it is not, and the operator-approved replacement is
                        served; `model` is the replacement. Only `--approve`
                        can cause this, and only for a missing pin.
  provider_unavailable  the provider instance is missing, disabled or cannot
                        run child tasks. Decided before any model is looked
                        at, so no model change can fix it; `disabled` says
                        whether the instance is disabled.
  model_unavailable     the provider is fine and the list is complete, but it
                        does not serve the model. `available` and `eligible`
                        are the choices to offer the operator.
  model_unconfirmed     the list is partial (`omittedModels`), so absence
                        proves nothing. `search` is the model to look up with one
                        targeted `orchestrator_capabilities` call; rerun with
                        `--searched <that model>` on its result. A replacement
                        approved for a pin that stayed missing is searched the
                        same way. Still partial after its own search, it stays
                        unconfirmed and the reviewer is not dispatched.
  replacement_refused   the approved replacement is one the reviewer must not
                        run (gpt-5.6-sol for codex, see reviewers/codex.md).

`--route cli` skips all of it: the CLI route has no capabilities to check, so
the model is the pin (or the config override) as written, `verified` false.

`count` reads a run record and prints how many reviewers returned a review and
whether the two-reviewer minimum holds: only `ran` reviewers count. Commit-status failure classification is separate.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# Reviewer -> the T3 driverKind that runs it. A reviewer with no entry has no
# T3 route unless --provider-instance names one.
DRIVERS = {"codex": "codex", "agy": "antigravity"}

MINIMUM_RAN = 2


class InputError(Exception):
    pass


def load_json(path: str, what: str) -> Any:
    try:
        text = sys.stdin.read() if path == "-" else Path(path).read_text()
        return json.loads(text)
    except (OSError, ValueError) as exc:
        raise InputError(f"{what}: cannot read {path}: {exc}") from exc


def is_partial(*values: Any) -> bool:
    """True when any `omittedModels` value says the list was cut short.

    The tool reports it as a count, a list of omitted models or a flag; any
    non-empty value means models exist that `models` does not show.
    """
    for value in values:
        if isinstance(value, bool):
            if value:
                return True
        elif isinstance(value, (int, float)):
            if value > 0:
                return True
        elif value:
            return True
    return False


def model_ids(provider: Dict[str, Any]) -> List[str]:
    ids = []
    for model in provider.get("models") or []:
        if isinstance(model, dict) and isinstance(model.get("id"), str):
            ids.append(model["id"])
        elif isinstance(model, str):
            ids.append(model)
    return ids


def is_disabled(provider: Dict[str, Any]) -> bool:
    return any("disabled" in str(c).lower() for c in provider.get("constraints") or [])


def pick_provider(
    providers: List[Dict[str, Any]], driver: Optional[str], instance: Optional[str]
) -> Optional[Dict[str, Any]]:
    if instance:
        matches = [p for p in providers if p.get("providerInstanceId") == instance]
    else:
        matches = [p for p in providers if p.get("driverKind") == driver]
    for provider in matches:
        if provider.get("canRunChildTask") and not is_disabled(provider):
            return provider
    return matches[0] if matches else None


def refused(reviewer: str, model: str) -> bool:
    return reviewer == "codex" and model == "gpt-5.6-sol"


def resolve_t3(
    reviewer: str,
    requested: str,
    caps: Dict[str, Any],
    approve: Optional[str],
    searched: Optional[str],
    instance: Optional[str],
    catalog: Optional[Dict[str, Any]],
    pin_rejected: bool,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "route": "t3",
        "reviewer": reviewer,
        "requested_model": requested,
        "model": None,
    }
    providers = caps.get("providers")
    if not isinstance(providers, list):
        raise InputError("capabilities: no `providers` list")
    driver = DRIVERS.get(reviewer)
    if not driver and not instance:
        out.update(
            status="provider_unavailable",
            disabled=False,
            detail=f"no T3 provider is mapped to {reviewer}; pass --provider-instance",
        )
        return out
    provider = pick_provider(providers, driver, instance)
    if provider is None:
        out.update(
            status="provider_unavailable",
            disabled=False,
            detail=f"capabilities list no provider instance for {instance or driver}",
        )
        return out
    out["provider_instance"] = provider.get("providerInstanceId")
    # The provider gate comes first and ignores `models`: a disabled instance
    # can still list models its picker shows as enabled.
    if is_disabled(provider) or not provider.get("canRunChildTask"):
        constraints = [str(c) for c in provider.get("constraints") or []]
        out.update(
            status="provider_unavailable",
            disabled=is_disabled(provider),
            detail="; ".join(constraints) or "provider cannot run child tasks",
        )
        return out

    ids = model_ids(provider)
    partial = is_partial(provider.get("omittedModels"), caps.get("omittedModels"))
    choices = ids.copy()
    if catalog is not None:
        original = pick_provider(catalog["providers"], driver, out["provider_instance"])
        if original is not None:
            choices = list(dict.fromkeys(model_ids(original) + ids))
    out["available"] = choices
    out["eligible"] = [
        m for m in choices if m != requested and not refused(reviewer, m)
    ]
    out["partial"] = partial

    def complete_for(term: str) -> bool:
        # A listing proves absence only when nothing was omitted and it is
        # either the full list or the targeted search for this very term.
        return not partial and searched in (None, term)

    def unconfirmed(term: str) -> Dict[str, Any]:
        again = searched != term
        out.update(
            status="model_unconfirmed",
            search=term if again else None,
            detail=(
                f"the current listing does not establish whether {term} is served"
                if again
                else f"the targeted search for {term} still came back partial"
            ),
        )
        return out

    if requested in ids and not pin_rejected:
        out.update(status="ok", model=requested)
        return out
    # An approval searched for by name means the pin's absence was already
    # confirmed by the earlier call, so only the replacement is in question.
    if not (
        pin_rejected or complete_for(requested) or (approve and searched == approve)
    ):
        return unconfirmed(requested)
    if not approve or approve == requested:
        out.update(
            status="model_unavailable",
            detail=f"{requested} is not served on this route",
        )
        return out
    if refused(reviewer, approve):
        out.update(
            status="replacement_refused",
            detail=f"{approve} is a model {reviewer} must not review with",
        )
        return out
    if approve in ids:
        out.update(status="replaced", model=approve)
        return out
    if complete_for(approve):
        out.update(
            status="model_unavailable",
            detail=f"{requested} is not served, and neither is the approved {approve}",
        )
        return out
    return unconfirmed(approve)


def resolve(args: argparse.Namespace) -> int:
    requested = args.override or args.pin
    if args.route == "cli":
        result: Dict[str, Any] = {
            "route": "cli",
            "reviewer": args.reviewer,
            "requested_model": requested,
            "model": requested,
            "status": "ok",
            "verified": False,
        }
    else:
        caps = load_json(args.capabilities, "capabilities")
        if not isinstance(caps, dict):
            raise InputError("capabilities: expected an object")
        catalog = load_json(args.catalog, "catalog") if args.catalog else None
        if catalog is not None and (
            not isinstance(catalog, dict)
            or not isinstance(catalog.get("providers"), list)
        ):
            raise InputError("catalog: expected an object with a providers list")
        result = resolve_t3(
            args.reviewer,
            requested,
            caps,
            args.approve,
            args.searched,
            args.provider_instance,
            catalog,
            args.pin_rejected,
        )
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] in ("ok", "replaced") else 3


def count(args: argparse.Namespace) -> int:
    run = load_json(args.run, "run")
    reviewers = run.get("reviewers") if isinstance(run, dict) else None
    if not isinstance(reviewers, list):
        raise InputError("run: expected an object with a `reviewers` list")
    ran = failed = 0
    skipped = []
    for reviewer in reviewers:
        disposition = (
            reviewer.get("disposition") if isinstance(reviewer, dict) else None
        )
        if disposition == "ran":
            ran += 1
        elif disposition in ("failed", "timed-out"):
            failed += 1
        elif disposition == "skipped":
            skipped.append(
                {"name": reviewer.get("name"), "reason": reviewer.get("reason")}
            )
    print(
        json.dumps(
            {
                "ran": ran,
                "failed": failed,
                "skipped": skipped,
                "minimum_met": ran >= MINIMUM_RAN,
            },
            sort_keys=True,
        )
    )
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("resolve")
    r.add_argument("--reviewer", required=True)
    r.add_argument("--pin", required=True, help="the model the reviewer ships with")
    r.add_argument("--route", choices=("t3", "cli"), default="t3")
    r.add_argument("--capabilities", help="orchestrator_capabilities result, or -")
    r.add_argument(
        "--catalog",
        help="initial provider catalog, for choices after a targeted search",
    )
    r.add_argument(
        "--pin-rejected",
        action="store_true",
        help="the launcher rejected the requested pin with model_unavailable",
    )
    r.add_argument("--override", help="the config `model:` override; replaces the pin")
    r.add_argument("--approve", help="operator-approved replacement for a missing pin")
    r.add_argument(
        "--searched",
        metavar="MODEL",
        help="capabilities is the targeted search for MODEL",
    )
    r.add_argument("--provider-instance", help="providerInstanceId to use")
    c = sub.add_parser("count")
    c.add_argument("--run", required=True)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "count":
            return count(args)
        if args.route == "t3" and not args.capabilities:
            raise InputError("--capabilities is required for the t3 route")
        return resolve(args)
    except InputError as exc:
        print(f"co-review-route: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
