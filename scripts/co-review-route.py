#!/usr/bin/env python3
"""Apply co-review policy to host model resolution and count returned reviews."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, List, Optional

from agent_host import Provider, resolve_model
from agent_host_t3 import select_provider

# Reviewer -> the T3 driverKind that runs it. A reviewer with no entry has no
# T3 route unless --provider-instance names one.
T3_DRIVERS = {"codex": "codex", "agy": "antigravity"}

MINIMUM_RAN = 2


class InputError(Exception):
    pass


def load_json(path: str, what: str) -> Any:
    try:
        text = sys.stdin.read() if path == "-" else Path(path).read_text()
        return json.loads(text)
    except (OSError, ValueError) as exc:
        raise InputError(f"{what}: cannot read {path}: {exc}") from exc


def read_provider(
    path: str,
    route: str,
    reviewer: str,
    instance: Optional[str],
    requested: Optional[str] = None,
) -> Optional[Provider]:
    data = load_json(path, "capabilities")
    if route == "t3":
        return select_provider(data, T3_DRIVERS.get(reviewer), instance, requested)
    provider = Provider.from_snapshot(data)
    return provider if instance is None or provider.instance == instance else None


def resolve(args: argparse.Namespace) -> int:
    requested = args.override or args.pin
    if args.route == "cli":
        result: dict[str, Any] = {
            "requested_model": requested,
            "model": requested,
            "status": "ok",
            "verified": False,
        }
    elif args.reviewer == "grok":
        result = {
            "requested_model": requested,
            "model": None,
            "status": "provider_unavailable",
            "detail": "host-managed Grok cannot verify the CLI telemetry and upload protections",
        }
    else:
        if not args.capabilities:
            raise InputError(f"--capabilities is required for the {args.route} route")
        provider = read_provider(
            args.capabilities,
            args.route,
            args.reviewer,
            args.provider_instance,
            requested,
        )
        catalog = None
        if args.catalog and provider:
            catalog = read_provider(
                args.catalog, args.route, args.reviewer, provider.instance
            )
        result = resolve_model(
            requested,
            provider,
            approved=args.approve,
            searched=args.searched,
            catalog=catalog,
            pin_rejected=args.pin_rejected,
            excluded=("gpt-5.6-sol",) if args.reviewer == "codex" else (),
        )
        # During initial discovery the pin may be hidden on any matching account.
        # Returning an instance here would confine the follow-up to one of them.
        if (
            args.route == "t3"
            and args.provider_instance is None
            and not args.pin_rejected
            and result["status"] == "model_unconfirmed"
            and result.get("search") == requested
        ):
            result.pop("provider_instance", None)
    result.update(route=args.route, reviewer=args.reviewer)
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
    r.add_argument(
        "--route",
        required=True,
        help="cli, t3, or a host supplying a normalized provider snapshot",
    )
    r.add_argument(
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
    args = ap.parse_args(argv)
    try:
        if args.cmd == "count":
            return count(args)
        return resolve(args)
    except (InputError, ValueError) as exc:
        print(f"co-review-route: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
