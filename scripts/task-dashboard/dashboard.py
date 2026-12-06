"""Task dashboard CLI entry point.

Run as `uv run --no-project --python ">=3.11" scripts/task-dashboard/dashboard.py <command>`.
The program needs 3.11 (tomllib), but the `python3` macOS ships is 3.9, so the
version guard comes before any import that could fail on it. That also means
this file must stay *parseable* by 3.9: no match statements, no parenthesised
context managers, or 3.9 raises a SyntaxError before the guard can run. And
nothing above the guard may use a 3.10+ runtime feature such as `X | Y` on
types: 3.9 parses that fine but raises TypeError when it runs, again before the
guard prints the requirement. Below the guard, 3.9 never gets that far.
"""

import sys

if sys.version_info < (3, 11):
    print(
        "task-dashboard requires Python 3.11+ "
        f"(running {sys.version_info[0]}.{sys.version_info[1]}); "
        'run it with uv run --no-project --python ">=3.11" ...',
        file=sys.stderr,
    )
    sys.exit(1)

import argparse  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import secrets  # noqa: E402
import sqlite3  # noqa: E402
from datetime import date, datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

# The directory name has a hyphen, so it is not importable as a package; put it
# on sys.path and import the siblings as top-level modules.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent_query  # noqa: E402
import agent_remote  # noqa: E402
import agent_view  # noqa: E402
import brief  # noqa: E402
import collector  # noqa: E402
import collector_install  # noqa: E402
import config  # noqa: E402
import db  # noqa: E402
import fleet_now  # noqa: E402
import github_gh  # noqa: E402
import health  # noqa: E402
import include  # noqa: E402
import ingest  # noqa: E402
import overlay  # noqa: E402
import plan_ticks  # noqa: E402
import plans  # noqa: E402
import refresh  # noqa: E402
import server  # noqa: E402
import server_install  # noqa: E402
import sync  # noqa: E402
import whynot  # noqa: E402


def build_parser(
    cls: "type[argparse.ArgumentParser]" = argparse.ArgumentParser,
) -> argparse.ArgumentParser:
    """`cls` is the parser class, which every subparser inherits: the server
    passes one that raises instead of exiting (agent_remote.check_argv)."""
    parser = cls(prog="dashboard", description="Task dashboard.")
    sub = parser.add_subparsers(dest="command")
    init = sub.add_parser(
        "init-db", help="create/migrate the SQLite DB and print its path"
    )
    init.add_argument(
        "--db", help="DB path (default: $TASK_DASHBOARD_DB or the state dir)"
    )
    sync_p = sub.add_parser("sync", help="run one sync now and record it in sync_runs")
    sync_p.add_argument(
        "--mode",
        choices=("incremental", "reconcile", "full"),
        default="incremental",
        help="incremental (default; full when no run has succeeded), reconcile, full",
    )
    sync_p.add_argument(
        "--db", help="DB path (default: $TASK_DASHBOARD_DB or the state dir)"
    )
    sync_p.add_argument(
        "--fleet-warns",
        action="store_true",
        help="exit on the Jira run alone; a failed GitHub fleet step only warns",
    )
    sync_p.add_argument(
        "--config",
        help="config path (default: $TASK_DASHBOARD_CONFIG or ~/.config/task-dashboard)",
    )
    serve_p = sub.add_parser(
        "serve", help="serve the dashboard on 127.0.0.1 and sync on an interval"
    )
    serve_p.add_argument("--port", type=int, help="port (default: server.port)")
    serve_p.add_argument(
        "--db", help="DB path (default: $TASK_DASHBOARD_DB or the state dir)"
    )
    serve_p.add_argument(
        "--config",
        help="config path (default: $TASK_DASHBOARD_CONFIG or ~/.config/task-dashboard)",
    )
    token_p = sub.add_parser("ingest-token", help="fleet view: per-machine tokens")
    token_sub = token_p.add_subparsers(dest="token_command", required=True)
    add_p = token_sub.add_parser(
        "add", help="generate a machine's ingest token and print it once"
    )
    add_p.add_argument("host", help="the machine's short host name, as it snapshots")
    agent_token_p = sub.add_parser(
        "agent-token",
        help="per-machine tokens for POST /agent: another machine's agent runs"
        " the agent commands against this server's DB",
    )
    agent_token_sub = agent_token_p.add_subparsers(dest="token_command", required=True)
    agent_add_p = agent_token_sub.add_parser(
        "add", help="generate a machine's agent token and print it once"
    )
    agent_add_p.add_argument("host", help="the machine's short host name")
    agent_add_p.add_argument(
        "--url",
        help="this server's /agent URL as that machine reaches it, for the"
        " printed [remote] table (default: a placeholder)",
    )
    export_p = sub.add_parser(
        "export", help="write the overlay (pins, order, snoozes, notes) as JSON"
    )
    export_p.add_argument("path", nargs="?", help="output file (default: stdout)")
    export_p.add_argument(
        "--db", help="DB path (default: $TASK_DASHBOARD_DB or the state dir)"
    )
    import_p = sub.add_parser(
        "import", help="replace the overlay with an export file's contents"
    )
    import_p.add_argument("path", help="a file written by `export`")
    import_p.add_argument(
        "--db", help="DB path (default: $TASK_DASHBOARD_DB or the state dir)"
    )
    collect_p = sub.add_parser(
        "collect",
        help="fleet view: snapshot this machine and push it to [collector] ingest_url",
    )
    collect_p.add_argument(
        "--config",
        help="config path (default: $TASK_DASHBOARD_CONFIG or ~/.config/task-dashboard)",
    )
    health_p = sub.add_parser(
        "health",
        help="fleet view: the Health panel's figures for a dated window",
    )
    health_p.add_argument(
        "--since", required=True, type=date.fromisoformat, help="first day, YYYY-MM-DD"
    )
    health_p.add_argument(
        "--until",
        type=date.fromisoformat,
        help="last day, included, YYYY-MM-DD (default: today); days are local time",
    )
    health_p.add_argument(
        "--json", action="store_true", help="print the figures as JSON"
    )
    health_p.add_argument(
        "--db", help="DB path (default: $TASK_DASHBOARD_DB or the state dir)"
    )
    health_p.add_argument(
        "--config",
        help="config path (default: $TASK_DASHBOARD_CONFIG or ~/.config/task-dashboard)",
    )
    tune_p = sub.add_parser(
        "tune",
        help='Now\'s "why not now" answers joined to their score'
        " terms, with suggested [score.categories] and [score.terms]"
        " changes; suggests only",
    )
    tune_p.add_argument(
        "--days",
        type=int,
        default=whynot.WINDOW_DAYS,
        help=f"window in days, ending now (default {whynot.WINDOW_DAYS})",
    )
    tune_p.add_argument("--json", action="store_true", help="print JSON")
    _paths(tune_p)
    view_p = sub.add_parser(
        "view",
        help="print one view's lanes and items, as its page shows them; reads the"
        " DB, no server needed",
    )
    view_p.add_argument("name", help="the view: " + ", ".join(agent_view.PATHS))
    view_p.add_argument("--json", action="store_true", help="print JSON")
    view_p.add_argument(
        "--all",
        action="store_true",
        help="also list what the page hides, each marked with why",
    )
    view_p.add_argument(
        "--include",
        help="comma-separated groups, as the page's ?include= (default: the"
        " view's remembered or configured filter)",
    )
    view_p.add_argument(
        "--mode",
        help="now only: the mode, as the page's ?mode= (default: the saved"
        " mode, else ship)",
    )
    view_p.add_argument(
        "--initiative",
        help="initiatives only: the initiative's key, as the page's ?theme="
        " (default: the one with the most open epic tasks)",
    )
    view_p.add_argument(
        "--theme",
        help="workstreams only: a theme's key (repo:<owner>/<name>, or"
        " linear:initiative:<id> for a Linear initiative, linear:none for Linear"
        " projects in none), as the page's ?theme=; lists its"
        " works' blocking graphs",
    )
    view_p.add_argument(
        "--work",
        help="workstreams only: a workstream id (ms:<owner>/<name>#<n>,"
        " design:<owner>/<name>/<path> or linear:<id>), as the page's ?work=;"
        " lists its blocking graph",
    )
    _paths(view_p)
    scopes_p = sub.add_parser(
        "scopes",
        help="list the scopes `items --scope` takes (repo, workstream, jira, epic,"
        " label, host) with open-item counts; with a query, what it matches",
    )
    scopes_p.add_argument(
        "query",
        nargs="?",
        help="match scope ids and titles, case aside; `all` lists every scope",
    )
    _paths(scopes_p)
    items_p = sub.add_parser(
        "items",
        help="one compact JSON record per item in scope, joined across tracker,"
        " GitHub and the fleet; reads the DB, no server needed",
    )
    items_p.add_argument(
        "--scope",
        action="append",
        help="a scope id or a word `scopes` matches; repeat for a union;"
        " `all` (the default) is no filter",
    )
    items_p.add_argument(
        "--kind", help="comma list of: " + ", ".join(agent_query.KINDS)
    )
    items_p.add_argument(
        "--state",
        help="comma list of the status category: "
        + ", ".join(agent_query.STATES)
        + " (default: todo,started)",
    )
    items_p.add_argument(
        "--only",
        help="comma list of derived facts, all must hold: "
        + ", ".join(agent_query.ONLY),
    )
    items_p.add_argument(
        "--fields",
        help="brief (default), full, or a comma list of field names;"
        " source, key, ref and kind are always included",
    )
    items_p.add_argument("--limit", type=int, help="at most this many items")
    items_p.add_argument("--offset", type=int, default=0, help="skip this many first")
    items_p.add_argument(
        "--jsonl",
        action="store_true",
        help="the header on line one, then one item a line",
    )
    _paths(items_p)
    item_p = sub.add_parser(
        "item",
        help="one item's dossier as JSON: its record and tracker detail, linked"
        " PRs, sessions, worktrees, workstreams, links and overlay",
    )
    item_p.add_argument(
        "ref",
        help="source:key as `items` prints them, or a bare key or ref that"
        " names exactly one item",
    )
    item_p.add_argument(
        "--sections",
        help="comma list of: " + ", ".join(agent_query.SECTIONS) + " (default: all)",
    )
    _paths(item_p)
    brief_p = sub.add_parser(
        "brief",
        help="one call behind a prioritization: a scope's freshness, in-flight"
        " work, blockers, the Now mode's candidates, the owner's signals and"
        f" the gaps, as JSON within about {brief.BUDGET_TOKENS} tokens",
    )
    brief_p.add_argument(
        "--scope",
        action="append",
        help="a scope id or a word `scopes` matches; repeat for a union;"
        " `all` (the default) is no filter",
    )
    brief_p.add_argument(
        "--mode",
        help="the Now mode whose candidates it lists: "
        + ", ".join(fleet_now.MODES)
        + " (default: ship)",
    )
    brief_p.add_argument(
        "--minutes",
        type=int,
        help="a time box: sized candidates up to twice it, then the unsized"
        " apart (Deep ignores it)",
    )
    brief_p.add_argument(
        "--sections",
        help="comma list of: " + ", ".join(brief.SECTIONS) + " (default: all)",
    )
    _paths(brief_p)
    plan_p = sub.add_parser(
        "plan",
        help="set, show or clear a plan: an ordered list of items for one scope"
        " (or `all`), a reason each; a session plan expires at 04:00 local;"
        " outcomes lists what ended session plans left",
    )
    plan_sub = plan_p.add_subparsers(dest="plan_command", required=True)
    plan_set = plan_sub.add_parser(
        "set", help="store a plan from a JSON file, replacing the one for that scope"
    )
    plan_set.add_argument(
        "--scope",
        required=True,
        help="one scope id, a word that matches exactly one, or `all`",
    )
    plan_set.add_argument(
        "--kind",
        choices=overlay.PLAN_KINDS,
        help="standing (default) or session; --minutes makes it a session plan",
    )
    plan_set.add_argument(
        "--minutes",
        type=int,
        help="the time box in minutes (a positive integer); makes a session plan",
    )
    plan_set.add_argument(
        "--mode", help="the Now mode it was made for: " + ", ".join(overlay.NOW_MODES)
    )
    plan_set.add_argument("--by", required=True, help="who wrote it (free text)")
    plan_set.add_argument(
        "--file",
        required=True,
        help="a JSON list of {source, key, reason[, action, est_min]}, in order;"
        " - reads stdin",
    )
    _paths(plan_set)
    plan_show = plan_sub.add_parser("show", help="print the stored plans")
    plan_show.add_argument("--scope", help="only this scope's plans")
    plan_show.add_argument("--kind", choices=overlay.PLAN_KINDS)
    _paths(plan_show)
    plan_clear = plan_sub.add_parser("clear", help="remove a scope's plan")
    plan_clear.add_argument(
        "--scope", required=True, help="the scope id, or `all` for the all-scope plan"
    )
    plan_clear.add_argument(
        "--kind", choices=overlay.PLAN_KINDS, help="only this kind (default: both)"
    )
    _paths(plan_clear)
    plan_outcomes = plan_sub.add_parser(
        "outcomes",
        help="print the records ended session plans left: each entry's state then",
    )
    plan_outcomes.add_argument("--scope", help="only this scope id's records")
    _paths(plan_outcomes)
    refresh_p = sub.add_parser(
        "refresh",
        help="re-read one GitHub PR or issue and rewrite its rows, as the card's"
        " Refresh button does; no server needed, and not a sync",
    )
    refresh_p.add_argument("ref", help="owner/repo#N, or the PR or issue URL")
    refresh_p.add_argument(
        "--json",
        action="store_true",
        help="print the outcome and the item in each view, as `view --json` shapes it",
    )
    _paths(refresh_p)
    ov_p = sub.add_parser(
        "overlay",
        help="one overlay write (ignore, snooze, pin, ...), as the page's buttons"
        " post it, straight to the DB",
    )
    ov_p.add_argument("action", help="one of: " + ", ".join(overlay.ACTIONS))
    ov_p.add_argument("--source", help="the item's source (default: jira)")
    ov_p.add_argument(
        "--key", action="append", help="the item's key; repeat it for `order`"
    )
    for name, what in (
        ("until", "snooze date, YYYY-MM-DD (empty unsnoozes)"),
        ("text", "note text, or a whynot or substantial tag's text"),
        ("tag", "tag: side-quest or substantial (empty clears)"),
        ("reason", "whynot reason code"),
        ("at", "visit: the render time, YYYY-MM-DDTHH:MM:SSZ"),
        ("view", "include: the view"),
        ("groups", "include: comma-separated groups (empty: none)"),
        ("mode", "mode: the fleet Now's mode; whynot: the mode it was shown in"),
    ):
        ov_p.add_argument(f"--{name}", help=what)
    _paths(ov_p)
    install_p = sub.add_parser(
        "install",
        help="macOS: install the dashboard server as a LaunchAgent (full sync, then"
        " load it); --collector-only schedules only the fleet collector",
    )
    install_p.add_argument(
        "--collector-only",
        action="store_true",
        help="schedule only the fleet collector (launchd or systemd), for a machine"
        " that runs no server",
    )
    install_p.add_argument(
        "--dry-run",
        action="store_true",
        help="print the files and commands; write and run nothing",
    )
    install_p.add_argument(
        "--plugins-json",
        help="installed_plugins.json the launcher reads (default: Claude Code's)",
    )
    _paths(install_p)
    uninstall_p = sub.add_parser(
        "uninstall",
        help="boot the server agent out, remove plist and launcher (unless another"
        " agent runs it); keep data",
    )
    _paths(uninstall_p)
    status_p = sub.add_parser(
        "status", help="is the agent loaded, how old is the last sync, the URL"
    )
    _paths(status_p)
    shape = status_p.add_mutually_exclusive_group()
    shape.add_argument("--json", action="store_true", help="print JSON")
    shape.add_argument(
        "--doctor",
        action="store_true",
        help="one PASS/WARN line for /doctor; prints nothing when not installed",
    )
    now_p = sub.add_parser(
        "sync-now", help="ask the running server for a sync and wait for it"
    )
    _paths(now_p)
    now_p.add_argument(
        "--reconcile", action="store_true", help="a reconcile, not an incremental"
    )
    now_p.add_argument(
        "--wait", type=float, default=300.0, help="seconds to wait (default 300)"
    )
    url_p = sub.add_parser(
        "url", aliases=["open"], help="print the dashboard URL (alias: open)"
    )
    url_p.add_argument("--config", help="config path")
    return parser


def _paths(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--db", help="DB path (default: $TASK_DASHBOARD_DB or the state dir)"
    )
    p.add_argument(
        "--config",
        help="config path (default: $TASK_DASHBOARD_CONFIG or ~/.config/task-dashboard)",
    )


def cmd_ingest_token_add(args: argparse.Namespace) -> int:
    """Print a new token and its config digest; writes nothing."""
    if not config.HOST_RE.fullmatch(args.host):
        print(
            f"task-dashboard: {args.host!r} is not a plain host name", file=sys.stderr
        )
        return 2
    token = secrets.token_urlsafe(32)
    print(f"Ingest token for {args.host}. It is shown once and stored nowhere.")
    print(f"\n1. On {args.host}, put it in the collector's config:\n\n  {token}")
    print(
        "\n2. On the aggregator, add this under [ingest.machines] in"
        f" {config.config_path()} and restart the server:"
        f'\n\n  {args.host} = "{ingest.digest(token)}"'
    )
    return 0


def cmd_agent_token_add(args: argparse.Namespace) -> int:
    """Print a new agent token, the client's [remote] table and the server's
    digest line; writes nothing."""
    if not config.HOST_RE.fullmatch(args.host):
        print(
            f"task-dashboard: {args.host!r} is not a plain host name", file=sys.stderr
        )
        return 2
    token = secrets.token_urlsafe(32)
    url = args.url or "https://<this-server>:<port>/agent"
    print(f"Agent token for {args.host}. It is shown once and stored nowhere.")
    print(
        f"\n1. On {args.host}, add this to {config.DEFAULT_PATH} (mode 600):"
        f'\n\n  [remote]\n  url = "{url}"\n  token = "{token}"'
    )
    print(
        "\n2. On this server, add this under [agent.machines] in"
        f" {config.config_path()} and restart the server:"
        f'\n\n  {args.host} = "{ingest.digest(token)}"'
    )
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    """Exit 0 on success, 1 on an OS or SQLite error (an earlier file is kept)."""
    try:
        conn = db.connect(args.db)
        try:
            text = overlay.dumps(overlay.export(conn))
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        print(f"task-dashboard: export failed: {exc}", file=sys.stderr)
        return 1
    if not args.path:
        sys.stdout.write(text)
        return 0
    # Write beside the target and rename, so a failed write never truncates an
    # earlier backup of the one table set that cannot be rebuilt.
    dest = Path(args.path)
    tmp = dest.with_name(f".{dest.name}.tmp")
    try:
        tmp.write_text(text)
        os.replace(tmp, dest)
    except OSError as exc:
        with contextlib.suppress(OSError):  # best effort: the path may be bad too
            tmp.unlink(missing_ok=True)
        print(f"task-dashboard: cannot write {dest}: {exc}", file=sys.stderr)
        return 1
    print(f"exported overlay to {dest}", file=sys.stderr)
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    """Exit 0 on success, 1 when the file is refused (the overlay is unchanged)."""
    try:
        doc = json.loads(Path(args.path).read_text())
    except (OSError, ValueError, RecursionError) as exc:
        print(f"task-dashboard: cannot read {args.path}: {exc}", file=sys.stderr)
        return 1
    try:
        conn = db.connect(args.db)
    except (sqlite3.Error, OSError) as exc:
        print(
            f"task-dashboard: import failed, overlay unchanged: {exc}", file=sys.stderr
        )
        return 1
    try:
        counts = overlay.import_(conn, doc)
    except (overlay.OverlayError, sqlite3.Error) as exc:
        print(
            f"task-dashboard: import refused, overlay unchanged: {exc}", file=sys.stderr
        )
        return 1
    finally:
        conn.close()
    print("imported overlay: " + ", ".join(f"{t} {n}" for t, n in counts.items()))
    return 0


def cmd_collect(args: argparse.Namespace) -> int:
    """Exit 0 when everything was pushed, 1 when some waits, 2 on a config error."""
    try:
        cfg = config.load_collector(args.config)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    return collector.collect(cfg, home=Path.home(), now=datetime.now(timezone.utc))


def cmd_install_collector(args: argparse.Namespace) -> int:
    """`install --collector-only`: exit 0 installed, 1 failed, 2 refused."""
    try:
        cfg = config.load_collector(args.config)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    return collector_install.install(cfg, dry_run=args.dry_run)


def cmd_health(args: argparse.Namespace) -> int:
    """Exit 0, or 2 on a config error or a window that ends before it starts."""
    until = args.until or date.today()
    if until < args.since:
        print("task-dashboard: --until is before --since", file=sys.stderr)
        return 2
    try:
        cfg = config.load(args.config)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    start, end = health.date_window(args.since, until)
    conn = db.connect(args.db)
    try:
        result = health.compute(
            conn,
            cfg["health"]["targets"],
            start,
            end,
            fleet=sync.fleet_enabled(cfg),
        )
    finally:
        conn.close()
    for fid in result["unknown_targets"]:
        print(f"task-dashboard: health.targets.{fid} names no figure", file=sys.stderr)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        sys.stdout.write(health.text_table(result))
    return 0


def cmd_tune(args: argparse.Namespace) -> int:
    """Exit 0, or 2 on a config error or a window under one day. Never writes
    config: what it prints is for a human or a session to act on."""
    if args.days < 1:
        print("task-dashboard: --days must be at least 1", file=sys.stderr)
        return 2
    try:
        cfg = config.load(args.config)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    conn = db.connect(args.db)
    try:
        doc = whynot.tune(conn, cfg["score"], datetime.now(timezone.utc), args.days)
    finally:
        conn.close()
    if args.json:
        print(json.dumps(doc, indent=2))
    else:
        sys.stdout.write(whynot.text_report(doc))
    return 0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def cmd_view(args: argparse.Namespace) -> int:
    """Exit 0, or 2 on a config error, an unknown view or include group."""
    cfg_path, db_arg = _agent_paths(args)
    try:
        cfg = config.load(cfg_path)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    conn = db.connect(db_arg)
    try:
        inc = agent_view.resolve_include(conn, cfg, args.name, args.include)
        doc = agent_view.build(
            conn,
            cfg,
            args.name,
            _now(),
            inc,
            args.all,
            mode=args.mode,
            initiative=args.initiative,
            theme=args.theme,
            work=args.work,
        )
    except (agent_view.ViewError, include.IncludeError, fleet_now.ModeError) as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    sys.stdout.write(agent_view.dumps(doc) if args.json else agent_view.text(doc))
    return 0


def _query(args: argparse.Namespace, build: Any) -> int:
    """Run one agent_query read against the DB, read-only. Exit 0, 1 when the
    DB cannot be opened, 2 on a config error or a flag value it refuses."""
    cfg_path, db_arg = _agent_paths(args)
    try:
        cfg = config.load(cfg_path)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    try:
        conn = db.connect_read_only(db_arg)
    except (OSError, sqlite3.Error) as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 1
    try:
        out = build(conn, cfg, _now())
    except agent_query.AmbiguousRef as exc:
        # The matches go to stdout as JSON, so an agent can pick one.
        print(f"task-dashboard: {exc}", file=sys.stderr)
        sys.stdout.write(agent_query.dumps({
            "schema": agent_query.SCHEMA_VERSION, "ambiguous": exc.ref,
            "matches": exc.matches,
        }))  # fmt: skip
        return 2
    except agent_query.QueryError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    sys.stdout.write(out)
    return 0


def cmd_scopes(args: argparse.Namespace) -> int:
    def build(conn: sqlite3.Connection, cfg: dict, now: datetime) -> str:
        return agent_query.dumps(agent_query.scopes_doc(conn, cfg, now, args.query))

    return _query(args, build)


def cmd_items(args: argparse.Namespace) -> int:
    def build(conn: sqlite3.Connection, cfg: dict, now: datetime) -> str:
        doc = agent_query.items_doc(
            conn, cfg, now,
            scope=args.scope, kind=args.kind, state=args.state, only=args.only,
            fields=args.fields, limit=args.limit, offset=args.offset,
        )  # fmt: skip
        return agent_query.jsonl(doc) if args.jsonl else agent_query.dumps(doc)

    return _query(args, build)


def cmd_item(args: argparse.Namespace) -> int:
    def build(conn: sqlite3.Connection, cfg: dict, now: datetime) -> str:
        doc = agent_query.item_doc(conn, cfg, now, args.ref, args.sections)
        return agent_query.dumps(doc)

    return _query(args, build)


def cmd_brief(args: argparse.Namespace) -> int:
    def build(conn: sqlite3.Connection, cfg: dict, now: datetime) -> str:
        doc = brief.brief_doc(
            conn, cfg, now, scope=args.scope, mode=args.mode,
            minutes=args.minutes, sections=args.sections,
        )  # fmt: skip
        return agent_query.dumps(doc)

    return _query(args, build)


def cmd_plan(args: argparse.Namespace) -> int:
    """Exit 0, 1 when the DB cannot be opened or the file read, 2 on a config
    error or a plan, scope or value that is refused."""
    cfg_path, db_arg = _agent_paths(args)
    try:
        cfg = config.load(cfg_path)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    entries = None
    if args.plan_command == "set":
        try:
            text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text()
            entries = json.loads(text)
        except (OSError, ValueError, RecursionError) as exc:
            print(f"task-dashboard: cannot read {args.file}: {exc}", file=sys.stderr)
            return 1
    try:
        conn = db.connect(db_arg)
    except (OSError, sqlite3.Error) as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 1
    now = _now()
    try:
        if args.plan_command == "set":
            plan = plans.set_plan(
                conn, cfg, now, scope=args.scope, kind=args.kind, entries=entries,
                author=args.by, mode=args.mode, minutes=args.minutes,
            )  # fmt: skip
            doc = {"schema": plans.SCHEMA_VERSION, "plans": [plan]}
        elif args.plan_command == "show":
            doc = plans.show(conn, cfg, now, args.scope, args.kind)
        elif args.plan_command == "outcomes":
            doc = {
                "schema": plans.SCHEMA_VERSION,
                "outcomes": plan_ticks.outcomes(conn, args.scope),
            }
        else:
            gone = plans.clear(conn, cfg, now, args.scope, args.kind)
            doc = {"schema": plans.SCHEMA_VERSION, "cleared": gone}
    except (agent_query.QueryError, overlay.OverlayError) as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    sys.stdout.write(plans.dumps(doc))
    return 0


def cmd_refresh(args: argparse.Namespace) -> int:
    """Exit 0 refreshed (updated or removed), 1 GitHub or the DB failed, 2 a
    config error or a ref this instance does not refresh."""
    cfg_path, db_arg = _agent_paths(args)
    try:
        cfg = config.load(cfg_path)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    conn = db.connect(db_arg)
    try:
        now = _now()
        try:
            result = refresh.refresh(conn, cfg, args.ref, now, github_gh.run)
        except refresh.RefreshError as exc:
            print(f"task-dashboard: {exc}", file=sys.stderr)
            return 2
        except github_gh.AuthError as exc:
            print(f"task-dashboard: {exc} (fix: run `gh auth login`)", file=sys.stderr)
            return 1
        except (github_gh.GhError, sqlite3.Error) as exc:
            print(
                f"task-dashboard: refresh failed, mirror unchanged: {exc}",
                file=sys.stderr,
            )
            return 1
        try:
            doc = refresh_doc(conn, cfg, result, now) if args.json else None
        except sqlite3.Error as exc:
            # The refresh committed; only reading it back failed.
            print(
                f"task-dashboard: refreshed ({result.line()}), but reading it"
                f" back failed: {exc}",
                file=sys.stderr,
            )
            return 1
    finally:
        conn.close()
    if doc is not None:
        sys.stdout.write(agent_view.dumps(doc))
    else:
        print(result.line())
    return 0


def refresh_doc(
    conn: sqlite3.Connection, cfg: dict, result: "refresh.Result", now: datetime
) -> dict:
    """The outcome, then the item as each view's `view --json` lists it.

    `views` maps each view to the item's entries there (one per lane it is
    in), under that view's remembered or configured include filter; a view
    that does not list it is left out, so a removed item has none.
    """
    keys = set(refresh._urls(result.repo, result.number)) | {result.url}
    found: dict = {}
    for view in agent_view.available(cfg):
        inc = agent_view.resolve_include(conn, cfg, view, None)
        lanes = agent_view.build(conn, cfg, view, now, inc)["lanes"]
        items = [
            i
            for lane in lanes
            for i in lane["items"]
            if i["source"] == "github" and i["key"] in keys
        ]
        if items:
            found[view] = items
    return {"schema": agent_view.SCHEMA_VERSION, **result.as_dict(), "views": found}


def cmd_overlay(args: argparse.Namespace) -> int:
    """Exit 0 written, 1 refused (the overlay is unchanged), 2 a config error.

    The same write the page's POST runs, through the same validation, minus
    the page token: whoever runs this already owns the DB file.
    """
    cfg_path, db_arg = _agent_paths(args)
    form: dict[str, list[str]] = {}
    if args.source is not None:
        form["source"] = [args.source]
    if args.key:
        form["key"] = list(args.key)
    for name in ("until", "text", "tag", "reason", "at", "view", "mode"):
        value = getattr(args, name)
        if value is not None:
            form[name] = [value]
    if args.groups is not None:
        form["include"] = [args.groups]
    cfg: dict = {}
    if args.action == "whynot":
        # Only a "why not now" answer reads the config: for Now's ranking.
        try:
            cfg = config.load(cfg_path)
        except config.ConfigError as exc:
            print(f"task-dashboard: {exc}", file=sys.stderr)
            return 2
    conn = db.connect(db_arg)
    try:
        server.write_overlay(conn, cfg, args.action, form, _now())
    except overlay.OverlayError as exc:
        print(f"task-dashboard: overlay refused: {exc}", file=sys.stderr)
        return 1
    except sqlite3.Error as exc:
        print(f"task-dashboard: overlay {args.action} failed: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(f"overlay {args.action}: done")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    """Run until interrupted; exit 2 on a config error."""
    try:
        cfg = config.load(args.config)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    port = args.port if args.port is not None else cfg["server"]["port"]
    server.serve(
        cfg,
        db.db_path(args.db),
        port,
        config_path=config.config_path(args.config).resolve(),
        build_parser=build_parser,
    )
    return 0


def _remote(args: argparse.Namespace) -> "dict[str, Any] | None":
    """The `[remote]` table when this command should run on another machine.

    Only the agent commands forward, and only when no `--db` names a local DB
    and the caller is not a child the server itself started.
    """
    if args.command not in agent_remote.COMMANDS:
        return None
    if getattr(args, "db", None) is not None or os.environ.get(
        agent_remote.NO_REMOTE_ENV
    ):
        return None
    cfg_path, _ = _agent_paths(args)
    return config.load_remote(cfg_path)


def cmd_remote(
    remote: "dict[str, Any]", args: argparse.Namespace, argv: "list[str]"
) -> int:
    """Exit with the remote command's own exit, 1 when it could not run there."""
    try:
        extra, stdin = agent_remote.plan_file_stdin(args)
    except OSError as exc:
        print(f"task-dashboard: cannot read {args.file}: {exc}", file=sys.stderr)
        return 1
    # --config chose which [remote] to use; it is this machine's path, never
    # the server's, so it does not travel.
    sent = _drop_flag(argv, "--config")
    return agent_remote.forward(remote, sent + extra, stdin)


def _drop_flag(argv: "list[str]", flag: str) -> "list[str]":
    """argv without `flag VALUE` or `flag=VALUE`."""
    out: list[str] = []
    skip = False
    for a in argv:
        if skip:
            skip = False
        elif a == flag:
            skip = True
        elif not a.startswith(flag + "="):
            out.append(a)
    return out


def cmd_sync(args: argparse.Namespace) -> int:
    """Exit 0 on ok, 1 on failed, 3 on auth_failed, 2 on a config error.

    With `github.scope = "owner"`, the GitHub fleet step runs after the Jira sync as
    its own sync_runs row, and a failure of either run makes the exit nonzero
    — unless --fleet-warns, which install's warm-up sync passes: then only the
    Jira run decides the exit, and a failed fleet step prints a warning.
    """
    try:
        cfg = config.load(args.config)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    conn = db.connect(args.db)
    try:
        jira_row, *fleet = sync.run_all(
            args.mode, cfg, conn, datetime.now(timezone.utc)
        )
    finally:
        conn.close()
    code = _report_sync(jira_row)
    for row in fleet:
        # Printed whatever the Jira outcome; the Jira run's code wins a tie.
        fleet_code = _report_sync(row, "PR lookup failed")
        if args.fleet_warns:
            if fleet_code:
                print(
                    f"WARNING: the GitHub fleet step ended {row['outcome']};"
                    " not counted (--fleet-warns)",
                    file=sys.stderr,
                )
            continue
        code = code or fleet_code
    return code


def _report_sync(row: dict, pr_failed: str = "CI lookup failed") -> int:
    """Print one sync_runs row; exit 0 on ok or throttled, 1 on failed, 3 on
    auth_failed."""
    print(
        f"sync {row['kind']}: {row['outcome']} "
        f"({row['started_at']} -> {row['finished_at']}) {row['counts'] or '{}'}"
    )
    failed = json.loads(row["failed_keys"] or "[]")
    views = [k for k in failed if not sync._is_pr_url(k)]
    ci = [k for k in failed if sync._is_pr_url(k)]
    if views:
        print(f"view failed twice, logged: {', '.join(views)}", file=sys.stderr)
    if ci:
        print(f"{pr_failed}, logged: {', '.join(ci)}", file=sys.stderr)
    if row["error"]:
        print(row["error"], file=sys.stderr)
    if row["outcome"] in sync.SUCCESS_OUTCOMES:
        return 0
    return 3 if row["outcome"] == "auth_failed" else 1


def _overrides(args: argparse.Namespace) -> dict[str, str]:
    """TASK_DASHBOARD_* paths for the agent: flag, then env, then the installed plist.

    The plist is last so a reinstall without the flags keeps what the first
    install was given, and so every other command reads the agent's own paths.
    """
    baked = server_install.installed_paths(Path.home())
    out = {}
    for var, flag in (
        (config.ENV_VAR, getattr(args, "config", None)),
        (db.ENV_VAR, getattr(args, "db", None)),
        ("TASK_DASHBOARD_PLUGINS_JSON", getattr(args, "plugins_json", None)),
    ):
        value = flag or os.environ.get(var)
        if value:
            out[var] = str(Path(value).expanduser().resolve())
        elif var in baked:
            out[var] = baked[var]
    return out


def _agent_paths(args: argparse.Namespace) -> "tuple[str | None, str | None]":
    """(config, DB) as the installed agent sees them, for the post-install commands."""
    paths = _overrides(args)
    return paths.get(config.ENV_VAR), paths.get(db.ENV_VAR)


def _not_macos(verb: str) -> bool:
    if sys.platform == "darwin":
        return False
    print(
        f"task-dashboard: {verb} manages a macOS LaunchAgent; elsewhere run"
        " `dashboard.py serve` under your own supervisor",
        file=sys.stderr,
    )
    return True


def cmd_install(args: argparse.Namespace) -> int:
    """Exit 0 installed, 1 a command failed, 2 refused before writing anything.

    Plain `install` sets up the server's LaunchAgent; `--collector-only` hands
    over to the collector's install, which also covers systemd.
    """
    if args.collector_only:
        ignored = [
            f
            for f, v in (("--db", args.db), ("--plugins-json", args.plugins_json))
            if v
        ]
        if ignored:
            print(
                f"task-dashboard install: {' and '.join(ignored)} apply only to the"
                " server install, not --collector-only",
                file=sys.stderr,
            )
            return 2
        return cmd_install_collector(args)
    if _not_macos("install"):
        return 2
    try:
        # The same config the plist will name: flag, env, then a prior install's.
        cfg = config.load(_agent_paths(args)[0])
        p = server_install.plan(
            cfg,
            home=Path.home(),
            tools=server_install.resolve_tools(cfg),
            uid=os.getuid(),
            overrides=_overrides(args),
        )
    except (config.ConfigError, server_install.InstallError) as exc:
        print(f"task-dashboard install: {exc}", file=sys.stderr)
        return 2
    if args.dry_run:
        print(server_install.describe(p))
        return 0
    return server_install.execute(p)


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Exit 0 removed, 1 the agent could not be booted out, 2 not macOS."""
    if _not_macos("uninstall"):
        return 2
    cfg_path, db_arg = _agent_paths(args)
    return server_install.uninstall(
        home=Path.home(),
        uid=os.getuid(),
        db_file=db.db_path(db_arg),
        config_file=config.config_path(cfg_path),
    )


def cmd_status(args: argparse.Namespace) -> int:
    """Exit 0 healthy, 1 a problem, 3 not installed (no plist)."""
    cfg, error = None, ""
    cfg_path, db_arg = _agent_paths(args)
    try:
        cfg = config.load(cfg_path)
    except config.ConfigError as exc:
        error = str(exc)
    st = server_install.status(
        home=Path.home(),
        uid=os.getuid(),
        cfg=cfg,
        config_error=error,
        db_file=db.db_path(db_arg),
        now=datetime.now(timezone.utc),
    )
    if args.json:
        print(json.dumps(st.as_dict(), indent=2))
    elif args.doctor:
        if st.installed:
            print(server_install.doctor_line(st))
    else:
        print(server_install.render_status(st))
    if not st.installed:
        return 3
    return 0 if st.healthy() else 1


def cmd_sync_now(args: argparse.Namespace) -> int:
    """Exit 0 ok, 1 failed or unreachable, 2 config error, 3 still running."""
    cfg_path, db_arg = _agent_paths(args)
    try:
        cfg = config.load(cfg_path)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    return server_install.sync_now(
        port=cfg["server"]["port"],
        db_file=db.db_path(db_arg),
        mode="reconcile" if args.reconcile else "incremental",
        wait_s=args.wait,
    )


def cmd_url(args: argparse.Namespace) -> int:
    cfg_path, _ = _agent_paths(args)
    try:
        cfg = config.load(cfg_path)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    print(server_install.link(cfg))
    return 0


def main(argv: "list[str] | None" = None) -> int:
    parser = build_parser()
    raw = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(raw)
    try:
        remote = _remote(args)
    except config.ConfigError as exc:
        print(f"task-dashboard: {exc}", file=sys.stderr)
        return 2
    if remote is not None:
        return cmd_remote(remote, args, raw)
    if args.command == "init-db":
        conn = db.connect(args.db)
        conn.close()
        print(db.db_path(args.db))
        return 0
    if args.command == "sync":
        return cmd_sync(args)
    if args.command == "serve":
        return cmd_serve(args)
    if args.command == "ingest-token":
        return cmd_ingest_token_add(args)
    if args.command == "agent-token":
        return cmd_agent_token_add(args)
    if args.command == "export":
        return cmd_export(args)
    if args.command == "import":
        return cmd_import(args)
    if args.command == "collect":
        return cmd_collect(args)
    if args.command == "install":
        return cmd_install(args)
    if args.command == "uninstall":
        return cmd_uninstall(args)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "sync-now":
        return cmd_sync_now(args)
    if args.command in ("url", "open"):
        return cmd_url(args)
    if args.command == "health":
        return cmd_health(args)
    if args.command == "tune":
        return cmd_tune(args)
    if args.command == "view":
        return cmd_view(args)
    if args.command == "scopes":
        return cmd_scopes(args)
    if args.command == "items":
        return cmd_items(args)
    if args.command == "item":
        return cmd_item(args)
    if args.command == "brief":
        return cmd_brief(args)
    if args.command == "overlay":
        return cmd_overlay(args)
    if args.command == "plan":
        return cmd_plan(args)
    if args.command == "refresh":
        return cmd_refresh(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
