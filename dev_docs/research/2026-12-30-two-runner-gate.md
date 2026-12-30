---
created: 2026-12-30
question: "How much CI time does running test-co-review-round.sh on its own runner save, and does the required check still fail when either half does?"
feeds: "https://github.com/bestdan/workflow-skills/pull/2269"
---

# The gate on two CI runners (2026-12-30)

**CI fell from a median of 395s to 287s, about 1.8 minutes a run.** What bounds
it now is either the split harness or the macOS job, depending on the run. The
required check went red in every probe where a half failed, was cancelled or was
skipped.

How it works is in [gate performance](../gate-performance.md#two-runners-in-ci).

## Time

Seconds, from GitHub's job times. "Whole run" is first job start to last job
end, so it leaves out the wait for a first runner.

| Before: run                                                                               | Gate | macOS | Whole run |
| ----------------------------------------------------------------------------------------- | ---- | ----- | --------- |
| [52734918548](https://github.com/bestdan/workflow-skills/actions/runs/52734918548) (PR)   | 339  | 301   | 339       |
| [52730956747](https://github.com/bestdan/workflow-skills/actions/runs/52730956747) (main) | 380  | 275   | 383       |
| [52388530877](https://github.com/bestdan/workflow-skills/actions/runs/52388530877) (main) | 392  | 225   | 395       |
| [52735301184](https://github.com/bestdan/workflow-skills/actions/runs/52735301184) (PR)   | 395  | 300   | 395       |
| [52757910213](https://github.com/bestdan/workflow-skills/actions/runs/52757910213) (PR)   | 432  | 282   | 432       |
| [52788931853](https://github.com/bestdan/workflow-skills/actions/runs/52788931853) (main) | 445  | 288   | 448       |

| After: run                                                                           | All but the harness | Harness | macOS | Whole run |
| ------------------------------------------------------------------------------------ | ------------------- | ------- | ----- | --------- |
| [52801160089](https://github.com/bestdan/workflow-skills/actions/runs/52801160089) ¹ | 221                 | 231     | 276   | 276       |
| [52802395644](https://github.com/bestdan/workflow-skills/actions/runs/52802395644)   | 161                 | 221     | 282   | 282       |
| [52801161083](https://github.com/bestdan/workflow-skills/actions/runs/52801161083) ¹ | 159                 | 212     | 292   | 292       |
| [52802395537](https://github.com/bestdan/workflow-skills/actions/runs/52802395537)   | 166                 | 287     | 191   | 304       |

¹ Ended red on a formatting slip in the probe's own `ci.yml`. Every check still
ran to the end, so the times count.

These are separate runs on shared runners, not an interleaved A/B, and the
"before" runs span three days of changes. The gate jobs moved far more than the
runs vary: without the harness beside them, the other checks end in about 160 to
240s.

The harness alone takes 212 to 287s of job time, close to its 300s budget.
Splitting off another check from the gate would save nothing: the next saving
has to come from the harness itself or the macOS job.

## Does the required check fail when it should?

Throwaway branches ran the changed workflow, each with one thing broken.

| Broken on purpose                         | Run                                                                                | `Deterministic gate` |
| ----------------------------------------- | ---------------------------------------------------------------------------------- | -------------------- |
| The harness exits 1                       | [52802395940](https://github.com/bestdan/workflow-skills/actions/runs/52802395940) | failure              |
| Another gate check exits 1                | [52802396994](https://github.com/bestdan/workflow-skills/actions/runs/52802396994) | failure              |
| The harness job is cancelled by its limit | [52802396218](https://github.com/bestdan/workflow-skills/actions/runs/52802396218) | failure              |
| The gate job is cancelled by its limit    | [52802396915](https://github.com/bestdan/workflow-skills/actions/runs/52802396915) | failure              |
| The whole run is cancelled by hand        | [52801162787](https://github.com/bestdan/workflow-skills/actions/runs/52801162787) | failure              |
| The harness job is skipped                | [52802396617](https://github.com/bestdan/workflow-skills/actions/runs/52802396617) | failure              |
