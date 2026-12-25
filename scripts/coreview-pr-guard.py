"""Validate a pinned PR at the boundaries of a co-review run.

This command only reads. Exit 0 permits the requested phase, 1 blocks it
with a reason, and 2 indicates invalid arguments. The caller handles consent
and recovery. Explicit read-only reviews can inspect a closed or merged PR.
A passing push check also prints the push command for the caller to run.
"""

import argparse
import json
import re
import shlex
import subprocess
from typing import Optional, Sequence

SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
LOGIN = re.compile(r"[A-Za-z0-9-]+(?:\[bot\])?")
GITHUB_URL = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?",
    re.IGNORECASE,
)
GIT = ("git", "--no-replace-objects")


class Blocked(Exception):
    pass


def read(*command: str) -> str:
    return subprocess.run(
        command, check=True, capture_output=True, text=True, timeout=30
    ).stdout


def login(value: object) -> str:
    if not isinstance(value, str) or not LOGIN.fullmatch(value):
        raise Blocked("unknown-owner")
    return value.lower()


def owned_head_repo(pr: dict, repo: str, *, actions: bool) -> str:
    author = pr.get("author")
    if not isinstance(author, dict):
        raise Blocked("unknown-owner")
    # gh pr view prefixes bot logins with app/. Keep that exception out of
    # login(), which also validates the authenticated account.
    bot = "app/github-actions" if actions else "app/dependabot"
    owner_bot = author.get("is_bot") is True and author.get("login") == bot
    if actions and not owner_bot:
        raise Blocked("unknown-owner")
    owner = repo.split("/")[0].lower()
    operator = owner if owner_bot else login(author.get("login"))
    viewer = login(read("gh", "api", "user", "--jq", ".login").strip())
    # The owner and machine user act for the same operator on bestdan repos.
    if operator != viewer and not (
        owner == "bestdan" and {operator, viewer} == {"bestdan", "bestdan-bot"}
    ):
        raise Blocked("foreign-author")
    head_repo = pr.get("headRepository")
    if not isinstance(head_repo, dict) or not isinstance(
        head_repo.get("nameWithOwner"), str
    ):
        raise Blocked("unknown-head-repo")
    name = head_repo["nameWithOwner"].lower()
    if not REPO.fullmatch(name):
        raise Blocked("unknown-head-repo")
    if name != repo.lower() and (owner_bot or name.split("/")[0] != operator):
        raise Blocked("foreign-head-repo")
    return name


def matches_github_repo(url: str, repo: str) -> bool:
    match = GITHUB_URL.fullmatch(url)
    return match is not None and match[1].lower() == repo.lower()


def base_fetch_remote(repo: str) -> str:
    matches = []
    for remote in read("git", "remote").splitlines():
        url = read("git", "remote", "get-url", "--", remote).strip()
        if matches_github_repo(url, repo):
            matches.append(remote)
    if len(matches) != 1:
        raise Blocked("ambiguous-base-remote" if matches else "missing-base-remote")
    return matches[0]


def current_branch(expected: Optional[str]) -> str:
    branch = read(*GIT, "branch", "--show-current").rstrip("\n")
    if not branch:
        raise Blocked("detached-head")
    if expected is not None and branch != expected:
        raise Blocked("wrong-branch")
    return branch


def upstream_config(branch: str) -> tuple[Optional[str], Optional[str]]:
    result = subprocess.run(
        (*GIT, "config", "--null", "--get-regexp", "^branch\\..*\\.(remote|merge)$"),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode not in (0, 1):
        result.check_returncode()
    values: dict[str, str] = {}
    for record in result.stdout.split("\0"):
        key, _, value = record.partition("\n")
        if key in (f"branch.{branch}.remote", f"branch.{branch}.merge"):
            if key in values:
                raise Blocked("ambiguous-upstream")
            values[key] = value
    return values.get(f"branch.{branch}.remote"), values.get(f"branch.{branch}.merge")


def push_repo(remote: str) -> Optional[str]:
    urls = read(*GIT, "remote", "get-url", "--push", "--all", "--", remote).splitlines()
    match = GITHUB_URL.fullmatch(urls[0]) if len(urls) == 1 else None
    return match[1].lower() if match else None


def push_target(
    branch: str, requested: Optional[str], expected_repo: Optional[str]
) -> tuple[str, str, str]:
    ref = f"refs/heads/{branch}"
    upstream, upstream_ref = upstream_config(branch)
    if upstream_ref is not None or upstream is not None:
        if not upstream or upstream_ref != ref or (requested and requested != upstream):
            raise Blocked("wrong-upstream")
        requested = upstream
    remotes = read(*GIT, "remote").splitlines()
    if requested is not None:
        remotes = [requested] if requested in remotes else []
    targets = []
    for remote in remotes:
        repo = push_repo(remote)
        if repo and (expected_repo is None or repo == expected_repo.lower()):
            targets.append((remote, repo))
    if len(targets) != 1:
        raise Blocked("ambiguous-head-remote" if targets else "wrong-head-remote")
    remote, repo = targets[0]
    return remote, repo, ref


def refuse_default_branch(repo: str, ref: str) -> None:
    metadata = json.loads(
        read("gh", "repo", "view", repo, "--json", "defaultBranchRef")
    )
    default = metadata.get("defaultBranchRef") if isinstance(metadata, dict) else None
    name = default.get("name") if isinstance(default, dict) else None
    if not isinstance(name, str) or not name:
        raise Blocked("unknown-default-branch")
    default_ref = f"refs/heads/{name}"
    try:
        read(*GIT, "check-ref-format", default_ref)
    except subprocess.CalledProcessError as exc:
        raise Blocked("unknown-default-branch") from exc
    if ref == default_ref:
        raise Blocked("default-branch")


def plan_target(
    args: argparse.Namespace,
    branch: str,
    head_repo: Optional[str],
    head: str,
    *,
    merged: bool = False,
) -> str:
    remote, repo, ref = push_target(branch, args.remote, head_repo)
    if merged:
        raise Blocked("merged")
    if args.phase in ("fix", "push"):
        refuse_default_branch(repo, ref)
    detail = " " + json.dumps(
        {"remote": remote, "repo": repo, "ref": ref, "head": head}
    )
    if args.phase == "push":
        detail += "\n" + push_command(args, remote, ref)
    return detail


def push_command(args: argparse.Namespace, remote: str, ref: str) -> str:
    """Spell out every value, so the caller has no refspec to build.

    zsh reads the ":r" in "$sha:refs/heads/x" as a modifier and drops it.
    """
    lease = [] if args.mode == "local" else [f"--force-with-lease={ref}:{args.head}"]
    return shlex.join(
        ["git", "push", "--no-follow-tags", *lease]
        + ["--", remote, f"{args.fix_commit}:{ref}"]
    )


def require_checkout(args: argparse.Namespace) -> str:
    head = read(*GIT, "rev-parse", "HEAD").strip()
    if args.phase == "push":
        parents = read(*GIT, "rev-list", "--parents", "-n", "1", "HEAD").split()
        if head != args.fix_commit or parents != [args.fix_commit, args.head]:
            raise Blocked("unexpected-fix-commit")
    elif args.head and head != args.head:
        raise Blocked("checkout-head-moved")
    allow_dirty = args.with_edits or args.mode == "local"
    if not allow_dirty and read(
        *GIT,
        "--no-optional-locks",
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--ignore-submodules=none",
    ):
        raise Blocked("dirty-checkout")
    return head


def check(args: argparse.Namespace) -> str:
    if args.mode == "local":
        if args.phase in ("fix", "push"):
            local_branch = current_branch(args.branch)
            return plan_target(args, local_branch, args.repo, require_checkout(args))
        return ""
    fields = "state,headRefOid,headRefName,baseRefOid,baseRefName"
    actions = args.mode == "github-actions"
    if args.mode == "default" or actions:
        fields += ",author,headRepository"
    if actions:
        fields += ",url"
    pr = json.loads(
        read("gh", "pr", "view", args.pr, "--repo", args.repo, "--json", fields)
    )
    if not isinstance(pr, dict):
        raise Blocked("unknown-metadata")
    state = pr.get("state")
    if state not in ("OPEN", "CLOSED", "MERGED"):
        raise Blocked("unknown-state")
    expected_heads = (
        (args.head, args.fix_commit) if args.phase == "base-target" else (args.head,)
    )
    if pr.get("headRefOid") not in expected_heads:
        raise Blocked(
            "head-moved" if SHA.fullmatch(str(pr.get("headRefOid"))) else "unknown-head"
        )
    base_branch = pr.get("baseRefName")
    if not isinstance(base_branch, str) or not base_branch:
        raise Blocked("unknown-base-branch")
    if base_branch != args.base_branch:
        raise Blocked("base-branch-moved")
    if args.base:
        base = pr.get("baseRefOid")
        if not isinstance(base, str) or not SHA.fullmatch(base):
            raise Blocked("unknown-base")
        if base != args.base:
            raise Blocked("base-moved")
    if (
        state != "OPEN"
        and args.mode != "read-only"
        and not (state == "MERGED" and args.phase in ("push", "base-target"))
    ):
        raise Blocked(state.lower())
    if args.mode == "default" or actions:
        head_repo = owned_head_repo(pr, args.repo, actions=actions)
        branch = pr.get("headRefName")
        if not isinstance(branch, str) or not branch or branch != args.branch:
            raise Blocked("unexpected-head-branch")
        if actions:
            # Check the canonical base repository even across GitHub redirects.
            if (
                str(pr.get("url")).lower()
                != f"https://github.com/{args.repo.lower()}/pull/{args.pr}"
            ):
                raise Blocked("unexpected-pr")
            return ""
        if args.phase == "base-target":
            return f" base-remote={base_fetch_remote(args.repo)}"
        if args.phase not in ("prepare", "publish"):
            current_branch(branch)
            return plan_target(
                args,
                branch,
                head_repo,
                require_checkout(args),
                merged=state == "MERGED",
            )
    return ""


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "phase",
        choices=("prepare", "dispatch", "fix", "push", "publish", "base-target"),
    )
    parser.add_argument(
        "--mode",
        required=True,
        choices=("default", "local", "post", "read-only", "github-actions"),
    )
    parser.add_argument("--pr")
    parser.add_argument("--repo")
    parser.add_argument("--head")
    parser.add_argument(
        "--base", help="Expected base SHA during input gathering and dispatch"
    )
    parser.add_argument("--branch", help="Expected PR head branch in default mode")
    parser.add_argument("--base-branch", help="Expected PR base branch")
    parser.add_argument(
        "--with-edits",
        action="store_true",
        help="Allow this round's edits during fix checks",
    )
    parser.add_argument("--fix-commit")
    parser.add_argument("--remote", help="Explicit or previously checked push remote")
    args = parser.parse_args(argv)
    if args.mode != "local" and not (
        re.fullmatch(r"[1-9][0-9]*", args.pr or "")
        and REPO.fullmatch(args.repo or "")
        and SHA.fullmatch(args.head or "")
    ):
        parser.error("PR modes require --pr, --repo and a full --head SHA")
    if args.base and not SHA.fullmatch(args.base):
        parser.error("--base must be a full SHA")
    if args.mode != "local":
        if not args.base_branch:
            parser.error("PR modes require --base-branch")
        if (
            args.phase in ("prepare", "dispatch") or args.mode == "github-actions"
        ) and not args.base:
            parser.error(f"{args.phase} requires a full --base SHA")
    if args.mode == "github-actions" and (
        args.phase not in ("prepare", "dispatch", "publish")
        or args.fix_commit
        or args.remote
        or args.with_edits
    ):
        parser.error("GitHub Actions reviews cannot edit or push")
    if args.phase in ("fix", "push") and args.mode not in ("default", "local"):
        parser.error("fix and push checks are for editable modes")
    if args.with_edits and args.phase != "fix":
        parser.error("--with-edits is for later fix checks only")
    if args.phase == "publish" and args.mode not in (
        "default",
        "post",
        "github-actions",
    ):
        parser.error("this mode cannot publish")
    if args.phase == "base-target" and args.mode != "default":
        parser.error("base-target requires default mode")
    if args.remote is not None and (not args.remote or args.remote.startswith("-")):
        parser.error("invalid --remote")
    if (
        args.mode == "local"
        and args.phase == "push"
        and not (
            args.branch
            and args.remote
            and REPO.fullmatch(args.repo or "")
            and SHA.fullmatch(args.head or "")
        )
    ):
        parser.error("local push requires pinned --branch, --remote, --repo and --head")
    if args.mode == "local" and args.phase == "fix":
        if args.repo is not None and not REPO.fullmatch(args.repo):
            parser.error("invalid --repo")
        if args.head is not None and not SHA.fullmatch(args.head):
            parser.error("--head must be a full SHA")
    if (
        args.mode in ("default", "local")
        and args.phase in ("push", "base-target")
        and not SHA.fullmatch(args.fix_commit or "")
    ):
        parser.error(f"{args.phase} requires a full --fix-commit SHA")
    try:
        detail = check(args)
    except Blocked as exc:
        print(f"PRCHECK: blocked phase={args.phase} reason={exc}")
        return 1
    except (ValueError, OSError, subprocess.SubprocessError):
        print(f"PRCHECK: blocked phase={args.phase} reason=read-failed")
        return 1
    print(f"PRCHECK: ok phase={args.phase}{detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
