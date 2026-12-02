"""Load and validate ~/.config/task-dashboard/config.toml.

The dashboard is per-user, not per-repo, and a launchd agent has no repo working
directory, so the daemon reads exactly one file and only ever reads it (Claude
seeds it at install time; the daemon never writes TOML). tomllib is 3.11+, which
is the reason the whole program carries a 3.11 floor.

Defaults live here rather than in the file so a sparse config is valid: a user
who sets one score weight keeps the other five. Required keys are the ones with
no sane default, the per-site Jira custom-field ids and the board ids, because
Jira cannot list them. Failing with the dotted key name beats a KeyError three
frames into a sync. `jira.enabled = false` waives all of them, for an instance
with no Jira at all.
"""

import copy
import os
import re
import tomllib
import urllib.parse
from pathlib import Path
from typing import Any

import include
import score

ENV_VAR = "TASK_DASHBOARD_CONFIG"
DEFAULT_PATH = Path("~/.config/task-dashboard/config.toml")
GITHUB_SCOPES = ("owner", "me")
JIRA_BACKENDS = ("auto", "acli", "twg")

DEFAULTS: dict[str, Any] = {
    # `me` is my Jira display name, which the mirror stores people by. Empty
    # means "not set": the views then treat every in-scope issue as mine.
    # enabled: false runs the instance with no Jira: no Jira call, no required
    # jira.* key, and no Epics or Board tab (nor the Waiting tabs off a fleet
    # instance).
    # backend: "auto" reads Jira through twg when `twg whoami` succeeds and
    # through acli otherwise; "acli" or "twg" pins one. acli_path and twg_path
    # name the binaries.
    "jira": {
        "enabled": True,
        "blocked_statuses": [],
        "backend": "auto",
        "acli_path": "acli",
        "twg_path": "twg",
        "me": "",
    },
    # design_repos: `owner/name` repos whose dev_docs/designs/ the fleet view
    # reads for `status: proposed` (github_fleet.py). Empty reads none.
    # scope: how wide github_fleet's fetch reads. "owner" is every open issue
    # and others' PRs on the `orgs` repos, and runs the fetch in every sync
    # (sync.fleet_enabled); "me" is only what involves me (github_fleet's
    # module docstring). "me" by default, so an unset key never mirrors a
    # whole work org. `enabled = false` turns GitHub off whatever it says.
    # min_remaining: when a fleet sync's searches report fewer points than
    # this left in the user's hourly GraphQL budget (5,000, shared with every
    # token and app acting as the user), it skips its per-PR reads and records
    # the run `throttled`. 0 never throttles.
    "github": {
        "enabled": True,
        "orgs": [],
        "design_repos": [],
        "scope": "me",
        "min_remaining": 1000,
    },
    "sync": {
        "interval_minutes": 5,
        "reconcile_minutes": 60,
        "done_window_days": 14,
        "view_concurrency": 8,
    },
    # hostname: the name the dashboard's link uses. A *.localhost name always
    # resolves to loopback and can never be registered, so letting it through
    # the Host check keeps the DNS-rebinding guarantee.
    "server": {
        "port": 8765,
        "hostname": "workstreams.localhost",
        "extra_allowed_hosts": [],
    },
    # Host name -> "sha256:<hex>" of that machine's ingest token. Empty means
    # the server has no /ingest route at all (the work-laptop instance).
    "ingest": {"machines": {}},
    # Host name -> "sha256:<hex>" of that machine's agent token, for
    # `POST /agent` (agent_remote.py): the agent commands run here on another
    # machine's behalf. Empty means no /agent route.
    "agent": {"machines": {}},
    # Figure id -> "observed" or a comparison such as "<= 5", for the fleet
    # view's Health panel (health.py holds the figure ids, and the default for
    # any id left out).
    "health": {"targets": {}},
    # The cloud session list (claude_remote.py), an optional inventory source
    # for the fleet view that runs `claude -p` once per sync. Off by default:
    # it relies on a request Claude Code marks internal.
    "claude_remote": {"enabled": False, "claude_path": "claude", "timeout_seconds": 45},
    # Linear, read with the GraphQL API (linear_api.py): projects as
    # workstreams on a fleet instance, and on every instance the projects'
    # teams' open backlog, of which Now ranks my assigned issues
    # (linear_issues.py). Off by default. The key is never set
    # here: linear_api.resolve_key says where it is read from. `me` is the
    # email whose assigned issues Now ranks; empty means the key's own user,
    # which is wrong when the key was made on a different account from the
    # one the issues are assigned to.
    "linear": {"enabled": False, "timeout_seconds": 30, "me": ""},
    # The Workstreams tab (workstreams.py): an in-progress or planned
    # workstream with no member activity for this many days is Stalled.
    "workstreams": {"stalled_days": 14},
    # `items`' size estimate (agent_query.py): a size bucket -> minutes. The
    # buckets are bot_pr, docs_pr, small_pr, large_pr, deep_doc and `est:N`;
    # deep_doc (a research, design or plan doc) has no default on purpose:
    # deep work has no honest minutes estimate, so it lists unsized. These are
    # guesses for the owner to tune, not a measurement; a bucket with no entry
    # has no estimate, and an unsized item is never treated as small.
    "size": {
        "minutes": {
            "bot_pr": 5,
            "docs_pr": 10,
            "small_pr": 15,
            "est:1": 20,
            "est:2": 45,
        }
    },
    # The Initiatives overview (epic_graph_view.py) groups initiatives by Jira
    # space: `spaces` lists the project keys shown first, in order, and every
    # other space follows under "Other spaces". `space_names` labels a key's
    # heading; the mirror holds no space names, so an unlabelled key shows
    # bare.
    "initiatives": {"spaces": [], "space_names": {}},
    # View name -> {"include": [group, ...]}: what a view shows when neither its
    # URL nor a remembered switch choice says (include.py has the names).
    "views": {},
    "score": {
        # Now's terms (score.TERMS), each added to an item's category weight
        # below. `priority` is per level, a GitHub prio: label and a Jira
        # priority on one scale (prio:0 and Jira's highest are 4); `age` is
        # per week waiting (capped at score.AGE_CAP_WEEKS); deadline,
        # unblocks and stuck are a Jira ticket's (score.score). They are small
        # beside the categories, so they order items within one.
        "terms": {
            "priority": 0.2,
            "deadline": 0.13,
            "unblocks": 0.13,
            "stuck": 0.07,
            "age": 0.1,
        },
        # Days in a status category before the Stuck term starts counting.
        # Stale uses the `indeterminate` one. v1 measures time in category, not
        # in status: acli cannot read the changelog (dev_docs/task-dashboard.md,
        # "Jira: the two-step acli fetch").
        "stuck_days": {"new": 14, "indeterminate": 5},
        # Now's categories (score.fleet_score), one weight each, highest
        # first. Now's Ship tiers (fleet_now.TIERS) come first; these order
        # within a tier.
        "categories": {
            "quick_win": 10,
            "own_approved": 9,
            "asked": 8,
            "close_out": 7,
            "review_queue": 6,
            "started": 5,
            "others_pr": 4,
            "human_issue": 3,
            "own_ci_failing": 2,
            "ready": 1.5,
            "own_pr": 1,
        },
    },
}

# A retired [score.<old>] table -> the one that replaced it.
RENAMED_SCORE_TABLES = {"fleet": "categories", "weights": "terms"}

REQUIRED_KEYS = (
    "jira.site",
    "jira.board_ids",
    "jira.fields.sprint",
    "jira.fields.flagged",
)


# A snapshot's `host` is the machine's short host name, and it ends up in a row
# source (`machine:<host>`), so it is held to a plain label.
HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
# A Health panel target other than "observed": a comparison and a number.
HEALTH_TARGET_RE = re.compile(r"\s*(<=|>=|<|>)\s*(-?\d+(?:\.\d+)?)\s*")


class ConfigError(ValueError):
    """The config file is missing, unparseable, or lacks a required key."""


def config_path(path: "str | os.PathLike[str] | None" = None) -> Path:
    """Argument, else $TASK_DASHBOARD_CONFIG, else the default location."""
    chosen = path if path is not None else os.environ.get(ENV_VAR) or DEFAULT_PATH
    return Path(chosen).expanduser()


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """`override` over `base`, recursing into tables; neither input is mutated."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _lookup(cfg: dict[str, Any], dotted: str) -> Any:
    node: Any = cfg
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ConfigError(f"missing required config key: {dotted}")
        node = node[part]
    return node


def load(path: "str | os.PathLike[str] | None" = None) -> dict[str, Any]:
    """Read, default-fill and validate the config; returns a plain dict."""
    p = config_path(path)
    try:
        with open(p, "rb") as fh:
            user = tomllib.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {p}") from None
    except OSError as exc:  # a directory, unreadable, ...: after the clause above
        raise ConfigError(f"cannot read {p}: {exc}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {p}: {exc}") from None
    cfg = deep_merge(DEFAULTS, user)
    if not isinstance(cfg["jira"], dict):
        raise ConfigError("jira must be a table")
    if not isinstance(cfg["jira"]["enabled"], bool):
        raise ConfigError("jira.enabled must be true or false")
    if cfg["jira"]["enabled"]:
        _validate_jira(cfg)
    else:
        # The sync never reads these with Jira off, but the Board page, still
        # reachable by URL, indexes jira.site, so each holds an empty value.
        cfg["jira"].setdefault("site", "")
        cfg["jira"].setdefault("board_ids", [])
        cfg["jira"].setdefault("fields", {})
    if "fleet" in cfg["github"]:
        # Refused, not aliased: it set two things that are now separate.
        raise ConfigError(
            'github.fleet is retired: set github.scope = "owner" for the wider'
            " GitHub read, and ingest.machines to collect from other hosts"
        )
    for old, new in RENAMED_SCORE_TABLES.items():
        if old in cfg["score"]:
            # Refused, not aliased, as github.fleet is.
            raise ConfigError(f"score.{old} is renamed: use [score.{new}]")
    if "epic_graph" in cfg:
        # Refused, not aliased, as github.fleet is.
        raise ConfigError("epic_graph is renamed: use [initiatives]")
    if not isinstance(cfg["initiatives"], dict):
        raise ConfigError("initiatives must be a table")
    spaces = cfg["initiatives"]["spaces"]
    if not isinstance(spaces, list) or not all(isinstance(s, str) for s in spaces):
        raise ConfigError("initiatives.spaces must be a list of Jira project keys")
    names = cfg["initiatives"]["space_names"]
    if not isinstance(names, dict) or not all(
        isinstance(v, str) for v in names.values()
    ):
        raise ConfigError("initiatives.space_names must be a table of key = name")
    if cfg["github"]["scope"] not in GITHUB_SCOPES:
        raise ConfigError('github.scope must be "owner" or "me"')
    floor = cfg["github"]["min_remaining"]
    if not isinstance(floor, int) or isinstance(floor, bool) or floor < 0:
        raise ConfigError("github.min_remaining must be a whole number, 0 or more")
    port = cfg["server"]["port"]
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        raise ConfigError("server.port must be an integer port (1-65535)")
    hostname = cfg["server"]["hostname"]
    if not isinstance(hostname, str) or not _valid_local_name(hostname):
        raise ConfigError(
            'server.hostname must be "localhost" or a name ending in ".localhost"'
        )
    cr = cfg["claude_remote"]
    if not isinstance(cr, dict) or not isinstance(cr.get("enabled"), bool):
        raise ConfigError("claude_remote.enabled must be true or false")
    _non_empty_str(cfg, "claude_remote.claude_path")
    t = cr["timeout_seconds"]
    if not isinstance(t, (int, float)) or isinstance(t, bool) or t <= 0:
        raise ConfigError("claude_remote.timeout_seconds must be a positive number")
    lin = cfg["linear"]
    if not isinstance(lin, dict) or not isinstance(lin.get("enabled"), bool):
        raise ConfigError("linear.enabled must be true or false")
    allowed = {"enabled", "timeout_seconds", "me"}
    if set(lin) - allowed:
        # Refused rather than ignored: a key pasted here would sit in a file
        # the daemon reads and backups copy. linear_api says where it goes.
        extra = ", ".join(sorted(set(lin) - allowed))
        raise ConfigError(
            f"linear holds only enabled, timeout_seconds and me, not {extra};"
            " the API key goes in ~/.config/workflow-skills/linear_api_key"
            " (mode 600) or $LINEAR_API_KEY, never in config"
        )
    t = lin["timeout_seconds"]
    if not isinstance(t, (int, float)) or isinstance(t, bool) or t <= 0:
        raise ConfigError("linear.timeout_seconds must be a positive number")
    if not isinstance(lin.get("me"), str):
        raise ConfigError("linear.me must be a string: an email, or empty")
    if lin["me"] and not lin["me"].strip():
        # Stripped to empty, it would read the key's own account's issues.
        raise ConfigError("linear.me must be an email, or empty, not blank")
    ws = cfg["workstreams"]
    days = ws.get("stalled_days") if isinstance(ws, dict) else None
    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        raise ConfigError("workstreams.stalled_days must be a positive integer")
    for table, tool in (("ingest", "ingest-token"), ("agent", "agent-token")):
        _validate_machines(cfg, table, tool)
    # The value's shape only: the figure ids live in health.py, which this
    # module does not import, and its unknown_targets() names an unknown one.
    targets = cfg["health"]["targets"]
    if not isinstance(targets, dict):
        raise ConfigError("health.targets must be a table")
    for fid, target in targets.items():
        if target != "observed" and not (
            isinstance(target, str) and HEALTH_TARGET_RE.fullmatch(target)
        ):
            raise ConfigError(
                f'health.targets.{fid} must be "observed" or a comparison like "<= 5"'
            )
    _validate_weights(cfg["score"]["categories"], "categories", score.FLEET_CATEGORIES)
    _validate_weights(cfg["score"]["terms"], "terms", score.TERMS)
    _validate_size_minutes(cfg["size"])
    problem = include.validate_config(cfg["views"])
    if problem is not None:
        raise ConfigError(problem)
    return cfg


def _validate_weights(weights: Any, table: str, names: tuple[str, ...]) -> None:
    """Each `[score.<table>]` key is one of `names` and holds a number.

    A misspelt key would otherwise leave its default in force with no sign.
    """
    if not isinstance(weights, dict):
        raise ConfigError(f"score.{table} must be a table of name = weight")
    for name, value in weights.items():
        if name not in names:
            raise ConfigError(f"score.{table}.{name} is not one of {', '.join(names)}")
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ConfigError(f"score.{table}.{name} must be a number")


SIZE_BUCKETS = ("bot_pr", "docs_pr", "small_pr", "large_pr", "deep_doc")
_EST_BUCKET = re.compile(r"est:[1-9][0-9]*")


def _validate_size_minutes(size: Any) -> None:
    """`[size.minutes]` maps a size bucket to a positive number of minutes."""
    minutes = size.get("minutes") if isinstance(size, dict) else None
    if not isinstance(minutes, dict):
        raise ConfigError("size.minutes must be a table of bucket = minutes")
    for name, value in minutes.items():
        if name not in SIZE_BUCKETS and not _EST_BUCKET.fullmatch(name):
            raise ConfigError(
                f"size.minutes.{name} is not a bucket: one of"
                f" {', '.join(SIZE_BUCKETS)}, or est:N"
            )
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
            raise ConfigError(f"size.minutes.{name} must be a positive number")


def _validate_jira(cfg: dict[str, Any]) -> None:
    for dotted in REQUIRED_KEYS:
        _lookup(cfg, dotted)
    for dotted in ("jira.site", "jira.fields.sprint", "jira.fields.flagged"):
        _non_empty_str(cfg, dotted)
    backend = cfg["jira"]["backend"]
    if not isinstance(backend, str) or backend not in JIRA_BACKENDS:
        raise ConfigError(f"jira.backend must be one of {', '.join(JIRA_BACKENDS)}")
    if backend in ("auto", "acli"):
        _non_empty_str(cfg, "jira.acli_path")
    if backend in ("auto", "twg"):
        _non_empty_str(cfg, "jira.twg_path")
    # An empty list is valid and means "no sprint scope": the assigned and
    # reported/watched scopes still work for someone who is on no board.
    ids = cfg["jira"]["board_ids"]
    if not isinstance(ids, list) or not all(
        isinstance(i, int) and not isinstance(i, bool) for i in ids
    ):
        raise ConfigError("jira.board_ids must be a list of integer board ids")


def _validate_machines(cfg: dict[str, Any], table: str, tool: str) -> None:
    """`[<table>.machines]`: plain host names, each with its own token digest."""
    if not isinstance(cfg[table], dict):
        raise ConfigError(f"{table} must be a table")
    machines = cfg[table]["machines"]
    if not isinstance(machines, dict):
        raise ConfigError(f"{table}.machines must be a table of host = token digest")
    # One token per machine: the server maps a token to the machine it belongs
    # to, so a shared digest would let only one of them ever authenticate.
    seen: dict[str, str] = {}
    for host, digest in machines.items():
        if not HOST_RE.fullmatch(host):
            raise ConfigError(f"{table}.machines: {host!r} is not a plain host name")
        if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
            raise ConfigError(
                f'{table}.machines.{host} must be the "sha256:<hex>" value'
                f" that `dashboard.py {tool} add` prints"
            )
        if digest in seen:
            raise ConfigError(
                f"{table}.machines.{host} has the same token digest as"
                f" {table}.machines.{seen[digest]}; give each machine its own token"
            )
        seen[digest] = host


# The collector's table. A collector-only machine (lindev) has no Jira at all,
# so load_collector() reads this table alone and never asks for jira.*.
COLLECTOR_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "ingest_url": "",
    "token": "",
    "host": "",
    "spool_max": 50,
    "retention_days": 30,
}
INGEST_URL_RE = re.compile(r"https?://[^/\s]+/\S*")


def load_collector(path: "str | os.PathLike[str] | None" = None) -> dict[str, Any]:
    """The validated `[collector]` table, plus `config_path`.

    The table holds this machine's ingest token, which is the reason for the
    mode check: a config that group or others can read is refused rather than
    used, with the chmod that fixes it. The token is read from this file only,
    so it never sits in a process's argv or in a unit file.
    """
    p = config_path(path)
    try:
        st = p.stat()
        with open(p, "rb") as fh:
            user = tomllib.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {p}") from None
    except OSError as exc:
        raise ConfigError(f"cannot read {p}: {exc}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {p}: {exc}") from None
    table = user.get("collector")
    if not isinstance(table, dict):
        raise ConfigError(f"{p} has no [collector] table")
    if st.st_mode & 0o077:
        raise ConfigError(
            f"{p} holds the collector's ingest token but is mode"
            f" {st.st_mode & 0o777:o}; run: chmod 600 {p}"
        )
    cfg = deep_merge(COLLECTOR_DEFAULTS, table)
    if not isinstance(cfg["enabled"], bool):
        raise ConfigError("collector.enabled must be true or false")
    # A disabled collector sends nothing, so it needs no URL or token:
    # `enabled = false` alone is a valid way to switch a machine off.
    url = cfg["ingest_url"]
    if cfg["enabled"] and (not isinstance(url, str) or not _valid_url(url)):
        raise ConfigError(
            "collector.ingest_url must be an http(s) URL with the ingest path,"
            " e.g. http://127.0.0.1:8765/ingest"
        )
    token = cfg["token"]
    if cfg["enabled"] and (
        not isinstance(token, str) or not token or token != token.strip()
    ):
        raise ConfigError(
            "collector.token must be the token `dashboard.py ingest-token add"
            " <host>` printed for this machine"
        )
    host = cfg["host"]
    if not isinstance(host, str) or (host and not HOST_RE.fullmatch(host)):
        raise ConfigError("collector.host must be a plain host name, or unset")
    n = cfg["spool_max"]
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise ConfigError("collector.spool_max must be a positive integer")
    days = cfg["retention_days"]
    if not isinstance(days, int) or isinstance(days, bool) or days < 1:
        raise ConfigError("collector.retention_days must be a positive integer")
    cfg["config_path"] = p
    return cfg


def load_remote(
    path: "str | os.PathLike[str] | None" = None,
) -> "dict[str, Any] | None":
    """The validated `[remote]` table, or None when the config has none.

    `url` is the aggregator's `/agent` endpoint and `token` this machine's
    agent token (agent_remote.py). A missing config file is None, not an
    error: most machines run the agent commands against their own DB. The
    file must be mode 0600 for the same reason load_collector's must.
    """
    p = config_path(path)
    try:
        st = p.stat()
        with open(p, "rb") as fh:
            user = tomllib.load(fh)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ConfigError(f"cannot read {p}: {exc}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {p}: {exc}") from None
    table = user.get("remote")
    if table is None:
        return None
    if not isinstance(table, dict) or set(table) != {"url", "token"}:
        raise ConfigError("remote must be a table holding exactly url and token")
    if st.st_mode & 0o077:
        raise ConfigError(
            f"{p} holds the remote agent token but is mode"
            f" {st.st_mode & 0o777:o}; run: chmod 600 {p}"
        )
    url, token = table["url"], table["token"]
    if not isinstance(url, str) or not _valid_url(url):
        raise ConfigError(
            "remote.url must be an http(s) URL with the agent path,"
            " e.g. https://mini.example.ts.net:8765/agent"
        )
    if not isinstance(token, str) or not token or token != token.strip():
        raise ConfigError(
            "remote.token must be the token `dashboard.py agent-token add <host>`"
            " printed on the server for this machine"
        )
    return {"url": url, "token": token, "config_path": p}


def _valid_local_name(name: str) -> bool:
    labels = name.lower().split(".")
    if labels[-1] != "localhost":
        return False
    return all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", x) for x in labels)


def _valid_url(url: str) -> bool:
    """An http(s) URL with a host, a path and a port urllib can parse."""
    if not INGEST_URL_RE.fullmatch(url):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError on a bad port
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def _non_empty_str(cfg: dict[str, Any], dotted: str) -> None:
    value = _lookup(cfg, dotted)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"config key {dotted} must be a non-empty string")
