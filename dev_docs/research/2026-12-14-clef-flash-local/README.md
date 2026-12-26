---
created: 2026-12-14
question: "Can a decision model score review pairs offline on the work laptop as well as hosted Snap, and which candidates fit its memory?"
---

# Clef-Flash on the work laptop (2026-12-14)

**Local inference works; Clef-Flash's matching does not.** On an M5 Max with
64 GiB the release loads in about 11 seconds, holds about 18.7 GiB of GPU
memory, and scores one pair in 225 ms at the median, 305 ms at p95, with the
network off. On the 576 frozen synthetic pairs from
[the decision-model record](../2026-12-13-decision-models/), its best
threshold, the `choice` framing at 0.60, found 94 of 141 true pairs with one
false join but left 20 of 78 duplicates. Snap found 132 with one false join
and left 2. Stop Clef-Flash for co-review matching.

**No stronger candidate runs locally either.** The larger Clef releases
exceed the laptop's default GPU memory, and Snap publishes no weights that
were found. Leave papercuts on the Snap shadow trial in
[#1959](https://github.com/bestdan/workflow-skills/issues/1959). Revisit local
inference only if a smaller official build of a model that scores near Snap
appears.

This answers the target-hardware part of
[#1958](https://github.com/bestdan/workflow-skills/issues/1958). The
papercuts comparison was not rerun locally. Hosted Clef-Flash already scored
the 447 screened papercuts pairs, covering 19 of 21 positive queries against
20 for plain search and 21 for Snap, so local scoring of the same pairs would
mostly repeat that result. Local inference would add information only for
the reports that privacy screening keeps from hosted models, and that needs a
model good enough to be worth labelling them for. The ledger is not on this
machine.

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
rebuilt from the [matcher prompt](https://github.com/bestdan/workflow-skills/blob/916068cddfde2184d08f58b68938621b83a9eba7/scripts/co-review-trial/matcher-prompt.md).
Two framings were scored, each as P(same):

- `noul` asks a yes/no question restating the matcher's criteria.
- `choice` offers four options: same defect, another defect nearby, the
  same kind of defect elsewhere, or unrelated.

## Results

The Clef-Flash rows score the 576 frozen pairs one at a time; ×16 marks a
batch of 16. The Snap row is the saved December run, and its AUC comes from
that record's `predictions.csv`.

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
  with `--question choice`: paraphrased duplicate 0.90, two defects on one
  line 0.04, same defect type in another function 0.03. At 0.5 these are the
  same verdicts as the `noul` run on the GPU, which scored 0.85, 0.04 and 0.10.
- The sandbox also blocks Metal, so that run fell back to CPU. A sandboxed or
  headless caller would need GPU access or face about 35 seconds a pair.

## Other local candidates

Checked on 2026-12-15 from the Hugging Face model API and model cards, without
downloading weights. All Cloudflare releases are Apache-2.0 and ungated.

| Model                                                      | Base           | Safetensors, bf16 | Fits this laptop                 |
| ---------------------------------------------------------- | -------------- | ----------------: | -------------------------------- |
| [Clef-Flash](https://huggingface.co/Cloudflare/clef-flash) | Qwen3.5 9B     |         17.75 GiB | Yes, measured above              |
| [Clef](https://huggingface.co/Cloudflare/clef)             | Qwen3.8 27B    |          51.2 GiB | No, above the default GPU limit  |
| [Clef-Omni](https://huggingface.co/Cloudflare/clef-omni)   | Qwen3-Omni 30B |          65.9 GiB | No, above physical memory        |
| [Clef 2](https://huggingface.co/Cloudflare/clef-2)         | not stated     |         106.1 GiB | No, above physical memory        |
| SubQ Snap                                                  | —              |                 — | No weights found on Hugging Face |

- **Clef is the only near miss.** `iogpu.wired_limit_mb` is 0, so macOS keeps
  its default GPU share of about three quarters of 64 GiB, roughly 48 GiB,
  below Clef's weights before any activations. Raising the limit takes
  `sudo sysctl` and would leave the system roughly 8–10 GiB. Hosted Clef
  covered 20 of 21 positive papercuts queries, so even a successful load
  would test a model that trailed Snap.
- **No smaller official builds.** The Clef cards list bfloat16 only, tested
  on H200 GPUs. A community quantization changes the backbone and would not
  measure the released model.
- **CPU is not an alternative.** Clef-Flash took 33–38 seconds a pair on CPU.
  Clef is three times larger.
- **Snap's absence is unconfirmed.** A Hugging Face search for SubQ returned
  no Snap repository. SubQ's own documentation was not checked for weights
  hosted elsewhere.

## Limits

One machine, one model, synthetic findings only, and two hand-written
framings. The three probes were written for this run and checked by one
person. Snap's scores come from the saved December run, so the two models did
not receive identical question text.

## Reproduce

From this directory, with the weights cached at the pinned revision. uv
installs the script's Python dependencies on its first run, which needs the
network once; after that, `uv run --offline` uses only its cache. `eval`
prints the AUC and every threshold in the table from a saved CSV.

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
