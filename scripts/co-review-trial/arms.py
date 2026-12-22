"""The repo-access trial's arm builders: codex and agy, each with a `diff`
(control) and a `repo` (treatment) child. co-review-trial.py loads this file
by path and registers arm_builders() in its ARM_BUILDERS; the launcher
(launcher.py) calls one builder per child. The design is
dev_docs/designs/2026-12-06-reviewer-repo-access-rct.md, "Recording and
dispatch"; the issue is #1766.

## What differs between a reviewer's arms

Only the access clause, the reader/export arguments and the input directory.
Every other part of the launch is one configuration: the CLI and its flags,
the model and effort (the pair's `model`, resolved before its slot was
reserved), the conventions and review criteria, the review input's bytes after
the rubric, and the deadline.

- The review input is `launch --input`: the input the ordinary dispatch would
  have assembled, review_prompt.md first. Control gets it byte for byte, so
  its rubric is review_prompt.md exactly. Treatment gets it with one clause
  of the rubric replaced (CONTROL_CLAUSE by TREATMENT_CLAUSE), and with a
  treatment pointer. Both clauses keep the bans on exploring the filesystem
  and on prior conversation or memory; the bans on commands and writes are
  in the pointers ("run commands", "Read only.").
- Each child writes its input to `<input_dir>/input`, inside its own private
  workspace (launcher.py, Isolation). agy's ordinary dispatch shares one
  fixed input path under coreview-input-lock.py; the trial does not, so
  neither the lock nor that path's exact-match allow rule is involved.

## codex

Both arms run coreview-dispatch.py's codex_argv, the ordinary dispatch's
command (`codex exec --skip-git-repo-check --sandbox read-only -c
project_doc_max_bytes=0 --model <model> <pointer>`), with the trial's
`--strict-config --ephemeral` and `--json -o <workspace>/last-message.txt`
added, and the input on stdin, from a fresh empty directory in the
workspace (the neutral cwd, #1618), under a trial-owned CODEX_HOME built by
co-review-snapshot-reader.py's build_codex_home (#1756): shell, hooks,
plugins, memories and web search off, and `apply_patch` removed through
`model_catalog_json`. Treatment's home adds the confined MCP reader rooted
at the repo child's export; control's has no MCP server. Both homes carry
the same catalog, so the tool sets differ only by the reader. A home with no
copy of the operator's auth.json is refused (the child fails at setup), and
the refreshed token is written back with sync_auth_back after every run,
whatever its disposition. `--json` puts codex's events on stdout; the
findings come from the `-o` file.

The pair's effort is passed (`-c model_reasoning_effort="<effort>"`) only
when the protocol's frozen invocation has an `{effort}` placeholder
(passes_effort()). repo-access-v2 and repo-access-astra-v1 have none, so their
children run at the catalog's default. Each child records the one it runs at
(applied_effort()). Either way the model ID must be in codex's bundled catalog,
or the child fails at setup.

## agy

Both arms run coreview-dispatch.py's agy_argv (`agy --sandbox --add-dir
<input_dir> -p <pointer> --model <model>`) with `--output-format json` added,
from a fresh empty directory, a fresh conversation
each time (no --continue, no --conversation). Treatment adds `--add-dir
<export>` and names the export in its pointer. Setup keeps the ordinary
dispatch’s roster probe (`agy models`, with the pair's exact model ID) and the
empty-input guard. The ID already names the effort, so no `--effort` is
passed. agy documents no setting that turns its cross-session memory off
(antigravity.google/docs/settings, checked 2026-12-07), so a fresh
conversation is the only lever here; the trial's verification harness (#1767,
check 6) is what shows a planted memory does not reach either arm.
The findings are the JSON result's `response`.

## Terminal wrappers

A terminal can put its own `codex` ahead of the real one on PATH. cmux does:
its per-terminal shim (`.../cmux-cli-shims/<id>/codex`) execs a wrapper that
appends `-c mcp_servers.cmux-cua.*` to every command, which gives an arm with
MCP enabled cmux's computer-use tools. resolve_exe() skips those shim
directories, so each arm runs the CLI binary itself, and CHILD_ENV carries
cmux's documented opt-out, `CMUX_COMPUTER_USE_MCP_DISABLED=1`, for a wrapper
reached any other way. The verification harness's `tool_list` check fails
any MCP tool other than the reader's, whatever put it there.

CHILD_ENV also sets `AGY_CLI_DISABLE_AUTO_UPDATE=true` (agy's documented
switch; only the literal `true` works). agy checks for a release on launch
and swaps its binary, so without it the first child of a pair could update
the binary its sibling then starts. The protocol pins no CLI version
(cli.<reviewer>.version_policy "verified"), so updates from outside the
trial are expected; they only must not land inside a pair or a verification
run.

## Token usage

codex_usage() and agy_usage() turn each CLI's stdout into a usage record
(launcher.usage_record): `reported` sums the CLI's own counts over its model
calls, retries included; `zero` is a verified pre-model failure; `unknown`
is anything else, a codex turn that started and then failed included
(codex_usage() says why that is not zero).
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, Optional

READER = Path(__file__).resolve().parents[1] / "co-review-snapshot-reader.py"

SHIM_DIR_MARKER = "cmux-cli-shims"
CHILD_ENV = {
    "CMUX_COMPUTER_USE_MCP_DISABLED": "1",
    "AGY_CLI_DISABLE_AUTO_UPDATE": "true",
}


def resolve_exe(name: str, path: Optional[str] = None) -> str:
    """The absolute path of `name` on PATH, skipping terminal shim
    directories (Terminal wrappers, above). A name holding a slash is used
    as given; a name found nowhere is returned unchanged, so the spawn
    fails the way it would have."""
    if os.sep in name:
        return name
    dirs = (os.environ.get("PATH", "") if path is None else path).split(os.pathsep)
    kept = os.pathsep.join(d for d in dirs if d and SHIM_DIR_MARKER not in d)
    return shutil.which(name, path=kept) or name


def child_env(**extra: str) -> Dict[str, str]:
    return dict(os.environ, **CHILD_ENV, **extra)


RUBRIC = Path("skills") / "co-review" / "review_prompt.md"

CONTROL_CLAUSE = (
    "Review only what is below:\n"
    "do not explore the filesystem or retrieve any prior conversation or memory."
)
TREATMENT_CLAUSE = (
    "Review what is below. You may\n"
    "also read files of the reviewed repository's snapshot, through the access your\n"
    "instructions name, but only to check a premise the change relies on: do not\n"
    "explore the filesystem any other way or retrieve any prior conversation or memory."
)

# The ordinary dispatch's pointers come from coreview-dispatch.py, which owns
# the reviewer commands (#1908), so the control arm cannot drift from them.
_DISPATCH_PATH = Path(__file__).resolve().parents[1] / "coreview-dispatch.py"
_DISPATCH_SPEC = importlib.util.spec_from_file_location(
    "coreview_dispatch", _DISPATCH_PATH
)
assert _DISPATCH_SPEC is not None and _DISPATCH_SPEC.loader is not None
_DISPATCH = importlib.util.module_from_spec(_DISPATCH_SPEC)
_DISPATCH_SPEC.loader.exec_module(_DISPATCH)
CODEX_POINTER: str = _DISPATCH.POINTER
CODEX_REPO_POINTER = (
    "Review ONLY the rubric and diff on stdin, plus files of the reviewed "
    "repository read through the snapshot tools (list_files, read_file), and "
    "read those only to check a premise the diff relies on. Do NOT explore the "
    "filesystem any other way, run commands, or retrieve any prior conversation "
    "or memory. If stdin is empty, output exactly NO INPUT and stop. Output "
    "findings as file:line, the issue, and a suggested fix. Read only."
)
AGY_POINTER: str = _DISPATCH.AGY_POINTER
agy_roster = _DISPATCH.agy_roster
# What the trial adds to the shared commands (coreview-dispatch.py codex_argv
# and agy_argv). Everything else, sandbox and model flags included, is the
# ordinary dispatch's, so the control arm runs what co-review runs.
TRIAL_CODEX_FLAGS = [("--strict-config", False), ("--ephemeral", False)]
TRIAL_AGY_OUTPUT = [("--output-format", False), ("json", False)]


def tokens(argv: Any) -> list:
    """A shared (token, quoted) command as the argv a child is run with."""
    return [token for token, _ in argv]


AGY_REPO_POINTER = (
    "Your entire input is the file at <INPUT> (a review rubric followed by a "
    "diff). Review ONLY that file, plus files under <EXPORT>, a read-only "
    "snapshot of the reviewed repository, and read those only to check a "
    "premise the diff relies on. Do NOT explore any other file, run commands, "
    "or retrieve any prior conversation or memory. If that file is missing or "
    "empty, output exactly NO INPUT and stop. Output findings as file:line, "
    "the issue, and a suggested fix. Read only."
)


class InputError(ValueError):
    """The review input is not usable (launch refuses it with exit 2)."""


def _load_reader() -> Any:
    spec = importlib.util.spec_from_file_location("co_review_snapshot_reader", READER)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- the review input -----------------------------------------------------------


def treatment_rubric(rubric: bytes) -> bytes:
    """review_prompt.md with its access clause replaced; InputError unless
    the control clause occurs exactly once."""
    text = rubric.decode("utf-8")
    if text.count(CONTROL_CLAUSE) != 1:
        raise InputError("review_prompt.md does not hold the access clause once")
    return text.replace(CONTROL_CLAUSE, TREATMENT_CLAUSE).encode("utf-8")


def check_review_input(data: bytes, plugin_root: Path) -> None:
    """InputError unless `data` is non-empty and opens with review_prompt.md's
    exact bytes, and that rubric can be patched for treatment."""
    rubric = (plugin_root / RUBRIC).read_bytes()
    if not data or not data.startswith(rubric):
        raise InputError("the review input must open with review_prompt.md")
    if len(data) == len(rubric):
        raise InputError("the review input holds the rubric and nothing else")
    treatment_rubric(rubric)


def render_input(data: bytes, arm: str, plugin_root: Path) -> bytes:
    """The input one arm reads: control unchanged, treatment with the
    rubric's access clause replaced and every later byte unchanged."""
    check_review_input(data, plugin_root)
    if arm == "diff":
        return data
    rubric = (plugin_root / RUBRIC).read_bytes()
    return treatment_rubric(rubric) + data[len(rubric) :]


# --- usage -----------------------------------------------------------------------


def _count(value: Any) -> Optional[int]:
    return value if type(value) is int and value >= 0 else None


def codex_usage(stdout: bytes, exit_code: Optional[int], launcher: Any) -> Dict:
    """codex `--json` events: the sum of every `turn.completed` usage (each
    retried turn reports its own). No turn ever started and a failed exit is
    a verified pre-model failure (zero); anything else without usage is
    unknown.

    That includes a turn that started and then failed (`turn.started`, then
    `turn.failed` and a failed exit, as in fixtures/usage/
    codex-model-refused.jsonl). It is unknown, not zero: a started turn is
    one whose requests go to the server, and `turn.failed` carries no usage,
    so the stream cannot show whether any request was billed before the
    failure. The fixture's failure is the server refusing the model, which
    means a request reached it. Zero claims that no model call was made, and
    only a run that never started a turn supports it."""
    sums: Dict[str, Optional[int]] = {k: 0 for k in launcher.USAGE_COUNTS}
    completed = False
    started = False
    for line in stdout.decode("utf-8", "replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "turn.started":
            started = True
        if event.get("type") != "turn.completed":
            continue
        usage = event.get("usage")
        if not isinstance(usage, dict):
            continue
        completed = True
        for key in launcher.USAGE_COUNTS:
            n = _count(usage.get(key))
            prev = sums[key]
            sums[key] = None if n is None or prev is None else prev + n
    if completed and any(v is not None for v in sums.values()):
        return launcher.usage_record("reported", **sums)
    if not started and exit_code not in (None, 0):
        return dict(launcher.ZERO_USAGE)
    return dict(launcher.UNKNOWN_USAGE)


AGY_FIELDS = {
    "input_tokens": "input_tokens",
    "cached_input_tokens": "cache_read_tokens",
    "output_tokens": "output_tokens",
    "reasoning_output_tokens": "thinking_tokens",
}


def agy_result(stdout: bytes) -> Optional[Dict[str, Any]]:
    try:
        obj = json.loads(stdout.decode("utf-8", "replace").strip())
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def agy_usage(stdout: bytes, exit_code: Optional[int], launcher: Any) -> Dict:
    """agy `--output-format json`: its `usage` object, already summed over
    the run's model calls. An ERROR result with no turn and all-zero usage is
    a verified pre-model failure (zero).

    agy's `input_tokens` leaves cache reads out (its `total_tokens` is input
    plus output, and a cached run reports more cache reads than input), while
    codex's includes them. So `input_tokens` here is agy's input plus its
    cache reads, which keeps the launcher's rule that input counts cached
    input for both reviewers."""
    obj = agy_result(stdout)
    usage = obj.get("usage") if obj is not None else None
    if obj is None or not isinstance(usage, dict):
        return dict(launcher.UNKNOWN_USAGE)
    counts = {k: _count(usage.get(src)) for k, src in AGY_FIELDS.items()}
    uncached, cached = counts["input_tokens"], counts["cached_input_tokens"]
    if uncached is not None and cached is not None:
        counts["input_tokens"] = uncached + cached
    if all(v is None for v in counts.values()):
        return dict(launcher.UNKNOWN_USAGE)
    if (
        obj.get("status") == "ERROR"
        and obj.get("num_turns") == 0
        and all(v == 0 for v in counts.values())
    ):
        return dict(launcher.ZERO_USAGE)
    return launcher.usage_record("reported", **counts)


# --- the commands ------------------------------------------------------------------


def codex_command(
    arm: str, exe: str, model: str, last: str, effort: Optional[str] = None
) -> list:
    """One codex arm's argv; `last` is the file its findings are read from.
    `effort`, when given, goes in as a quoted TOML string, so it never depends
    on codex reading an unparseable `-c` value as a literal."""
    flags = list(TRIAL_CODEX_FLAGS)
    if effort is not None:
        flags += [("-c", False), (f'model_reasoning_effort="{effort}"', False)]
    return tokens(
        _DISPATCH.codex_argv(
            model,
            CODEX_REPO_POINTER if arm == "repo" else CODEX_POINTER,
            exe=exe,
            trial=flags,
            output=[("--json", False), ("-o", False), (last, False)],
        )
    )


def agy_command(
    arm: str, exe: str, model: str, input_dir: str, path: str, export: str
) -> list:
    """One agy arm's argv; `path` is its input file. Only the repo arm uses
    `export`."""
    dirs = [input_dir]
    pointer = AGY_POINTER.replace("<INPUT>", path)
    if arm == "repo":
        dirs.append(export)
        pointer = AGY_REPO_POINTER.replace("<INPUT>", path).replace("<EXPORT>", export)
    return tokens(
        _DISPATCH.agy_argv(dirs, pointer, model, exe=exe, output=TRIAL_AGY_OUTPUT)
    )


def passes_effort(proto: Dict[str, Any], reviewer: str) -> bool:
    """Whether `proto` has its `reviewer` children passed the pair's effort:
    one of their frozen invocations has an `{effort}` placeholder. The builder
    and command_template() both ask here, so they cannot disagree."""
    invocations = proto["cli"][reviewer]["invocations"]
    return any("{effort}" in token for argv in invocations.values() for token in argv)


def command_template(reviewer: str, proto: Dict[str, Any]) -> Dict[str, list]:
    """{arm: argv} as the builders below run it under `proto`, with a fixed
    placeholder for each value that changes from pair to pair: the model, and
    the effort where the command passes one. A new such value needs a
    placeholder here too."""
    if reviewer == "codex":
        effort = "<EFFORT>" if passes_effort(proto, reviewer) else None
        return {
            arm: codex_command(
                arm, "<EXE>", "<MODEL>", "<WORKSPACE>/last-message.txt", effort
            )
            for arm in ("diff", "repo")
        }
    if reviewer == "agy":
        return {
            arm: agy_command(
                arm, "<EXE>", "<MODEL>", "<INPUT_DIR>", "<INPUT>", "<EXPORT>"
            )
            for arm in ("diff", "repo")
        }
    raise ValueError(f"no arm commands for {reviewer}")


# --- the builders ------------------------------------------------------------------


MODEL_FIELDS = ("model_id", "model_family", "effort")


def pair_model(pair: Dict[str, Any]) -> Dict[str, str]:
    """The pair's {model_id, model_family, effort}; ValueError without one."""
    model = pair.get("model")
    if not isinstance(model, dict) or not all(
        isinstance(model.get(key), str) and model[key] for key in MODEL_FIELDS
    ):
        raise ValueError("the pair names no model")
    return {key: model[key] for key in MODEL_FIELDS}


def catalog_entry(model_id: str, catalog: Any) -> Optional[Dict[str, Any]]:
    """`model_id`'s entry in codex's model `catalog`, or None."""
    models = catalog.get("models") if isinstance(catalog, dict) else None
    for entry in models if isinstance(models, list) else []:
        if isinstance(entry, dict) and entry.get("slug") == model_id:
            return entry
    return None


def applied_effort(model_id: str, catalog: Any, passed: Optional[str]) -> str:
    """The effort a codex child runs at: `passed`, else the default `catalog`
    (the one its CODEX_HOME holds) gives `model_id`. ValueError when neither
    names one.

    With no `model_reasoning_effort` set, codex sends that default (measured
    on codex-cli 0.179.0: skills/co-review/reviewers/codex.md, "The effort
    rule"). A trial child leaves nothing that shows it, since `--ephemeral`
    writes no rollout and `--json` names no effort."""
    if passed is not None:
        return passed
    entry = catalog_entry(model_id, catalog)
    if entry is None:
        raise ValueError(f"{model_id} is not listed")
    level = entry.get("default_reasoning_level")
    if isinstance(level, str) and level:
        return level
    raise ValueError(f"no default_reasoning_level for {model_id}")


def check_agy_pin(model: str, executable: str = "agy") -> None:
    """Require the exact string the trial dispatches. `resolve` would accept a
    label whose ID is listed, and agy would then reject the label itself."""
    if not agy_roster.lists_exactly(model, agy_roster.roster(executable)):
        raise agy_roster.RosterError(f"agy model unavailable: {model}")


def _private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700)
    os.chmod(path, 0o700)
    return path


def _write_input(ctx: Any, data: bytes) -> Path:
    if not data:
        raise ValueError("empty review input")
    path = ctx.input_dir / "input"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    if path.stat().st_size == 0:
        raise ValueError("empty review input")
    return path


def arm_builders(
    launcher: Any,
    plugin_root: Path,
    protocol: Callable[[], Path],
    codex: str = "codex",
    agy: str = "agy",
    reader: Any = None,
) -> Dict[str, Dict[str, Callable[[Any], Any]]]:
    """{"codex": {"diff", "repo"}, "agy": {"diff", "repo"}}, each a
    launcher.Builder. `launcher` is the module run_pair comes from, so the
    specs are its ChildSpec; `protocol` names the active protocol's file (a
    split protocol's core, which holds `cli`) and is called when a builder
    runs, since the active version is chosen after these are made; `codex`,
    `agy` and `reader` are seams for tests."""
    loaded: Dict[str, Any] = {"reader": reader}
    SetupError = launcher.SetupError

    def rd_() -> Any:
        if loaded["reader"] is None:
            loaded["reader"] = _load_reader()
        return loaded["reader"]

    def fail(what: str, exc: BaseException) -> Exception:
        return SetupError(f"{what}: {exc}")

    def review_input(ctx: Any, arm: str) -> bytes:
        if ctx.review_input is None:
            raise SetupError("no review input")
        try:
            return render_input(ctx.review_input, arm, plugin_root)
        except (InputError, OSError, UnicodeDecodeError) as exc:
            raise fail("review input", exc)

    def model_of(ctx: Any) -> Dict[str, str]:
        try:
            return pair_model(ctx.pair)
        except ValueError as exc:
            raise SetupError(str(exc)) from exc

    def effort_to_pass(model: Dict[str, str]) -> Optional[str]:
        try:
            proto = json.loads(protocol().read_text(encoding="utf-8"))
            return model["effort"] if passes_effort(proto, "codex") else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise fail("the protocol's codex invocations", exc)

    def codex_builder(arm: str) -> Callable[[Any], Any]:
        def build(ctx: Any) -> Any:
            data = review_input(ctx, arm)
            rd = rd_()
            ws = Path(ctx.workspace)
            stdin = _write_input(ctx, data)
            if arm == "repo" and ctx.export_path is None:
                raise SetupError("the repo child has no export")
            model = model_of(ctx)
            passed = effort_to_pass(model)
            exe = resolve_exe(codex)
            scratch = _private_dir(ws / "catalog-home")
            try:
                catalog = rd.bundled_catalog(str(scratch), exe)
            except Exception as exc:
                raise fail("codex catalog", exc)
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
            # Whether or not the effort is passed: a missing ID would only
            # fail inside codex, after the children spawn.
            if catalog_entry(model["model_id"], catalog) is None:
                raise SetupError(
                    f"model_unavailable: {model['model_id']} is not in codex's catalog"
                )
            try:
                effort = applied_effort(model["model_id"], catalog, passed)
            except ValueError as exc:
                raise fail("codex catalog", exc)
            home = ws / "codex-home"
            try:
                receipt = rd.build_codex_home(
                    str(home),
                    str(ctx.export_path) if arm == "repo" else None,
                    str(ctx.read_log) if arm == "repo" else None,
                    catalog=catalog,
                )
            except Exception as exc:
                raise fail("codex home", exc)
            if not receipt.get("auth_copied"):
                raise SetupError("no operator codex auth.json to copy; not dispatching")
            digest = receipt["auth_digest"]
            cwd = _private_dir(ws / "cwd")
            last = ws / "last-message.txt"

            def collect(stdout: Path, exit_code: Optional[int]) -> Any:
                events = stdout.read_bytes() if stdout.is_file() else b""
                out = last.read_bytes() if last.is_file() else None
                return launcher.Collected(
                    out=out, usage=codex_usage(events, exit_code, launcher)
                )

            def cleanup() -> Any:
                return rd.sync_auth_back(str(home), digest)

            return launcher.ChildSpec(
                argv=codex_command(arm, exe, model["model_id"], str(last), passed),
                cwd=cwd,
                env=child_env(CODEX_HOME=str(home)),
                stdin=stdin,
                collect=collect,
                cleanup=cleanup,
                store_data=dict(model, effort=effort),
            )

        return build

    def agy_builder(arm: str) -> Callable[[Any], Any]:
        def build(ctx: Any) -> Any:
            data = review_input(ctx, arm)
            ws = Path(ctx.workspace)
            if arm == "repo" and ctx.export_path is None:
                raise SetupError("the repo child has no export")
            model = model_of(ctx)
            exe = resolve_exe(agy)
            try:
                check_agy_pin(model["model_id"], exe)
            except agy_roster.RosterError as exc:
                raise SetupError(str(exc)) from exc
            path = _write_input(ctx, data)
            cwd = _private_dir(ws / "cwd")
            argv = agy_command(
                arm,
                exe,
                model["model_id"],
                str(ctx.input_dir),
                str(path),
                str(ctx.export_path),
            )

            def collect(stdout: Path, exit_code: Optional[int]) -> Any:
                raw = stdout.read_bytes() if stdout.is_file() else b""
                obj = agy_result(raw)
                response = obj.get("response") if obj is not None else None
                out = (
                    response.encode("utf-8")
                    if isinstance(response, str) and response
                    else None
                )
                return launcher.Collected(
                    out=out, usage=agy_usage(raw, exit_code, launcher)
                )

            return launcher.ChildSpec(
                argv=argv,
                cwd=cwd,
                env=child_env(),
                collect=collect,
                store_data=dict(model),
            )

        return build

    return {
        "codex": {"diff": codex_builder("diff"), "repo": codex_builder("repo")},
        "agy": {"diff": agy_builder("diff"), "repo": agy_builder("repo")},
    }
