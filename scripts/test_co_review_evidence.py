#!/usr/bin/env python3
"""Hermetic tests for the co-review evidence record.

Writes a record with co-review-stamp.py --evidence and reads it back with
co-review-evidence.py, both against one in-memory comment thread (the FakeGh
from test_co_review_stamp.py), so the round trip covers the real body format
rather than a copy of it.
"""

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot load {path}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stamp_tests = _load(
    "test_co_review_stamp", ROOT / "scripts" / "test_co_review_stamp.py"
)
stamp_mod = _load("co_review_stamp_w", ROOT / "scripts" / "co-review-stamp.py")
reader_mod = _load("co_review_evidence", ROOT / "scripts" / "co-review-evidence.py")
FakeGh = stamp_tests.FakeGh
REPO, PR = stamp_tests.REPO, stamp_tests.PR
HEAD_A, HEAD_B = stamp_tests.HEAD_A, stamp_tests.HEAD_B


OMITTED = {
    "path": "uv.lock",
    "additions": 956,
    "deletions": 887,
    "sha256": "9" * 64,
    "blob": "401ae6794",
}


def run_evidence(argv, stdin=""):
    """Run co-review-evidence.py's main in-process, as the CLI would.

    Returns (returncode, stdout, stderr). A parser.error exit is returncode 2,
    as it would be for the process.
    """
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "stdin", io.StringIO(stdin)):
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = reader_mod.main(argv)
            except SystemExit as exc:
                code = exc.code
    return subprocess.CompletedProcess(argv, code, out.getvalue(), err.getvalue())


def record(head=HEAD_A, **overrides):
    rec = {
        "head": head,
        "unresolved_findings": 1,
        "verification_open": 0,
        "consult_calls": [{"confidence": 80, "kind": "technical"}],
        "next_round": "no further round",
    }
    rec.update(overrides)
    return rec


class RollUpTests(unittest.TestCase):
    def run_roll_up(self, stage, findings, *, post=False):
        argv = ["roll-up", "--stage", str(stage), *(["--post"] if post else [])]
        return run_evidence(argv, stdin=json.dumps(findings))

    def test_dispositions_and_verdicts(self):
        cases = [
            (9, [], False, {"verdict": "pass"}),
            (9, [("blocking", "fixed")], False, {"verdict": "pass"}),
            (9, [("blocking", "deferred")], False, {"verdict": "blocking"}),
            (
                9,
                [("blocking", "fixed"), ("if-minor", "deferred")],
                False,
                {"verdict": "pass with suggestions"},
            ),
            (
                11,
                [("blocking", "posted")],
                True,
                {"verdict": "blocking", "event": "REQUEST_CHANGES"},
            ),
            (
                11,
                [
                    ("blocking", "dropped"),
                    ("blocking", "deferred"),
                    ("non-blocking", "posted"),
                ],
                True,
                {"verdict": "pass with suggestions", "event": "APPROVE"},
            ),
        ]
        for stage, entries, post, expected in cases:
            with self.subTest(stage=stage, entries=entries):
                findings = [
                    {"decoration": decoration, "disposition": disposition}
                    for decoration, disposition in entries
                ]
                result = self.run_roll_up(stage, findings, post=post)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), expected)

    def test_invalid_finding_exits_without_verdict(self):
        # The one case run as a process: it pins the CLI's exit code and streams.
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "co-review-evidence.py"),
                "roll-up",
                "--stage",
                "11",
                "--post",
            ],
            input=json.dumps([{"disposition": "posted"}]),
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("finding 1", result.stderr)


class ReviewPayloadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.body = self.tmp / "body.md"
        self.body.write_text("Looks good; two suggestions inline.\n")
        self.comments = self.tmp / "comments.json"
        self.comments.write_text(
            json.dumps([{"path": "a.py", "line": 3, "body": "suggestion: x"}])
        )
        self.out = self.tmp / "review.json"

    def run_payload(self, entries, *extra):
        findings = self.tmp / "findings.json"
        findings.write_text(
            json.dumps(
                [
                    {"decoration": decoration, "disposition": disposition}
                    for decoration, disposition in entries
                ]
            )
        )
        command = [
            "review-payload",
            "--findings",
            str(findings),
            "--body",
            str(self.body),
            "--comments",
            str(self.comments),
            "--commit",
            HEAD_A,
            "--out",
            str(self.out),
            *extra,
        ]
        return run_evidence(command)

    def test_event_is_the_rolled_up_verdict(self):
        cases = [
            ([], "APPROVE"),
            ([("non-blocking", "posted"), ("if-minor", "posted")], "APPROVE"),
            ([("blocking", "dropped"), ("non-blocking", "posted")], "APPROVE"),
            ([("blocking", "posted")], "REQUEST_CHANGES"),
        ]
        for entries, event in cases:
            with self.subTest(entries=entries):
                result = self.run_payload(entries)
                self.assertEqual(result.returncode, 0, result.stderr)
                payload = json.loads(self.out.read_text())
                self.assertEqual(payload["event"], event)
                self.assertEqual(payload["commit_id"], HEAD_A)
                self.assertEqual(payload["comments"][0]["path"], "a.py")
                self.assertIn("two suggestions", payload["body"])

    def test_user_flip_between_verdicts_is_kept(self):
        result = self.run_payload(
            [("non-blocking", "posted")], "--event", "REQUEST_CHANGES"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.out.read_text())["event"], "REQUEST_CHANGES")
        self.assertEqual(
            json.loads(result.stdout),
            {"event": "REQUEST_CHANGES", "rolled_up": "APPROVE"},
        )

    def test_comment_is_refused_without_the_users_request(self):
        result = self.run_payload([("non-blocking", "posted")], "--event", "COMMENT")
        self.assertEqual(result.returncode, 2)
        self.assertIn("refusing a COMMENT review", result.stderr)
        self.assertFalse(self.out.exists())

    def test_comment_passes_when_the_user_asked_for_it(self):
        result = self.run_payload(
            [("non-blocking", "posted")],
            "--event",
            "COMMENT",
            "--comment-requested-by-user",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.out.read_text())["event"], "COMMENT")

    def test_comment_flag_without_comment_event_is_refused(self):
        result = self.run_payload(
            [("non-blocking", "posted")], "--comment-requested-by-user"
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("applies only with --event COMMENT", result.stderr)
        self.assertFalse(self.out.exists())

    def test_malformed_inputs_write_nothing(self):
        cases = [
            ("comments", json.dumps([{"path": "a.py", "line": "3", "body": "x"}])),
            ("comments", json.dumps({"path": "a.py"})),
            ("comments", json.dumps([{"path": "a.py", "line": 0, "body": "x"}])),
            ("body", "  \n"),
        ]
        for name, content in cases:
            with self.subTest(name=name, content=content):
                (self.comments if name == "comments" else self.body).write_text(content)
                result = self.run_payload([("non-blocking", "posted")])
                self.assertEqual(result.returncode, 2)
                self.assertFalse(self.out.exists())
                self.setUp()

    def test_short_commit_is_refused(self):
        result = self.run_payload([], "--commit", "abc1234")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--commit", result.stderr)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGh()
        for mod in (stamp_mod, reader_mod.stamp):
            orig = mod.run_gh
            mod.run_gh = self.fake.run_gh
            self.addCleanup(setattr, mod, "run_gh", orig)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, rec, head=HEAD_A, summary="claude ✅ — 1 finding"):
        path = self.tmp / "evidence.json"
        path.write_text(json.dumps(rec))
        return self.write_file(path, head, summary)

    def write_file(self, path, head=HEAD_A, summary="claude ✅ — 1 finding"):
        out, err = io.StringIO(), io.StringIO()
        argv = ["--repo", REPO, "--pr", str(PR), "--head", head, "--summary", summary]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stamp_mod.main([*argv, "--evidence", str(path)])
        return code, out.getvalue(), err.getvalue()

    def build(self, findings, *, calls=None, extra=()):
        findings_path = self.tmp / "findings.json"
        findings_path.write_text(json.dumps(findings))
        calls_path = self.tmp / "consult-calls.json"
        calls_path.write_text(json.dumps([] if calls is None else calls))
        return run_evidence(
            [
                "build",
                "--head",
                HEAD_A,
                "--findings",
                str(findings_path),
                "--consult-calls",
                str(calls_path),
                "--verification-open",
                "2",
                "--next-round",
                "another round",
                "--out",
                str(self.tmp / "evidence.json"),
                *extra,
            ]
        )

    def test_build_stamp_round_trip(self):
        metadata = self.tmp / "reviewer-diff.json"
        metadata.write_text(
            json.dumps({"omitted": [OMITTED], "kept": 1, "out": "diff"})
        )
        findings = [
            {"verdict": verdict, "disposition": disposition, "decoration": "blocking"}
            for verdict, disposition in [
                ("high", "fixed"),
                ("medium", "deferred"),
                ("medium", "dropped"),
                ("wrong", "dropped"),
                ("high", "posted"),
            ]
        ]
        calls = [{"confidence": 0, "kind": "stack"}]
        result = self.build(
            findings,
            calls=calls,
            extra=("--reviewer-diff", str(metadata), "--post-release", "1"),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.write_file(self.tmp / "evidence.json")[0], 0)
        self.assertEqual(
            reader_mod.read_evidence(REPO, PR, HEAD_A),
            record(
                unresolved_findings=3,
                verification_open=2,
                consult_calls=calls,
                next_round="another round",
                post_release=1,
                generated_omitted=[OMITTED],
            ),
        )

    def test_only_blocking_findings_count_as_unresolved(self):
        # Non-blocking and if-minor findings are optional by
        # definition, so leaving one unfixed never holds the lander.
        findings = [
            {"verdict": verdict, "disposition": disposition, "decoration": decoration}
            for verdict, disposition, decoration in [
                ("high", "deferred", "non-blocking"),
                ("medium", "dropped", "if-minor"),
                ("high", "posted", "if-minor"),
                ("medium", "dropped", "blocking"),
                ("high", "fixed", "blocking"),
            ]
        ]
        result = self.build(findings)
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = json.loads((self.tmp / "evidence.json").read_text())
        self.assertEqual(evidence["unresolved_findings"], 1)
        self.assertEqual(len(reader_mod.optional_findings(findings)), 3)

    def test_build_omits_empty_optional_fields(self):
        for extra in (
            (),
            ("--reviewer-diff", str(self.tmp / "empty.json"), "--post-release", "0"),
        ):
            (self.tmp / "empty.json").write_text('{"omitted": []}')
            result = self.build([], extra=extra)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                json.loads((self.tmp / "evidence.json").read_text()),
                record(
                    unresolved_findings=0,
                    verification_open=2,
                    consult_calls=[],
                    next_round="another round",
                ),
            )

    def test_bad_build_inputs_preserve_previous_evidence(self):
        output = self.tmp / "evidence.json"
        output.write_text("previous record")
        metadata = self.tmp / "invalid.json"
        metadata.write_text('{"omitted": null}')
        invalid_entry = self.tmp / "invalid-entry.json"
        invalid_entry.write_text('{"omitted": [{}]}')
        malformed = self.tmp / "malformed.json"
        malformed.write_text("[")
        duplicate = self.tmp / "duplicate.json"
        duplicate.write_text(
            '[{"verdict":"high","decoration":"blocking","disposition":"deferred","disposition":"fixed"}]'
        )
        finding = {
            "verdict": "medium",
            "decoration": "blocking",
            "disposition": "deferred",
        }
        for findings, calls, extra in [
            ({}, [], ()),
            ([dict(finding, verdict=[])], [], ()),
            ([dict(finding, decoration="other")], [], ()),
            ([dict(finding, disposition="other")], [], ()),
            ([dict(finding, reviewer="agent")], [], ()),
            ([{"decoration": "blocking", "disposition": "fixed"}], [], ()),
            ([], {}, ()),
            ([], [{"confidence": True, "kind": "technical"}], ()),
            ([], [], ("--findings", str(malformed))),
            ([], [], ("--findings", str(duplicate))),
            ([], [], ("--head", "abc")),
            ([], [], ("--verification-open", "-1")),
            ([], [], ("--post-release", "-1")),
            ([], [], ("--next-round", "maybe")),
            ([], [], ("--reviewer-diff", str(metadata))),
            ([], [], ("--reviewer-diff", str(invalid_entry))),
        ]:
            with self.subTest(findings=findings, calls=calls, extra=extra):
                result = self.build(findings, calls=calls, extra=extra)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(output.read_text(), "previous record")

    def read(self, head=HEAD_A):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = reader_mod.main(["--repo", REPO, "--pr", str(PR), "--head", head])
        return code, out.getvalue(), err.getvalue()

    def test_round_trip(self):
        rec = record()
        code, out, _ = self.write(rec)
        self.assertEqual(code, 0, out)
        code, out, _ = self.read()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), rec)

    def test_a_record_for_another_head_reads_as_absent(self):
        self.write(record())
        code, out, err = self.read(head=HEAD_B)
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertIn("no record", err)

    def test_no_stamp_reads_as_absent(self):
        self.assertEqual(self.read()[0], 3)

    def test_a_stamp_without_evidence_reads_as_absent(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            stamp_mod.main(
                ["--repo", REPO, "--pr", str(PR), "--head", HEAD_A, "--summary", "s"]
            )
        self.assertEqual(self.read()[0], 3)

    def test_restamping_without_evidence_drops_the_record(self):
        self.write(record())
        with contextlib.redirect_stdout(io.StringIO()):
            stamp_mod.main(
                ["--repo", REPO, "--pr", str(PR), "--head", HEAD_A, "--summary", "s"]
            )
        self.assertEqual(self.read()[0], 3)
        self.assertEqual(len(self.fake.stamps()), 1)

    def test_the_stamp_marker_stays_first_for_the_fleet_parser(self):
        self.write(record())
        body = self.fake.stamps()[0]["body"]
        self.assertTrue(body.startswith(f"<!-- co-review-stamp v1 head={HEAD_A} -->\n"))
        self.assertEqual(stamp_tests.stamped_head(body), HEAD_A)

    def test_another_accounts_record_is_ignored(self):
        body = stamp_mod.stamp_body(HEAD_A, "x", record())
        self.fake.comments.append({"id": 7, "login": "someone", "body": body})
        self.assertEqual(self.read()[0], 3)

    def test_the_repo_owners_record_is_read(self):
        # The owner ran the round; a bot account is landing it.
        body = stamp_mod.stamp_body(HEAD_A, "x", record())
        self.fake.comments.append({"id": 7, "login": REPO.split("/")[0], "body": body})
        code, out, _ = self.read()
        self.assertEqual((code, json.loads(out)), (0, record()))

    def test_own_record_for_the_head_wins_over_the_owners(self):
        owner = REPO.split("/")[0]
        theirs = stamp_mod.stamp_body(HEAD_A, "x", record(unresolved_findings=3))
        self.fake.comments.append({"id": 5, "login": owner, "body": theirs})
        self.write(record(unresolved_findings=0))
        code, out, _ = self.read()
        self.assertEqual((code, json.loads(out)), (0, record(unresolved_findings=0)))

    def test_the_owners_login_matches_whatever_case_the_repo_is_typed_in(self):
        owner, name = REPO.split("/")
        body = stamp_mod.stamp_body(HEAD_A, "x", record())
        self.fake.comments.append({"id": 7, "login": owner, "body": body})
        out, err = io.StringIO(), io.StringIO()
        argv = ["--repo", f"{owner.upper()}/{name}", "--pr", str(PR), "--head", HEAD_A]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = reader_mod.main(argv)
        self.assertEqual((code, json.loads(out.getvalue())), (0, record()))

    def test_the_owners_record_counts_when_own_stamp_is_for_another_head(self):
        self.write(record(head=HEAD_B), head=HEAD_B)
        owner = REPO.split("/")[0]
        body = stamp_mod.stamp_body(HEAD_A, "x", record())
        self.fake.comments.append({"id": 9999, "login": owner, "body": body})
        code, out, _ = self.read()
        self.assertEqual((code, json.loads(out)), (0, record()))

    def test_an_unreadable_record_is_exit_1(self):
        body = (
            stamp_mod.stamp_body(HEAD_A, "x")
            + "\n<!-- co-review-evidence v1\n{not json\n-->"
        )
        self.fake.comments.append({"id": 7, "login": "me", "body": body})
        code, _, err = self.read()
        self.assertEqual(code, 1)
        self.assertIn("unreadable evidence record", err)

    def test_invalid_records_are_refused_before_gh(self):
        cases = [
            ("wrong head", record(head=HEAD_B)),
            ("missing key", {k: v for k, v in record().items() if k != "next_round"}),
            ("extra key", record(extra=1)),
            ("negative count", record(unresolved_findings=-1)),
            ("bool count", record(verification_open=True)),
            ("negative post_release", record(post_release=-1)),
            ("bad kind", record(consult_calls=[{"confidence": 90, "kind": "vibes"}])),
            (
                "confidence over 100",
                record(consult_calls=[{"confidence": 101, "kind": "stack"}]),
            ),
            ("bad next_round", record(next_round="maybe")),
            ("carried from itself", record(carried_from=HEAD_A)),
            ("carried from a short sha", record(carried_from="abc1234")),
            ("generated_omitted not a list", record(generated_omitted={})),
            (
                "generated_omitted short sha256",
                record(generated_omitted=[dict(OMITTED, sha256="abc")]),
            ),
            (
                "generated_omitted missing key",
                record(
                    generated_omitted=[
                        {k: v for k, v in OMITTED.items() if k != "blob"}
                    ]
                ),
            ),
        ]
        for name, rec in cases:
            with self.subTest(name=name):
                with self.assertRaises(SystemExit) as cm:
                    self.write(rec)
                self.assertEqual(cm.exception.code, 2)
        self.assertEqual(self.fake.calls, [])

    def test_a_carried_record_round_trips(self):
        rec = record(carried_from=HEAD_B, post_release=1, generated_omitted=[OMITTED])
        self.assertEqual(self.write(rec)[0], 0)
        self.assertEqual(reader_mod.read_evidence(REPO, PR, HEAD_A), rec)

    def test_a_valid_json_but_malformed_record_is_exit_1(self):
        for block in ("{}", "[]"):
            with self.subTest(block=block):
                self.fake.comments = [
                    {
                        "id": 7,
                        "login": "me",
                        "body": stamp_mod.stamp_body(HEAD_A, "x")
                        + f"\n<!-- co-review-evidence v1\n{block}\n-->",
                    }
                ]
                code, _, err = self.read()
                self.assertEqual(code, 1)
                self.assertIn("unreadable evidence record", err)

    def test_a_record_under_another_heads_marker_reads_as_absent(self):
        # The marker names HEAD_B, while the record claims HEAD_A.
        body = (
            stamp_mod.stamp_body(HEAD_B, "x")
            + "\n<!-- co-review-evidence v1\n"
            + json.dumps(record())
            + "\n-->"
        )
        self.fake.comments.append({"id": 7, "login": "me", "body": body})
        self.assertEqual(self.read()[0], 3)

    def test_the_reader_uses_the_oldest_stamp_as_the_writer_does(self):
        self.fake.comments = [
            {"id": 5, "login": "me", "body": stamp_mod.stamp_body(HEAD_A, "x")},
            {
                "id": 9,
                "login": "me",
                "body": stamp_mod.stamp_body(HEAD_A, "x", record()),
            },
        ]
        self.assertEqual(self.read()[0], 3)

    def test_a_missing_or_non_json_evidence_file_is_a_usage_error(self):
        bad = self.tmp / "bad.json"
        bad.write_text("not json")
        for path in (self.tmp / "missing.json", bad):
            with self.subTest(path=path.name):
                argv = [
                    "--repo",
                    REPO,
                    "--pr",
                    str(PR),
                    "--head",
                    HEAD_A,
                    "--summary",
                    "s",
                ]
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        stamp_mod.main([*argv, "--evidence", str(path)])
                self.assertEqual(cm.exception.code, 2)
        self.assertEqual(self.fake.calls, [])

    def test_a_gh_failure_is_exit_1(self):
        self.fake.fail_on = "GET"
        code, _, err = self.read()
        self.assertEqual(code, 1)
        self.assertTrue(err.startswith("co-review-evidence: "), err)

    def test_a_bad_head_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                reader_mod.main(["--repo", REPO, "--pr", "1", "--head", "abc"])
        self.assertEqual(cm.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
