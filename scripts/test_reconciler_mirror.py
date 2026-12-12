#!/usr/bin/env python3
"""The reconciler's judging rules exist twice, on purpose, and must not drift.

`agents/co-review-reconciler.md` governs a `co-review-reconciler` dispatch.
`skills/co-review/SKILL.md` step 8 restates the rules for the
`general-purpose` fallback and the claude.ai zips, which never load the agent
file. Each copy says to keep the other in sync; this test enforces it.

Every bullet under the agent file's "How to judge" must appear word for word
in step 8's list. Step 8 may carry more bullets only where the agent file
states the rule in another section (the JSON shape) or the
rule is the caller's alone (`--post` mode); those are named below, so a new
judging rule added to step 8 alone fails here too.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENT = ROOT / "agents" / "co-review-reconciler.md"
SKILL = ROOT / "skills" / "co-review" / "SKILL.md"

STEP8_ONLY = (
    "- Return a JSON array,",
    "- **In `--post` mode**,",
)


def agent_bullets():
    text = AGENT.read_text()
    section = text.split("\n## How to judge\n", 1)[1]
    section = re.split(r"^## ", section, maxsplit=1, flags=re.M)[0]
    return [line for line in section.splitlines() if line.startswith("- ")]


def step8_bullets():
    lines = SKILL.read_text().splitlines()
    start = next(
        i
        for i, line in enumerate(lines)
        if "this list is the fallback contract" in line
    )
    bullets = []
    for line in lines[start + 1 :]:
        if not line.startswith("   - "):
            break
        bullets.append(line[3:])
    return bullets


class ReconcilerMirrorTests(unittest.TestCase):
    def test_both_lists_are_found(self):
        self.assertGreaterEqual(len(agent_bullets()), 4)
        # Complete, not just non-empty: a list cut short after the agent
        # bullets would otherwise drop a step-8-only bullet unnoticed.
        self.assertEqual(len(step8_bullets()), len(agent_bullets()) + len(STEP8_ONLY))

    def test_every_agent_rule_is_in_step8_verbatim(self):
        step8 = step8_bullets()
        for bullet in agent_bullets():
            with self.subTest(bullet=bullet[:60]):
                self.assertTrue(
                    bullet in step8,
                    "an agent judging rule missing from SKILL.md step 8, word for word",
                )

    def test_step8_adds_no_judging_rule_of_its_own(self):
        agent = set(agent_bullets())
        for bullet in step8_bullets():
            if bullet in agent:
                continue
            with self.subTest(bullet=bullet[:60]):
                self.assertTrue(
                    bullet.startswith(STEP8_ONLY),
                    "a step-8 judging rule missing from agents/co-review-reconciler.md",
                )


if __name__ == "__main__":
    unittest.main()
