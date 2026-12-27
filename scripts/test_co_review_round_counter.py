#!/usr/bin/env python3
"""Tests for co-review-round-counter.py, over transcripts built in a temp dir."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).resolve().parent / "co-review-round-counter.py"
_spec = importlib.util.spec_from_file_location("co_review_round_counter", SCRIPT)
assert _spec is not None and _spec.loader is not None, f"cannot load {SCRIPT}"
counter = importlib.util.module_from_spec(_spec)
sys.modules["co_review_round_counter"] = counter
_spec.loader.exec_module(counter)

# Dated long before co-review. The counter reads any run ID an agent types, so one
# copied from here into a probe must not fall inside a week that is measured.
ONE = "2001-12-20T10-00-00Z-aaaa"
TWO = "2001-12-20T12-00-00Z-bbbb"
REC = "python3 /p/scripts/co-review-record-inputs.py"
HOOK = "PreToolUse:Bash hook error: [guard]: refused"
NO_RESULT = "<the transcript holds no result for this call>"

Step = tuple[str, str, bool]


def ok(command: str, text: str = "") -> Step:
    return command, text, False


def refused(command: str, text: str = HOOK) -> Step:
    return command, text, True


def init(run: str) -> Step:
    return ok(f"{REC} init --run-id {run} --repo o/r", f"INPUTS: initialised {run}")


def finish(run: str) -> Step:
    return ok(
        f"{REC} finish --run-id {run} --record-only",
        f"RECORDED: 1 findings, 2 reviewers\nINPUTS: built {run}",
    )


class CounterTest(unittest.TestCase):
    def setUp(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.projects = Path(holder.name)

    def write(self, name: str, steps: list[Step], prefix: str = "") -> None:
        """A transcript whose tool-use IDs are <prefix or name>-<position>."""
        lines = []
        for index, (command, text, is_error) in enumerate(steps):
            tool_id = f"{prefix or name}-{index}"
            blocks: list[dict[str, Any]] = [
                {
                    "type": "tool_use",
                    "id": tool_id,
                    "name": "Bash",
                    "input": {"command": command},
                },
                {
                    "type": "tool_result",
                    "tool_use_id": tool_id,
                    "content": text,
                    "is_error": is_error,
                },
            ]
            if text == NO_RESULT:
                blocks.pop()
            lines += [json.dumps({"message": {"content": [b]}}) for b in blocks]
        path = self.projects / "project" / f"{name}.jsonl"
        path.parent.mkdir(exist_ok=True)
        path.write_text("\n".join(lines) + "\n")

    def run_main(self, *extra: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = counter.main(
                ["--since", "2001-12-20", "--until", "2001-12-20", "--jobs", "1"]
                + ["--projects", str(self.projects), *extra]
            )
        return code, out.getvalue(), err.getvalue()

    def summary(self) -> dict[str, Any]:
        code, out, err = self.run_main("--json")
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_completed_and_abandoned_rounds_are_apart(self) -> None:
        self.write("a", [init(ONE), finish(ONE), init(TWO)])
        self.assertEqual(
            self.summary()["rounds"], {"started": 2, "completed": 1, "abandoned": 1}
        )

    def test_the_run_id_is_read_from_the_output_when_a_variable_holds_it(self) -> None:
        held = "R=/p/scripts/co-review-record-inputs.py; python3 $R init --run-id $I"
        self.write("a", [ok(held, f"INPUTS: initialised {ONE}")])
        self.assertEqual(self.summary()["rounds"]["started"], 1)

    def test_an_init_with_no_visible_output_counts_only_if_it_ran(self) -> None:
        command = f"{REC} init --run-id {{}} --repo o/r"
        self.write(
            "a",
            [
                ok(command.format(ONE)),
                refused(command.format(TWO)),
                ok(
                    command.format("2001-12-20T13-00-00Z-cccc") + " || true",
                    "co-review-record-inputs: --head-sha must be full",
                ),
            ],
        )
        self.assertEqual(self.summary()["rounds"]["started"], 1)

    def test_driver_rounds_count_from_prepare_and_record(self) -> None:
        driver = "python3 /p/scripts/co-review-round.py"
        reply = '{"result": "%s", "next": "x", "run": "%s"}'
        self.write(
            "a",
            [
                ok(f"{driver} prepare 7", '{"result": "ask", "next": "which?"}'),
                ok(f"{driver} prepare 7 --yes", reply % ("ok", ONE)),
                ok(f"{driver} record --run {ONE}", reply % ("ok", ONE)),
                ok(f"{driver} prepare 8", reply % ("ok", TWO)),
                ok(f"{driver} record --run {TWO}", reply % ("stop", TWO)),
            ],
        )
        summary = self.summary()
        self.assertEqual(
            summary["rounds"], {"started": 2, "completed": 1, "abandoned": 1}
        )
        # Three for the first round, with its question, and two for the second.
        self.assertEqual(summary["commands_per_round"]["median"], 2.5)

    def test_a_whole_driver_round_with_a_fix_counts_every_command(self) -> None:
        driver = "python3 /p/scripts/co-review-round.py"
        reply = f'{{"result": "ok", "run_id": "{ONE}"}}'
        push = "git push --no-follow-tags --force-with-lease=refs/heads/x:a -- o b:c"
        names = ("launch", "collect", "record", "fix-check", "fix-check", "push")
        phases = [ok(f"{driver} {name} --run {ONE}", reply) for name in names]
        steps = [ok(f"{driver} prepare 7", reply), *phases, ok(push)]
        # A round that is lost before `close` keeps the push it made.
        self.write("a", steps)
        self.assertEqual(self.summary()["commands_per_round"]["median"], 8)
        closing = [
            ok(f"{driver} close --run {ONE}", reply),
            ok("/p/scripts/land-pr-shadow.sh 7 --repo o/r"),
            ok("git push origin later-work"),
        ]
        self.write("a", [*steps, *closing])
        summary = self.summary()
        self.assertEqual(summary["commands_per_round"]["median"], 10)
        self.assertEqual(summary["rounds"]["completed"], 1)

    def test_a_post_round_counts_the_review_it_posts(self) -> None:
        driver = "python3 /p/scripts/co-review-round.py"
        reply = f'{{"result": "ok", "run_id": "{ONE}"}}'
        before = ("prepare", "launch", "collect", "record", "fix-check", "post", "post")
        steps = [ok(f"{driver} {name} --run {ONE}", reply) for name in before]
        # A round that is lost before `close` keeps both `post` calls.
        self.write("a", steps)
        self.assertEqual(self.summary()["commands_per_round"]["median"], 7)
        steps.append(
            ok(
                "gh api repos/o/r/pulls/7/reviews --method POST --input /h/.claude/co-review-input/review.x.json"
            )
        )
        self.write("a", [*steps, ok(f"{driver} close --run {ONE}", reply)])
        self.assertEqual(self.summary()["commands_per_round"]["median"], 9)

    def test_a_round_found_by_its_pr_keeps_the_command_that_found_it(self) -> None:
        reply = f'{{"result": "ok", "run_id": "{ONE}"}}'
        driver = "python3 /p/scripts/co-review-round.py"
        self.write("a", [ok(f"{driver} prepare 7", reply)])
        self.write(
            "b",
            [
                ok(f"{driver} next --pr 7", reply),
                ok(f"{driver} close --run {ONE}", reply),
            ],
        )
        self.assertEqual(self.summary()["commands_per_round"]["median"], 3)

    def test_a_deleted_transcript_is_skipped_and_reported(self) -> None:
        self.write("a", [init(ONE)])
        gone = self.projects / "project" / "gone.jsonl"
        gone.symlink_to(self.projects / "nowhere")
        self.assertEqual(self.summary()["transcripts_gone"], 1)
        self.assertIn("deleted before they were read: 1", self.run_main()[1])

    def test_a_driver_held_in_a_variable_is_recognised(self) -> None:
        held = 'D=/p/scripts/co-review-round.py; python3 "$D"'
        reply = f'{{"result": "ok", "run": "{ONE}"}}'
        self.write(
            "a",
            [
                ok(f"{held} prepare 7", reply),
                ok(f"{held} record --run $R", reply),
            ],
        )
        self.assertEqual(
            self.summary()["rounds"], {"started": 1, "completed": 1, "abandoned": 0}
        )

    def test_a_driver_phase_may_follow_a_line_continuation(self) -> None:
        reply = f'{{"result": "ok", "run": "{ONE}"}}'
        driver = "python3 /p/scripts/co-review-round.py \\\n  "
        self.write(
            "a",
            [
                ok(f"{driver}prepare 7", reply),
                ok(f"{driver}record --run {ONE}", reply),
            ],
        )
        self.assertEqual(
            self.summary()["rounds"], {"started": 1, "completed": 1, "abandoned": 0}
        )

    def test_a_call_with_no_result_did_not_succeed(self) -> None:
        self.write(
            "a",
            [
                init(ONE),
                ok("git push", NO_RESULT),
                ok("git push"),
                finish(ONE),
                ok(f"{REC} init --run-id {TWO} --repo o/r", NO_RESULT),
            ],
        )
        summary = self.summary()
        self.assertEqual(summary["rounds"]["started"], 1)
        # init, both pushes and finish: the unanswered push is not the last.
        self.assertEqual(summary["commands_per_round"]["median"], 4)

    def test_a_resumed_round_keeps_its_own_commands(self) -> None:
        resumed = ok(f"{REC} init --run-id {ONE}", f"INPUTS: resumed {ONE}")
        self.write("a", [init(ONE)])
        self.write("b", [resumed, finish(ONE)])
        summary = self.summary()
        self.assertEqual(
            summary["rounds"], {"started": 1, "completed": 1, "abandoned": 0}
        )
        self.assertEqual(summary["commands_per_round"]["median"], 3)

    def test_a_driver_round_resumed_elsewhere_keeps_its_commands(self) -> None:
        reply = f'{{"result": "ok", "run": "{ONE}"}}'
        driver = "python3 /p/scripts/co-review-round.py"
        self.write("a", [ok(f"{driver} prepare 7", reply)])
        self.write(
            "b",
            [
                refused(f"{driver} next --run {ONE}"),
                ok(f"{driver} collect --run {ONE}", reply),
                ok(f"{driver} record --run {ONE}", reply),
            ],
        )
        summary = self.summary()
        self.assertEqual(
            summary["rounds"], {"started": 1, "completed": 1, "abandoned": 0}
        )
        self.assertEqual(summary["commands_per_round"]["median"], 4)
        self.assertEqual(summary["refused"]["commands"], 1)

    def test_a_driver_phase_that_names_a_run_starts_no_round(self) -> None:
        driver = "python3 /p/scripts/co-review-round.py"
        self.write("a", [ok(f"{driver} next --run {ONE}", '{"result": "ok"}')])
        self.assertEqual(self.run_main()[0], 1)

    def test_a_resumed_init_alone_starts_no_round(self) -> None:
        self.write("a", [ok(f"{REC} init --run-id {ONE}", f"INPUTS: resumed {ONE}")])
        self.assertEqual(self.run_main()[0], 1)

    def test_a_driver_question_that_names_a_run_starts_nothing(self) -> None:
        asked = f'{{"result": "ask", "next": "resume {TWO}?"}}'
        self.write(
            "a",
            [init(ONE), ok("python3 /p/scripts/co-review-round.py prepare 7", asked)],
        )
        self.assertEqual(self.summary()["rounds"]["started"], 1)

    def test_a_visible_finish_is_enough_to_start_a_round(self) -> None:
        self.write("a", [ok("python3 $REC finish --run-id $R", finish(ONE)[1])])
        self.assertEqual(
            self.summary()["rounds"], {"started": 1, "completed": 1, "abandoned": 0}
        )

    def test_a_build_or_a_silent_finish_completes_nothing(self) -> None:
        self.write(
            "a",
            [
                init(ONE),
                ok(f"{REC} build --run-id {ONE}", f"INPUTS: built {ONE} (2 files)"),
                ok(f"{REC} finish --run-id {ONE} --record-only"),
            ],
        )
        self.assertEqual(self.summary()["rounds"]["completed"], 0)

    def test_only_the_git_subcommand_is_a_push(self) -> None:
        for command in (
            "git stash push -u",
            'git commit -m "stop the push"',
            "git log --grep push",
        ):
            self.assertIsNone(counter.PUSH_RE.search(command), command)
        for command in (
            "git push",
            "git -C /x push origin HEAD",
            'git -C "/a b" --no-pager push',
            "git -c a.b=c push",
            "git commit -m x && git push",
        ):
            self.assertIsNotNone(counter.PUSH_RE.search(command), command)

    def test_a_long_option_list_is_searched_quickly(self) -> None:
        # Both take over a second each if an option can match in two ways.
        for options in ("--ab " * 22, "-C -C " * 16):
            began = time.perf_counter()
            self.assertIsNone(counter.PUSH_RE.search(f"git {options}log"))
            self.assertLess(time.perf_counter() - began, 0.5)

    def test_commands_push_and_launches(self) -> None:
        launch = (
            f'date +%s > "$HOME/.claude/co-review-input/codex.{ONE}.time"; '
            f'codex exec > "$HOME/.claude/co-review-input/codex.{ONE}.out" 2> e; date'
        )
        self.write(
            "a",
            [
                ok("rg thing src"),
                ok("/p/scripts/coreview-config-dir.sh"),
                init(ONE),
                ok(launch),
                ok("just check"),
                finish(ONE),
                ("git push -u origin HEAD", "rejected", True),
                ok("git push -u origin HEAD"),
                ok("git push"),
                ok(f"python3 /p/scripts/co-review-stamp.py --run {ONE}"),
                ok("git push origin later-work"),
            ],
        )
        summary = self.summary()
        # config, init, finish, the failed push, the push that landed, stamp.
        self.assertEqual(summary["commands_per_round"]["median"], 6)
        self.assertEqual(summary["cli_launches"], {"total": 1, "rounds_with_one": 1})

    def test_only_a_stopped_command_is_a_refusal(self) -> None:
        self.write(
            "a",
            [
                refused(
                    "gh pr view 1 --json headRefOid > $D/m; coreview-config-dir.sh"
                ),
                refused(
                    "/p/scripts/coreview-preflight.sh", "Permission for this action"
                ),
                ("/p/scripts/coreview-preflight.sh", "Exit code 1\naction=stop", True),
                init(ONE),
                refused("/p/scripts/co-review-args.py --config $C"),
                refused("python3 /p/scripts/co-review-status.py --state pending"),
                finish(ONE),
                init(TWO),
                finish(TWO),
            ],
        )
        summary = self.summary()
        self.assertEqual(
            summary["refused"],
            {
                "commands": 4,
                "by_source": {"auto mode or permission rule": 1, "hook": 3},
                "rounds": 1,
                "share_of_rounds": 0.5,
            },
        )
        # The argument rerun after the start is launch's work, not prepare's.
        self.assertEqual(
            summary["refused_prepare"], {"commands": 3, "per_round": 1.5, "rounds": 1}
        )

    def test_a_permission_decision_marks_a_refusal_with_unknown_text(self) -> None:
        record = {"permissionDecision": {"decision": "reject"}}
        self.assertEqual(counter.refusal_source(record, "No.", True), "other")
        self.assertEqual(counter.refusal_source({}, "Exit code 1", True), "")

    def test_a_round_takes_its_own_opening_and_no_older_work(self) -> None:
        opening = ok("/p/scripts/coreview-config-dir.sh")
        self.write(
            "a",
            [opening]
            + [ok("ls")] * (counter.OPENING_GAP + 1)
            + [opening, init(ONE), finish(ONE), opening, init(TWO), finish(TWO)],
        )
        self.assertEqual(self.summary()["commands_per_round"], {"median": 3, "p90": 3})

    def test_a_forked_transcript_is_not_counted_twice(self) -> None:
        steps = [init(ONE), finish(ONE)]
        self.write("a", steps, prefix="shared")
        self.write("b", [*steps, init(TWO)], prefix="shared")
        summary = self.summary()
        self.assertEqual(summary["rounds"]["started"], 2)
        self.assertEqual(summary["commands_per_round"]["median"], 1.5)

    def test_a_shared_call_belongs_to_one_round(self) -> None:
        shared = [init(ONE), ok("/p/scripts/coreview-config-dir.sh")]
        self.write("a", [*shared, finish(ONE)], prefix="shared")
        # The fork has the same first two calls, then starts its own round.
        fork = [*shared, ok("ls"), ok("ls"), init(TWO)]
        self.write("b", fork, prefix="shared")
        self.assertEqual(self.summary()["commands_per_round"]["median"], 2)

    def test_a_round_does_not_reach_back_into_the_one_before(self) -> None:
        self.write(
            "a",
            [
                ok("/p/scripts/coreview-config-dir.sh"),
                init(ONE),
                refused("gh pr diff 7"),
                finish(ONE),
                init(TWO),
            ],
        )
        self.assertEqual(self.summary()["refused_prepare"]["commands"], 0)

    def test_trial_commands_are_left_out_of_the_second_median(self) -> None:
        self.write(
            "a",
            [
                init(ONE),
                ok("python3 /p/scripts/co-review-trial.py assign"),
                ok("python3 /p/scripts/co-review-trial.py x; coreview-dispatch.py y"),
                finish(ONE),
            ],
        )
        summary = self.summary()
        self.assertEqual(summary["commands_per_round"]["median"], 4)
        self.assertEqual(summary["commands_per_round_without_trial"]["median"], 3)

    def test_rounds_outside_the_range_are_left_out(self) -> None:
        self.write("a", [init("2001-12-19T23-59-59Z-aaaa"), init(ONE)])
        self.assertEqual(self.summary()["rounds"]["started"], 1)

    def test_the_report_holds_counts_only(self) -> None:
        self.write("a", [refused("coreview-config-dir.sh secret"), init(ONE)])
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("1 (0 completed, 1 abandoned)", out)
        for private in ("secret", ONE, "o/r", str(self.projects)):
            self.assertNotIn(private, out)

    def test_a_range_with_no_round_fails(self) -> None:
        self.write("a", [ok("ls")])
        code, out, err = self.run_main()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("no round started", err)


if __name__ == "__main__":
    unittest.main()
