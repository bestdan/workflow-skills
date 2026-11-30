"""Jira reads through `twg`, Atlassian's work-graph CLI.

Unlike acli, one `twg jira workitem query` returns every requested field for
every match, links, parent and custom fields included. There is no per-key
`view` fan-out and no serial retry: a sync is a handful of paged queries.

Every call goes through `run_twg`, the one place a subprocess is started. Each
public function takes it as `runner=`, so tests pass a fake instead. Failures
reuse `jira_acli`'s `AcliError` and `AuthError`, so the sync's handling of them
is unchanged.

twg puts each issue's fields on the issue itself; `to_view_shape` restores the
`{"key", "fields"}` shape `jira_acli.parse_issue` reads, so `raw_json` keeps the
shape `views.epic_name` expects.
"""

import json
import subprocess
from typing import Any

import jira_acli
from jira_acli import AcliError, AuthError, Result, Runner

DEFAULT_TIMEOUT = jira_acli.DEFAULT_TIMEOUT
PAGE_SIZE = 100
PROBE_TIMEOUT = 15.0
ENVELOPE_KEYS = ("self", "expand", "url", "id")


def run_twg(argv: list[str], timeout: float = DEFAULT_TIMEOUT) -> Result:
    """Run one twg argv with stdout and stderr on pipes; never raises.

    A timeout returns rc 124 and a missing binary rc 127, so every failure
    reaches `classify` as data rather than as an exception from here.
    """
    try:
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"twg timed out after {timeout:g}s"
    except FileNotFoundError:
        return 127, "", f"twg not found: {argv[0]}"
    return proc.returncode, proc.stdout, proc.stderr


def _parse(stdout: str) -> Any:
    try:
        return json.loads(stdout)
    except ValueError:
        return None


def classify(rc: int, stdout: str, stderr: str, argv: list[str]) -> AcliError:
    """The exception for a failed call: AuthError on an auth envelope, else AcliError.

    twg prints a failure as `{"ok": false, "error": {"code", "statusCode",
    "message"}}` on stdout. Anything that is not such an envelope, including a
    timeout, a missing binary and a stack trace, is an AcliError and never auth.
    """
    payload = _parse(stdout)
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        code = error.get("code")
        message = f"twg exited {rc}: {code}: {error.get('message')}"[:500]
        if code == "AUTH_REQUIRED" or error.get("statusCode") == 401:
            return AuthError(message, argv)
        return AcliError(message, argv)
    detail = (stderr.strip() or stdout.strip() or f"exit {rc}")[:500]
    return AcliError(f"twg exited {rc}: {detail}", argv)


def _call_json(argv: list[str], runner: Runner, timeout: float) -> dict[str, Any]:
    rc, out, err = runner(argv, timeout)
    payload = _parse(out)
    failed = isinstance(payload, dict) and payload.get("ok") is False
    if rc != 0 or failed or not isinstance(payload, dict):
        raise classify(rc, out, err, argv)
    return payload


def _frame(twg: str, site: str, subcommand: list[str]) -> list[str]:
    head = [twg, "--mode", "agent"] + (["--site", site] if site else []) + ["jira"]
    return head + subcommand + ["-o", "json", "--output-summary", "none"]


def twg_ready(twg: str, site: str, runner: Runner = run_twg) -> bool:
    """True when `twg whoami` exits 0 with an account id; never raises.

    It runs before every `auto` sync, so it gets PROBE_TIMEOUT rather than the
    query timeout: a hung twg costs each run seconds, not minutes.
    """
    argv = [twg, "--mode", "agent"] + (["--site", site] if site else [])
    argv += ["whoami", "-o", "json", "--output-summary", "none"]
    try:
        rc, out, _ = runner(argv, PROBE_TIMEOUT)
    except Exception:
        return False
    payload = _parse(out)
    data = payload.get("data") if isinstance(payload, dict) else None
    return rc == 0 and isinstance(data, dict) and bool(data.get("accountId"))


def query_issues(
    jql: str,
    fields: "list[str] | tuple[str, ...]",
    *,
    twg: str = "twg",
    site: str,
    runner: Runner = run_twg,
    timeout: float = DEFAULT_TIMEOUT,
    page_size: int = PAGE_SIZE,
) -> list[dict[str, Any]]:
    """Every issue the JQL matches, across all pages, de-duplicated by key.

    Issues keep the order Jira returned them in, each with its fields flattened
    onto it. A cursor seen twice raises, so a misbehaving server cannot make a
    sync loop forever.
    """
    base = ["workitem", "query", "--jql", jql, "--fields", ",".join(fields)]
    base += ["--limit", str(page_size)]
    issues: dict[str, dict[str, Any]] = {}
    cursors: set[str] = set()
    cursor = ""
    while True:
        sub = base + (["--after", cursor] if cursor else [])
        argv = _frame(twg, site, sub)
        payload = _call_json(argv, runner, timeout)
        data = payload.get("data")
        page = data.get("issues") if isinstance(data, dict) else None
        if not isinstance(page, list):
            raise AcliError("unexpected twg JSON shape: no data.issues array", argv)
        for issue in page:
            key = issue.get("key") if isinstance(issue, dict) else None
            if isinstance(key, str) and key not in issues:
                issues[key] = issue
        info = payload.get("pageInfo")
        info = info if isinstance(info, dict) else {}
        cursor = info.get("nextCursor") or ""
        if not info.get("hasNextPage") or not cursor:
            return list(issues.values())
        if cursor in cursors:
            raise AcliError(f"twg repeated page cursor {cursor}", argv)
        cursors.add(cursor)


def active_sprints(
    board_id: int,
    *,
    twg: str = "twg",
    site: str,
    runner: Runner = run_twg,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[dict[str, Any]]:
    """The board's active sprints as `{id, name, startDate, endDate}`."""
    sub = ["board", "sprints", "query", "--id", str(board_id), "--state", "active"]
    argv = _frame(twg, site, sub)
    data = _call_json(argv, runner, timeout).get("data")
    items = data.get("sprints") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise AcliError("unexpected twg JSON shape: no data.sprints array", argv)
    sprints = []
    for s in items:
        if not isinstance(s, dict) or s.get("id") is None:
            continue
        if s.get("state") not in (None, "active"):
            continue
        sprints.append(
            {
                "id": int(s["id"]),
                "name": s.get("name"),
                "startDate": s.get("startDate"),
                "endDate": s.get("endDate"),
            }
        )
    return sprints


def to_view_shape(issue: dict[str, Any]) -> dict[str, Any]:
    """A flattened twg issue as `{"key", "fields"}`, as acli's `view` prints it."""
    fields = {k: v for k, v in issue.items() if k != "key" and k not in ENVELOPE_KEYS}
    return {"key": issue.get("key"), "fields": fields}


class TwgJiraSource:
    """The Jira adapter as the sync uses it, over twg: the four methods of `JiraSource`."""

    def __init__(
        self,
        config: dict[str, Any],
        runner: Runner = run_twg,
        *,
        key_chunk: int,
    ) -> None:
        jira = config["jira"]
        self.twg = jira.get("twg_path", "twg")
        self.site = jira.get("site") or ""
        self.board_ids = list(jira["board_ids"])
        self.field_ids = dict(jira["fields"])
        self.fields = list(jira_acli.VIEW_FIELDS) + [
            self.field_ids["sprint"],
            self.field_ids["flagged"],
        ]
        self.key_chunk = max(1, int(key_chunk))
        self.runner = runner
        self._cache: dict[str, dict[str, Any]] = {}

    def _query(self, jql: str) -> list[dict[str, Any]]:
        return query_issues(
            jql, self.fields, twg=self.twg, site=self.site, runner=self.runner
        )

    def active_sprints(self) -> list[dict[str, Any]]:
        out = []
        for board in self.board_ids:
            for s in active_sprints(
                board, twg=self.twg, site=self.site, runner=self.runner
            ):
                out.append({**s, "board_id": board})
        return out

    def search(self, jql: str) -> list[str]:
        keys = []
        for issue in self._query(jql):
            self._cache[issue["key"]] = issue
            keys.append(issue["key"])
        return keys

    def view(self, keys: list[str]) -> jira_acli.ViewResult:
        """Serve cached keys, then query the rest with an unscoped `key in (...)`.

        Unscoped because a linked blocker can sit outside every sync scope.
        """
        unique = list(dict.fromkeys(keys))
        missing = [k for k in unique if k not in self._cache]
        chunk_errors: dict[str, str] = {}
        for i in range(0, len(missing), self.key_chunk):
            chunk = missing[i : i + self.key_chunk]
            try:
                found = self._query(f"key in ({', '.join(chunk)})")
            except AuthError:
                raise
            except AcliError as exc:
                for key in chunk:
                    chunk_errors[key] = str(exc)
                continue
            for issue in found:
                self._cache[issue["key"]] = issue
        result = jira_acli.ViewResult()
        for key in unique:
            if key in self._cache:
                result.issues[key] = self._cache[key]
            else:
                result.failed.append(key)
                result.errors[key] = chunk_errors.get(
                    key, f"query {key}: not returned by twg"
                )
        return result

    def parse(self, raw: dict[str, Any]) -> dict[str, Any]:
        return jira_acli.parse_issue(to_view_shape(raw), self.field_ids)
