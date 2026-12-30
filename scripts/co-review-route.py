#!/usr/bin/env python3
"""Apply co-review policy to host model resolution and count returned reviews.

    resolve  one reviewer's model on a route (see references/routes.md)
    select   walk co-review-args.py's candidates in order, resolving each on
             the route, and print the selected set or the one host action
             the caller must take before calling again
    count    returned reviews toward the two-reviewer minimum

select prints {route, select, route_resolution, cli, selected, skipped, next}.
On the cli route route_resolution is false and `cli` lists every candidate for
PATH/gate detection. Otherwise `cli` lists the candidates the route never
resolves (`book`, custom commands), `selected` holds resolve results to
dispatch, and `skipped` the terminal misses with their status and detail.
`next` is null when selection is final (exit 0), else one action (exit 3):

    search   look up `model` for `reviewer` and call again with that filtered
             listing as --capabilities REVIEWER=, --searched REVIEWER=MODEL,
             and --provider-instance REVIEWER=ID when the action names one
    approve  interactive only: ask the operator to pick from `eligible`, then
             call again with --approve REVIEWER=MODEL, or --decline REVIEWER
             to skip it and resolve the next candidate

A launcher rejection with model_unavailable is a fact for the next call:
--rejected REVIEWER=MODEL with the launcher's choices as --capabilities
REVIEWER=, plus --provider-instance REVIEWER=ID naming the instance that
rejected it. --refused REVIEWER=MODEL names a model the caller has already
moved off: it is never offered or accepted as a replacement. Keep the listing
that authorized the launch as --catalog REVIEWER= in case the refresh omits the
rejected model. MODEL may be the pin or, on t3, its resolved host ID. Retry a rejected pin once with an approved
replacement the provider serves. Skip a rejected retry or an unapproved change.
For other pre-start launcher rejections, --failed REVIEWER=STATUS skips the
reviewer with that status before model resolution.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, List, Optional

from agent_host import Provider, resolve_model
from agent_host_t3 import (
    matching_providers,
    pin_equivalent,
    pin_search,
    reviewer_options,
    single_provider_problem,
)

# Reviewer -> the T3 driverKind that runs it. A reviewer with no entry has no
# T3 route unless --provider-instance names one.
T3_DRIVERS = {"codex": "codex", "agy": "antigravity", "copilot": "githubCopilot"}

MINIMUM_RAN = 2


class InputError(Exception):
    pass


_STDIN: list[str] = []


def load_json(path: str, what: str) -> Any:
    try:
        if path == "-":
            # Several readers may name stdin; it can be consumed only once.
            if not _STDIN:
                _STDIN.append(sys.stdin.read())
            text = _STDIN[0]
        else:
            text = Path(path).read_text()
        return json.loads(text)
    except (OSError, ValueError) as exc:
        raise InputError(f"{what}: cannot read {path}: {exc}") from exc


def read_providers(
    data: Any,
    route: str,
    reviewer: str,
    instance: Optional[str],
) -> list[Provider]:
    if route == "t3":
        return matching_providers(data, T3_DRIVERS.get(reviewer), instance)
    provider = Provider.from_snapshot(data)
    return [provider] if instance is None or provider.instance == instance else []


def pin_names(
    route: str,
    reviewer: str,
    requested: str,
    listings: tuple[Optional[str], ...],
    instance: Optional[str],
) -> set[str]:
    """The names a launcher could have rejected for `requested`.

    A pin-equivalent selection dispatches the host ID, so a rejection naming
    that ID is a rejection of the pin itself and earns the one retry.
    """
    names = {requested}
    if route == "t3":
        for path in listings:
            if path:
                equivalent = pin_equivalent(
                    load_json(path, "capabilities"),
                    T3_DRIVERS.get(reviewer),
                    instance,
                    requested,
                )
                if equivalent is not None:
                    names.add(equivalent[0])
    return names


def resolve_one(
    route: str,
    reviewer: str,
    requested: str,
    *,
    capabilities: Optional[str] = None,
    catalog: Optional[str] = None,
    no_catalog: bool = False,
    approve: Optional[str] = None,
    searched: Optional[str] = None,
    pin_rejected: bool = False,
    provider_instance: Optional[str] = None,
    refused: Optional[str] = None,
) -> dict[str, Any]:
    """Resolve one reviewer's model on `route`; the `resolve` subcommand's core."""
    if route == "cli":
        result: dict[str, Any] = {
            "requested_model": requested,
            "model": requested,
            "status": "ok",
            "verified": False,
        }
    elif reviewer == "grok":
        result = {
            "requested_model": requested,
            "model": None,
            "status": "provider_unavailable",
            "detail": "host-managed Grok cannot verify the CLI telemetry and upload protections",
        }
    else:
        providers = None
        listing: list[Provider] = []
        target, options = requested, None
        live = None
        if capabilities:
            live = load_json(capabilities, "capabilities")
            providers = read_providers(live, route, reviewer, provider_instance)
            if catalog:
                listing = read_providers(
                    load_json(catalog, "capabilities"),
                    route,
                    reviewer,
                    provider_instance,
                )
            if route == "t3" and reviewer == "copilot" and not provider_instance:
                # Copilot's two T3 drivers are different launchers, not spare
                # accounts, so never pick between them.
                problem = single_provider_problem(providers)
                if problem:
                    return {
                        "requested_model": requested,
                        "model": None,
                        "status": "provider_unavailable",
                        "detail": problem,
                        "route": route,
                        "reviewer": reviewer,
                    }
            if route == "t3":
                # A served equivalent is the pin itself, so it wins over a
                # standing replacement approval, as a served pin does.
                equivalent = pin_equivalent(
                    live,
                    T3_DRIVERS.get(reviewer),
                    provider_instance,
                    requested,
                )
                if equivalent is not None:
                    target, options, owner = equivalent
                    # Dispatch on the account that offered this level.
                    providers = [p for p in providers if p.instance == owner]
        elif not no_catalog or route == "t3":
            raise InputError(f"--capabilities is required for the {route} route")
        excluded = {"gpt-5.6-sol"} if reviewer == "codex" else set()
        if refused:
            excluded.add(refused)
        if pin_rejected:
            # A refresh may retain only a bare ID. Never offer or retry the
            # rejected pin under another name, even with a standing approval.
            excluded.update(
                pin_names(
                    route,
                    reviewer,
                    requested,
                    (capabilities, catalog),
                    provider_instance,
                )
                - {target}
            )
        result = resolve_model(
            target,
            providers,
            approved=approve,
            searched=searched,
            pin_search=pin_search(requested) if route == "t3" else None,
            catalog=listing,
            pin_rejected=pin_rejected,
            excluded=excluded,
        )
        if options is not None:
            # The host's ID and options for the pin itself, not a replacement:
            # the label and thinking level both matched the catalog.
            result["requested_model"] = requested
            if result.get("status") == "ok":
                result.update(options=options, pin_equivalent=True)
        if (
            route == "t3"
            and isinstance(live, dict)
            and result["status"] in ("ok", "replaced")
        ):
            configured = reviewer_options(
                live,
                result["provider_instance"],
                result["model"],
                result.get("options", {}),
            )
            if isinstance(configured, str):
                result.update(
                    status="provider_unavailable", detail=configured, model=None
                )
                result.pop("options", None)
            elif configured:
                result["options"] = configured
    result.update(route=route, reviewer=reviewer)
    return result


def resolve(args: argparse.Namespace) -> int:
    result = resolve_one(
        args.route,
        args.reviewer,
        args.override or args.pin,
        capabilities=args.capabilities,
        catalog=args.catalog,
        no_catalog=args.no_catalog,
        approve=args.approve,
        searched=args.searched,
        pin_rejected=args.pin_rejected,
        provider_instance=args.provider_instance,
    )
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] in ("ok", "replaced") else 3


# Reviewers the route never resolves: `book` is a bundled subagent and a custom
# command runs locally, so both keep CLI detection on every route.
UNROUTED = ("book",)
KEYED = re.compile(r"^([a-z][a-z0-9_-]*)=(.+)$")


def keyed(values: Optional[List[str]], flag: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for value in values or ():
        m = KEYED.match(value)
        if not m:
            raise InputError(f"{flag} wants <reviewer>=<value>, got {value!r}")
        out[m.group(1)] = m.group(2)
    return out


def per_reviewer(values: Optional[List[str]]) -> tuple[Optional[str], dict[str, str]]:
    """Split [REVIEWER=]PATH values into a default path and per-reviewer paths."""
    default: Optional[str] = None
    paths: dict[str, str] = {}
    for value in values or ():
        m = KEYED.match(value)
        if m:
            paths[m.group(1)] = m.group(2)
        else:
            default = value
    return default, paths


def select(args: argparse.Namespace) -> int:
    run = load_json(args.args, "args")
    if not isinstance(run, dict) or not isinstance(run.get("reviewers"), list):
        raise InputError("args: expected co-review-args.py output with `reviewers`")
    first_only = run.get("select") == "first-available"
    interactive = bool(run.get("interactive"))
    flags = run.get("flags") or {}
    approvals = dict(flags.get("reviewer_models") or {})
    operator = keyed(args.approve, "--approve")
    if operator and not interactive:
        raise InputError("--approve needs an interactive run; use --reviewer-model")
    approvals.update(operator)
    pins = keyed(args.pin, "--pin")
    searched = keyed(args.searched, "--searched")
    instances = keyed(args.provider_instance, "--provider-instance")
    rejected = keyed(args.rejected, "--rejected")
    failed = keyed(args.failed, "--failed")
    moved_off = keyed(args.refused, "--refused")
    declined = set(args.decline or ())
    caps_default, caps = per_reviewer(args.capabilities)
    if args.no_catalog and caps_default:
        raise InputError("--no-catalog takes only per-reviewer --capabilities")
    catalog_default, catalogs = per_reviewer(args.catalog)

    out: dict[str, Any] = {
        "route": args.route,
        "select": run.get("select"),
        "selected": [],
        "skipped": [],
        "next": None,
    }
    routed = [
        r
        for r in run["reviewers"]
        if r.get("kind") == "builtin" and r.get("name") not in UNROUTED
    ]
    unrouted = [r["name"] for r in run["reviewers"] if r not in routed]
    if args.route == "cli":
        # CLI detection (PATH probe and gate, in list order) selects; no
        # route resolution is needed.
        out.update(route_resolution=False, cli=[r["name"] for r in run["reviewers"]])
        print(json.dumps(out, sort_keys=True))
        return 0
    out.update(route_resolution=True, cli=unrouted)

    for entry in routed:
        name = entry["name"]
        if name in failed:
            out["skipped"].append(
                {
                    "reviewer": name,
                    "status": failed[name],
                    "detail": "the launcher rejected the reviewer before start",
                }
            )
            continue
        if name not in pins:
            raise InputError(
                f"--pin {name}=<model> is required on the {args.route} route"
            )
        requested = entry.get("model") or pins[name]
        refused = rejected.get(name)
        if refused is not None and refused not in pin_names(
            args.route,
            name,
            requested,
            (caps.get(name, caps_default), catalogs.get(name, catalog_default)),
            instances.get(name),
        ):
            out["skipped"].append(
                {
                    "reviewer": name,
                    "status": "launch_rejected",
                    "detail": f"the launcher also rejected the retry with {refused}",
                }
            )
            continue
        result = resolve_one(
            args.route,
            name,
            requested,
            capabilities=caps.get(name, caps_default),
            catalog=catalogs.get(name, catalog_default),
            no_catalog=args.no_catalog and name not in caps,
            approve=approvals.get(name),
            searched=searched.get(name),
            pin_rejected=refused is not None,
            provider_instance=instances.get(name),
            refused=moved_off.get(name),
        )
        status = result["status"]
        action: Optional[dict[str, Any]] = None
        if status in ("ok", "replaced"):
            out["selected"].append(result)
            if first_only:
                break
            continue
        if status == "model_unconfirmed" and result.get("search"):
            action = {"action": "search", "model": result["search"]}
        elif (
            status == "model_unavailable"
            and interactive
            and name not in approvals
            and name not in declined
            and result.get("eligible")
        ):
            action = {"action": "approve", "eligible": result["eligible"]}
        if action is None:
            detail = result.get("detail")
            if status == "model_unavailable" and name in declined:
                detail = "operator declined the replacement"
            out["skipped"].append(
                {"reviewer": name, "status": status, "detail": detail}
            )
            continue
        action.update(reviewer=name, result=result)
        if result.get("provider_instance"):
            action["provider_instance"] = result["provider_instance"]
        out["next"] = action
        break
    print(json.dumps(out, sort_keys=True))
    return 3 if out["next"] else 0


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
    r.add_argument(
        "--route",
        required=True,
        help="cli, t3, or a host supplying a normalized provider snapshot",
    )
    listing = r.add_mutually_exclusive_group()
    listing.add_argument(
        "--no-catalog",
        action="store_true",
        help="check a managed host pin before an unverified launch",
    )
    listing.add_argument(
        "--capabilities", help="provider snapshot (native catalog on t3), or -"
    )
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
    s = sub.add_parser("select")
    s.add_argument("--args", required=True, help="co-review-args.py output, or -")
    s.add_argument("--route", required=True)
    s.add_argument("--pin", action="append", metavar="REVIEWER=MODEL")
    s.add_argument(
        "--no-catalog",
        action="store_true",
        help="the host lists no models; a reviewer's own --capabilities still applies",
    )
    s.add_argument("--capabilities", action="append", metavar="[REVIEWER=]PATH")
    s.add_argument("--catalog", action="append", metavar="[REVIEWER=]PATH")
    s.add_argument("--searched", action="append", metavar="REVIEWER=MODEL")
    s.add_argument("--provider-instance", action="append", metavar="REVIEWER=ID")
    s.add_argument(
        "--approve",
        action="append",
        metavar="REVIEWER=MODEL",
        help="the operator's replacement choice (interactive runs only)",
    )
    s.add_argument(
        "--decline",
        action="append",
        metavar="REVIEWER",
        help="the operator declined every replacement for REVIEWER",
    )
    s.add_argument(
        "--rejected",
        action="append",
        metavar="REVIEWER=MODEL",
        help="the launcher rejected MODEL with model_unavailable",
    )
    s.add_argument(
        "--refused",
        action="append",
        metavar="REVIEWER=MODEL",
        help="a model never to offer or accept as REVIEWER's replacement",
    )
    s.add_argument(
        "--failed",
        action="append",
        metavar="REVIEWER=STATUS",
        help="pre-start launcher rejection other than model_unavailable",
    )
    args = ap.parse_args(argv)
    try:
        if args.cmd == "count":
            return count(args)
        if args.cmd == "select":
            return select(args)
        return resolve(args)
    except (InputError, ValueError) as exc:
        print(f"co-review-route: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
