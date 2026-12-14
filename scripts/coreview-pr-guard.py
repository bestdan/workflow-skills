"""Validate a pinned PR at the boundaries of a co-review run.

This command only reads. Exit 0 permits the requested phase, 1 blocks it
with a reason, and 2 indicates invalid arguments. The caller handles consent
and recovery. Explicit read-only reviews can inspect a closed or merged PR.
"""

import argparse
import json
import re
import subprocess
from typing import Optional, Sequence

SHA = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
LOGIN = re.compile(r"[A-Za-z0-9-]+(?:\[bot\])?")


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


def owned_head_repo(pr: dict, repo: str) -> str:
    author = pr.get("author")
    author_login = login(author.get("login") if isinstance(author, dict) else None)
    viewer = login(read("gh", "api", "user", "--jq", ".login").strip())
    # The owner and machine user act for the same operator on bestdan repos.
    if author_login != viewer and not (
        repo.split("/")[0].lower() == "bestdan"
        and {author_login, viewer} == {"bestdan", "bestdan-bot"}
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
    if name != repo.lower() and name.split("/")[0] != author_login:
        raise Blocked("foreign-head-repo")
    return name


def matches_github_repo(url: str, repo: str) -> bool:
    return (
        re.fullmatch(
            r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
            + re.escape(repo)
            + r"(?:\.git)?",
            url,
            re.IGNORECASE,
        )
        is not None
    )


def base_fetch_remote(repo: str) -> str:
    matches = []
    for remote in read("git", "remote").splitlines():
        url = read("git", "remote", "get-url", "--", remote).strip()
        if matches_github_repo(url, repo):
            matches.append(remote)
    if len(matches) != 1:
        raise Blocked("ambiguous-base-remote" if matches else "missing-base-remote")
    return matches[0]


def require_checkout(args: argparse.Namespace, branch: str, head_repo: str) -> None:
    git = ("git", "--no-replace-objects")
    if read(*git, "branch", "--show-current").strip() != branch:
        raise Blocked("wrong-branch")
    head = read(*git, "rev-parse", "HEAD").strip()
    if args.phase == "push":
        parents = read(*git, "rev-list", "--parents", "-n", "1", "HEAD").split()
        if head != args.fix_commit or parents != [args.fix_commit, args.head]:
            raise Blocked("unexpected-fix-commit")
    elif head != args.head:
        raise Blocked("checkout-head-moved")
    urls = read(
        *git, "remote", "get-url", "--push", "--all", "--", args.remote
    ).splitlines()
    if len(urls) != 1 or not matches_github_repo(urls[0], head_repo):
        raise Blocked("wrong-head-remote")
    if not args.with_edits and read(
        *git,
        "--no-optional-locks",
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--ignore-submodules=none",
    ):
        raise Blocked("dirty-checkout")


def check(args: argparse.Namespace) -> str:
    if args.mode == "local":
        return ""
    fields = "state,headRefOid,headRefName,baseRefOid,baseRefName"
    if args.mode == "default":
        fields += ",author,headRepository"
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
    if args.mode == "default":
        head_repo = owned_head_repo(pr, args.repo)
        branch = pr.get("headRefName")
        if not isinstance(branch, str) or not branch or branch != args.branch:
            raise Blocked("unexpected-head-branch")
        if args.phase == "base-target":
            return f" base-remote={base_fetch_remote(args.repo)}"
        if args.phase not in ("prepare", "publish"):
            require_checkout(args, branch, head_repo)
            if state == "MERGED":
                raise Blocked("merged")
    return ""


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "phase",
        choices=("prepare", "dispatch", "fix", "push", "publish", "base-target"),
    )
    parser.add_argument(
        "--mode", required=True, choices=("default", "local", "post", "read-only")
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
    parser.add_argument(
        "--remote", default="origin", help="Remote for the PR head repository"
    )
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
        if args.phase in ("prepare", "dispatch") and not args.base:
            parser.error(f"{args.phase} requires a full --base SHA")
    if args.phase in ("fix", "push") and args.mode not in ("default", "local"):
        parser.error("fix and push checks are for editable modes")
    if args.with_edits and args.phase != "fix":
        parser.error("--with-edits is for later fix checks only")
    if args.phase == "publish" and args.mode not in ("default", "post"):
        parser.error("publish is for default and explicit post modes")
    if args.phase == "base-target" and args.mode != "default":
        parser.error("base-target requires default mode")
    if not args.remote or args.remote.startswith("-"):
        parser.error("invalid --remote")
    if (
        args.mode == "default"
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
