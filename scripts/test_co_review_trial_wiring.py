#!/usr/bin/env python3
"""co-review's SKILL.md carries four one-paragraph hooks into the repo-access
trial, and nothing more.

The procedure lives in skills/co-review/references/repo-access-trial.md,
which a run reads only when `candidates` finds a candidate, and the logic
lives in the driver subcommands (scripts/co-review-trial/driver.py). SKILL.md
is loaded on every co-review run, by every installed user, and nearly none of
them are enrolled, so each hook only names the driver subcommand its step
calls and links the reference. This test holds that wiring: each hook names
its subcommand, neither the hooks nor the reference spell out a primitive the
driver now runs, and the appendix template matches what `appendix` renders.
SKILL.md's size is held by its byte budget in scripts/validate.py
(CO_REVIEW_MAX_BYTES), tested in scripts/test-validate.sh.
"""

import importlib.util
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "co-review"
SKILL = SKILL_DIR / "SKILL.md"
REFERENCE = SKILL_DIR / "references" / "repo-access-trial.md"
TEMPLATE = SKILL_DIR / "references" / "output-template.md"
DRIVER = ROOT / "scripts" / "co-review-trial" / "driver.py"
LINK = "](references/repo-access-trial.md)"

# What the driver runs itself. Naming any of these as a step to take puts the
# deterministic sequence back in prose.
PRIMITIVES = [
    (
        "a primitive trial subcommand",
        re.compile(
            r"(?:co-review-trial\.py\"?|<TRIAL>)`?\s+`?"
            r"(?:eligible|gate|reserve|launch|grade)\b"
        ),
    ),
    ("the snapshot script", re.compile(r"co-review-snapshot\.py")),
    ("the reviewer gate's classify", re.compile(r"coreview-reviewer-gate\.py")),
    ("a hand-written stamp", re.compile(r"date \+%s")),
    ("a child's done file", re.compile(r"diff\.done|repo\.done")),
    ("a grade file", re.compile(r"grade\.json|live-findings\.json|appendix\.json")),
    (
        "the protocol's deadlines",
        re.compile(r"_deadline_seconds|repo-access-\S+\.json"),
    ),
]


def skill_lines():
    return SKILL.read_text().splitlines()


def span(start, end):
    """The text from the first line starting with `start` up to, not
    including, the next line starting with `end`."""
    lines = skill_lines()
    i = next(n for n, line in enumerate(lines) if line.startswith(start))
    j = next(n for n in range(i + 1, len(lines)) if lines[n].startswith(end))
    return "\n".join(lines[i:j])


def hook(text):
    """The trial hook paragraph inside one step's text, or None."""
    paragraphs = re.split(r"\n\s*\n", text)
    found = [
        p for p in paragraphs if "Repo-access trial" in p or "repo-access appendix" in p
    ]
    return found[0] if len(found) == 1 else None


# step, (start line prefix, end line prefix), the driver subcommands it names
HOOKS = {
    "4": (("4. **Resolve local reviewers.**", "5. **"), ("candidates",)),
    "5": (("5. **Dispatch local-agent reviews**", "6. **"), ("start", "wait-diff")),
    "8": (("8. **Spawn the reconciler", "9. **"), ("submit",)),
    "after 12": (("12. **Commit and push the changes.**", "## Rules"), ("appendix",)),
}


def load_driver():
    spec = importlib.util.spec_from_file_location("co_review_trial_driver", DRIVER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class TrialWiringTests(unittest.TestCase):
    def test_each_hook_names_its_driver_subcommand_and_links_the_reference(self):
        for step, ((start, end), names) in HOOKS.items():
            with self.subTest(step=step):
                paragraph = hook(span(start, end))
                self.assertIsNotNone(
                    paragraph, f"step {step}: expected exactly one trial hook"
                )
                self.assertIn("co-review-trial.py", paragraph)
                self.assertIn(LINK, paragraph)
                for name in names:
                    self.assertRegex(
                        paragraph,
                        rf"co-review-trial\.py\"? {re.escape(name)}\b",
                        f"step {step} hook does not call {name!r}",
                    )

    def test_reference_runs_each_driver_subcommand(self):
        text = REFERENCE.read_text()
        for name in ("start", "wait-diff", "submit", "appendix"):
            with self.subTest(subcommand=name):
                self.assertRegex(text, rf"<TRIAL> {re.escape(name)} --run-id")

    def test_no_primitive_sequence_in_reference_or_hooks(self):
        texts = {"reference": REFERENCE.read_text()}
        for step, ((start, end), _) in HOOKS.items():
            texts[f"step {step} hook"] = hook(span(start, end)) or ""
        for where, text in texts.items():
            for what, pattern in PRIMITIVES:
                with self.subTest(where=where, primitive=what):
                    match = pattern.search(text)
                    self.assertIsNone(
                        match,
                        f"{where} names {what} ({match and match.group(0)!r}); "
                        "the driver runs it",
                    )

    def test_enrollment_does_not_depend_on_the_route(self):
        # A T3 session enrolls codex and agy through the local launcher;
        # only a reviewer that does not enroll uses its route.
        step4 = hook(span(*HOOKS["4"][0]))
        step5 = hook(span(*HOOKS["5"][0]))
        for where, text in (("step 4", step4), ("step 5", step5)):
            with self.subTest(where=where):
                self.assertNotRegex(text, r"host-managed|CLI-routed|over the CLI route")
        self.assertIn("whatever its route", step4)
        self.assertIn("on any route", step5)
        reference = REFERENCE.read_text()
        self.assertNotIn("Only CLI-routed reviewers enroll", reference)
        self.assertIn("never dispatched again on its\n  route", reference)
        self.assertIn("permissions.md#repo-access-trial-in-codex", reference)
        permissions = (SKILL_DIR / "references" / "permissions.md").read_text()
        self.assertIn('<a id="repo-access-trial-in-codex"></a>', permissions)

    def test_skill_grants_the_trial_script(self):
        frontmatter = SKILL.read_text().split("\n---\n", 1)[0]
        grant = 'Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-trial.py":*)'
        self.assertIn(grant, frontmatter)

    def test_template_matches_what_appendix_renders(self):
        driver = load_driver()
        section = TEMPLATE.read_text().split(driver.HEADING, 1)
        self.assertEqual(len(section), 2, f"template has no {driver.HEADING!r}")
        body = section[1]
        finding = {
            "file": "f.py",
            "line": None,
            "issue": "I",
            "severity": "high",
            "recommended_fix": "F",
            "raised_by": ["codex"],
        }
        rendered = driver.render(
            "findings",
            "1 judgment call",
            [finding],
            3,
            ({"reviewer": "agy", "status": "invalid"},),
        )
        self.assertIn(driver.NONE_ENROLLED, body)
        self.assertIn("➖ none — no extra findings", body)
        self.assertIn("judgment calls, never fixes:", body)
        lines = [
            line
            for line in rendered["markdown"].splitlines()
            if line.startswith("- ❓ ")
        ]
        self.assertEqual(len(lines), 1, rendered["markdown"])
        line = lines[0]
        self.assertTrue(line.startswith(f"- ❓ {driver.LABEL_PLACEHOLDER}: "), line)
        for piece in (
            f"- ❓ {driver.LABEL_PLACEHOLDER}: ",
            " · raised by ",
            " · fix: ",
        ):
            self.assertIn(piece, line)
            self.assertIn(piece, body)
        [ungraded] = [x for x in rendered["markdown"].splitlines() if "agy (" in x]
        self.assertIn(ungraded.partition("agy (")[0], body)
        extra = rendered["extra_time"]
        self.assertIn(extra.replace("3s", "<N>s"), body)


if __name__ == "__main__":
    unittest.main()
