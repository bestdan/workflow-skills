---
created: 2026-12-14
question: "Can Clef-Flash score co-review finding pairs offline on the work laptop, and does it match them as well as hosted Snap?"
---

# Clef-Flash on the work laptop (2026-12-14)

**Local inference works; Clef-Flash's matching does not.** On an M5 Max with
64 GiB the release loads in about 11 seconds, holds about 18.7 GiB of GPU
memory, and scores one pair in 225 ms at the median, 305 ms at p95, with the
network off. On the 576 frozen synthetic pairs from
[the decision-model record](../2026-12-13-decision-models/), its best
threshold still either joined distinct findings or left many duplicates.
Snap found 132 of 141 true pairs with one false join. Clef-Flash never came
close at any threshold. Stop Clef-Flash for co-review matching. A local
candidate needs to score near Snap on this set before anything else is
measured.

This answers the target-hardware part of
[#1958](https://github.com/bestdan/workflow-skills/issues/1958). The
papercuts comparison in
[#1959](https://github.com/bestdan/workflow-skills/issues/1959) was not run,
because its private ledger is not on this machine.

## Setup

- Model: [`Cloudflare/clef-flash`](https://huggingface.co/Cloudflare/clef-flash/tree/22b75507981345858dd152fbd9a6f8c0c4068b0a)
  at revision `22b7550`, Apache-2.0, unquantized bfloat16, with its joint head.
- Runtime: torch 2.11.0, transformers 5.10.2 and the release's own
  `joint_schema_model.py` loader on `mps`. Transformers fell back from the
  CUDA linear-attention kernels to its torch implementation.
- Input: the frozen co-review cases, rebuilt by `replay.py`, which checks
  their hash. One state per pair carries the file, both lines and both issue
  texts. Only synthetic text was scored.

The question Snap received in December is not recorded, so its wording was
rebuilt from the [matcher prompt](../../../scripts/co-review-trial/matcher-prompt.md).
Two framings were scored, each as P(same):

- `noul` asks a yes/no question restating the matcher's criteria.
- `choice` offers four options: same defect, another defect nearby, the
  same kind of defect elsewhere, or unrelated.

## Results

All rows score the 576 frozen pairs one at a time; ×16 marks a batch of 16.

| Method                   | Threshold | True pairs / 141 | False joins | Distinct highs lost / 66 | Duplicates left / 78 |    AUC |
| ------------------------ | --------: | ---------------: | ----------: | -----------------------: | -------------------: | -----: |
| Snap 1.3 (hosted, saved) |      0.90 |              132 |           1 |                        1 |                    2 | 0.9979 |
| Clef-Flash `noul`        |      0.90 |               26 |           0 |                        0 |                   61 | 0.9413 |
| Clef-Flash `noul`        |      0.50 |              116 |          46 |                       22 |                   12 |        |
| Clef-Flash `choice`      |      0.90 |                9 |           0 |                        0 |                   71 | 0.9772 |
| Clef-Flash `choice`      |      0.60 |               94 |           1 |                        0 |                   20 |        |
| Clef-Flash `choice`      |      0.50 |              106 |           7 |                        4 |                   13 |        |
| Clef-Flash `choice`, ×16 |      0.50 |              101 |           4 |                        3 |                   16 |        |

The framing moved results a long way, and further wording might move them
more. The choice framing's sweep shows the limit: at 0.6 it lost no distinct
high but left 20 duplicates, and at 0.4 it found 115 pairs with 8 distinct
highs lost. Snap ranks the pairs almost perfectly. Clef-Flash does not, so no
threshold recovers what its ranking lacks.

| Runtime measure                    | Value                                       |
| ---------------------------------- | ------------------------------------------- |
| Weights on disk                    | 17.75 GiB plus tokenizer                    |
| Load from local cache              | 7.6–11.6 s                                  |
| First call after load              | 6.5 s                                       |
| Warm single pair, p50 / p95        | 225 / 305 ms (`noul`), 260 / 338 (`choice`) |
| Throughput, batch 1 / batch 16     | 4.3 / 3.7 pairs per second                  |
| GPU memory, batch 1 / batch 16     | 18.7 / 22.2 GiB                             |
| Input tokens per pair              | about 260                                   |
| Same probes on CPU, inside sandbox | 33–38 s per pair, 13.8 GiB resident         |

Batching gave no speedup and changed decisions, likely through padding in
bfloat16. Warm latency matches hosted Clef-Flash's 210 ms median on the
papercuts sample.

## Offline behaviour

- The harness forces `HF_HUB_OFFLINE`. Asking for a revision not in the cache
  raised `LocalEntryNotFoundError` locally, with no download attempted.
- The three probes ran inside Claude Code's sandbox, which blocks the network,
  and gave the same verdicts: paraphrased duplicate 0.90, two defects on one
  line 0.04, same defect type in another function 0.03.
- The sandbox also blocks Metal, so that run fell back to CPU. A sandboxed or
  headless caller would need GPU access or face about 35 seconds a pair.

## Limits

One machine, one model, synthetic findings only, and two hand-written
framings. The three probes were written for this run and checked by one
person. Snap's scores come from the saved December run, so the two models did
not receive identical question text.

## Reproduce

From this directory, with the weights cached at the pinned revision:

```text
uv run --script references/clef_local.py smoke
uv run --script references/clef_local.py bench --question choice --out out.csv
uv run --script references/clef_local.py eval --out references/clef_flash_choice_b1.csv
```

Saved scores: [`noul`](references/clef_flash_b1.csv),
[`choice`](references/clef_flash_choice_b1.csv) and
[`choice` at batch 16](references/clef_flash_choice_b16.csv). Each row is one
file, and column `clef_jk` scores incoming finding `j` against existing
finding `k`, as in the earlier record.
