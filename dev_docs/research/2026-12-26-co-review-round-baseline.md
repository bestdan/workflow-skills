---
created: 2026-12-26
question: "What does a co-review round cost in shell commands and refusals before the round driver ships?"
---

# Co-review rounds before the driver: 20 commands, 59% with a refusal (2026-12-26)

**In the seven days from 2026-12-19 to 2026-12-25, the median round took 20
co-review commands plus the push. In 189 of 322 rounds at least one of these, or
another command doing `prepare`'s work, was refused.** This is the "before" measure for the
[round driver design](../designs/2026-12-25-co-review-round-driver.md#7-delivery).

| Measure                                             | Count                               |
| --------------------------------------------------- | ----------------------------------- |
| Rounds started                                      | 322                                 |
| Completed                                           | 309                                 |
| Abandoned                                           | 13                                  |
| Refused commands doing `prepare`'s work             | 184, or 0.57 per round (146 rounds) |
| Co-review commands plus the push, median            | 20                                  |
| Co-review commands plus the push, 90th percentile   | 39                                  |
| CLI reviewer launches, not in the two rows above    | 754 (256 rounds)                    |
| Rounds with a refusal                               | 189 (59%)                           |
| Refused commands                                    | 273 (262 by a hook)                 |
| Median without commands of the repo-access trial    | 19                                  |
| 90th percentile without commands of that same trial | 36                                  |

The other 11 refusals came from Claude Code's auto-mode check or a permission
rule. The refusal rows count only refused co-review commands, pushes and
commands doing `prepare`'s work. Other refused commands in a round, such as a
test run, are left out.

The driver's targets, measured against these:

- **PR 2:** refused `prepare` commands fall by at least 80%, to 0.11 a round or
  fewer.
- **PR 7:** the median falls to 10 or fewer, and rounds with a refusal fall to
  under 10%.

## How to run it again

```sh
python3 scripts/co-review-round-counter.py --since 2026-12-19 --until 2026-12-25
```

Dates are UTC days and both are included. The script's header defines every
count. Transcripts are pruned over time, so a later run over these dates can
find fewer rounds.

A later run on this machine reports 323 started and 14 abandoned. The extra one
is a made-up run ID typed into a command, which the counter cannot tell from a
real round. The figures above leave it out.

## Why the design's first figures were lower

The design's provisional count covered 2026-12-18 to 2026-12-25 and found 221
rounds, 86 refused `prepare` commands, a median of 17, and a refusal in 38% of
rounds. This counter over those same dates finds 327 rounds, 185, 20 and 58%, so
the dates are not the reason.

- **Verified: a count keyed on the text of the `finish` command misses rounds.**
  Agents often hold the script's path in a shell variable. Of the 314 rounds in
  those dates that finished, 257 did so in a command that spells out
  `co-review-record-inputs.py finish`. This counter reads the line the script
  prints instead.
- **Inferred: the first count left out commands that carry no run ID.** Most of
  a round's opening commands run before it has one, and that is where most
  refusals are. The script behind the first count was not kept, so I could not
  check.

## Limits

- **Where a round begins and ends is inferred.** The rule is in the script's
  header. It allows 10 unrelated commands inside a round's opening; with 5 or 20
  the median moved between 19.5 and 20, and the refused `prepare` count between
  183 and 187.
- **A few rounds are missed.** The run folders on this machine hold 323
  Claude-led rounds for these dates, and the counter found 320 of them. It also
  counted 2 with no folder.
- **The repo-access trial was live for most of the week.** It adds about one
  command to the median and did not change either refusal measure that the
  targets use.
- **A push after a round's last closing step is not counted.** Nothing in the
  transcript ties it to that round.
- **One machine, and Claude-led rounds only.** Codex-led rounds leave no Claude
  Code transcript.
