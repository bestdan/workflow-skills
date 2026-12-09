#!/usr/bin/env python3
"""co-review's SKILL.md carries four one-paragraph hooks into the repo-access
trial, and nothing more.

The procedure lives in skills/co-review/references/repo-access-trial.md,
which a run reads only when the trial gate is open. SKILL.md is loaded on
every co-review run, by every installed user, and nearly none of them are
enrolled, so each hook only names the trial subcommand its step calls and
links the reference. This test holds both halves: each hook is present in its
step, and SKILL.md stays under a line ceiling.

MAX_SKILL_LINES counts the whole file, frontmatter included. To raise it,
edit the constant in the same PR as the growth and give the reason in the PR
body.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "skills" / "co-review"
SKILL = SKILL_DIR / "SKILL.md"
REFERENCE = SKILL_DIR / "references" / "repo-access-trial.md"
TEMPLATE = SKILL_DIR / "references" / "output-template.md"
LINK = "](references/repo-access-trial.md)"

MAX_SKILL_LINES = 493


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


# step, (start line prefix, end line prefix), what its hook must name
HOOKS = {
    "4": (
        ("4. **Resolve local reviewers.**", "5. **"),
        ("eligible", "gate <reviewer>"),
    ),
    "5": (
        ("5. **Dispatch local-agent reviews**", "6. **"),
        ("co-review-snapshot.py", "reserve", "launch"),
    ),
    "8": (("8. **Spawn the reconciler", "9. **"), ("co-review-trial.py grade",)),
    "after 12": (
        ("12. **Commit and push the changes.**", "## Rules"),
        ("appendix.json",),
    ),
}


class TrialWiringTests(unittest.TestCase):
    def test_each_step_has_one_hook_naming_its_subcommand(self):
        for step, ((start, end), names) in HOOKS.items():
            with self.subTest(step=step):
                paragraph = hook(span(start, end))
                self.assertIsNotNone(
                    paragraph, f"step {step}: expected exactly one trial hook"
                )
                self.assertIn("co-review-trial.py", paragraph)
                self.assertIn(LINK, paragraph)
                for name in names:
                    self.assertIn(
                        name, paragraph, f"step {step} hook does not name {name!r}"
                    )

    def test_gate_is_called_without_protocol(self):
        paragraph = hook(span(*HOOKS["4"][0]))
        self.assertIn("no `--protocol`", paragraph)
        # gate runs only after eligible passes, never alongside it.
        self.assertLess(paragraph.index("exits 0"), paragraph.index("gate <reviewer>"))
        self.assertNotRegex(paragraph, r"--protocol\s+\S")

    def test_skill_grants_both_trial_scripts(self):
        text = SKILL.read_text()
        frontmatter = text.split("\n---\n", 1)[0]
        for script in ("co-review-trial.py", "co-review-snapshot.py"):
            with self.subTest(script=script):
                grant = f'Bash(python3 "${{CLAUDE_PLUGIN_ROOT}}/scripts/{script}":*)'
                self.assertIn(grant, frontmatter)

    def test_reference_and_template_section_exist(self):
        self.assertTrue(REFERENCE.is_file())
        self.assertIn("## Repo-access appendix", TEMPLATE.read_text())
        self.assertIn(
            "➖ none — no reviewer enrolled",
            TEMPLATE.read_text().split("## Repo-access appendix", 1)[1],
        )

    def test_skill_md_is_under_its_line_ceiling(self):
        count = len(skill_lines())
        self.assertLessEqual(
            count,
            MAX_SKILL_LINES,
            f"SKILL.md is {count} lines, over {MAX_SKILL_LINES}; move detail to "
            "a reference, or raise MAX_SKILL_LINES in this PR and say why",
        )


if __name__ == "__main__":
    unittest.main()
