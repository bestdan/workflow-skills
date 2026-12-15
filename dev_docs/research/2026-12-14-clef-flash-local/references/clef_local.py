# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "torch==2.11.*",
#   "torchvision",
#   "transformers==5.10.2",
#   "safetensors",
#   "huggingface_hub",
#   "pillow",
#   "accelerate",
# ]
# ///
"""Score the frozen co-review synthetic pairs with Clef-Flash on this machine.

Runs offline: HF_HUB_OFFLINE is forced on, so missing weights fail locally
instead of downloading. Subcommands:

  smoke   three hand-written probes, cold-load and first-call timings
  bench   all 576 frozen pairs; writes scores to --out (default
          clef_flash.csv) and prints the replay metrics
  eval    prints the replay metrics from a saved --out CSV

The metrics are a rank AUC over all pairs and, at each of THRESHOLDS, the true
pairs, false joins, distinct findings lost and duplicates left.
--question noul|choice selects the framing (default noul).
"""

import argparse
import csv
import json
import os
import resource
import statistics
import sys
import time
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "0")

import torch  # noqa: E402

REVISION = "22b75507981345858dd152fbd9a6f8c0c4068b0a"
HERE = Path(__file__).resolve().parent
FROZEN = HERE.parents[1] / "2026-12-13-decision-models" / "references"

QUESTION = {
    "same": {
        "type": "noul",
        "instructions": (
            "Do findings a and b name the same defect at the same location: the same "
            "file, the same code (lines may differ a little), and the same claim about "
            "what is wrong? Different defects in the same place are not the same, nor "
            "is the same kind of defect in different places."
        ),
    }
}


CHOICE = {
    "same": {
        "type": "choice",
        "instructions": "How do code-review findings a and b relate?",
        "criteria": {
            "true": "Same defect: same file, same code (lines may differ a little), same claim about what is wrong.",
            "other_defect": "Different defects at the same or nearby code.",
            "other_place": "The same kind of defect, but in a different function or location.",
            "unrelated": "Unrelated findings.",
        },
    }
}


def peak_rss_gib():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**30  # bytes on macOS


def load(device, dtype):
    from huggingface_hub import snapshot_download

    path = snapshot_download("Cloudflare/clef-flash", revision=REVISION)
    sys.path.insert(0, path)
    from joint_schema_model import load_release_model

    start = time.perf_counter()
    model, processor = load_release_model(path, device=device, dtype=dtype)
    return model, processor, time.perf_counter() - start


def sync(device):
    if device == "mps":
        torch.mps.synchronize()


QUESTIONS = [QUESTION]


def score(model, processor, device, states):
    """Return P(true) for each state, batched in one forward pass."""
    from joint_schema_model import collate_records, encode_record

    encoded = [
        encode_record(
            processor.tokenizer,
            {"state": s, "questions": QUESTIONS[0]},
            processor=processor,
        )
        for s in states
    ]
    batch = collate_records(
        encoded, processor.tokenizer.pad_token_id, torch.device(device)
    )
    with torch.inference_mode():
        logits = model(batch)
    sync(device)
    out = []
    for enc, rec_logits in zip(encoded, logits):
        probs = dict(
            zip(enc.questions[0].option_ids, rec_logits[0].float().softmax(-1).tolist())
        )
        out.append(probs["true"])
    return out, sum(len(e.input_ids) for e in encoded)


def state(file, a, b):
    return json.dumps(
        {
            "a": {"file": file, "line": a[0], "issue": a[1]},
            "b": {"file": file, "line": b[0], "issue": b[1]},
        }
    )


PROBES = [
    (
        "paraphrase, same defect",
        [
            "retry.py",
            [
                42,
                "retry() never resets the attempt counter after a success, so later calls give up early.",
            ],
            [
                44,
                "In retry, the attempts variable is not cleared on success; subsequent retries exhaust too soon.",
            ],
        ],
        True,
    ),
    (
        "two defects, one line",
        [
            "retry.py",
            [42, "retry() never resets the attempt counter after a success."],
            [42, "retry() sleeps with a fixed delay instead of exponential backoff."],
        ],
        False,
    ),
    (
        "ambiguous: same defect type, other function",
        [
            "retry.py",
            [42, "retry(): attempt counter is never reset."],
            [None, "drain(): retry counter is never reset."],
        ],
        False,
    ),
]


def cmd_smoke(args):
    model, processor, load_s = load(args.device, args.dtype)
    print(f"load_s={load_s:.1f} rss_gib={peak_rss_gib():.2f}")
    for name, (file, a, b), want in PROBES:
        t = time.perf_counter()
        (p,), toks = score(model, processor, args.device, [state(file, a, b)])
        print(
            f"{name}: p_same={p:.4f} want={want} tokens={toks} ms={1000 * (time.perf_counter() - t):.0f}"
        )
    if args.device == "mps":
        print(f"mps_driver_gib={torch.mps.driver_allocated_memory() / 2**30:.2f}")
    print(f"peak_rss_gib={peak_rss_gib():.2f}")


def cmd_bench(args):
    sys.path.insert(0, str(FROZEN))
    import replay  # rebuilds the frozen cases and checks their hash

    model, processor, load_s = load(args.device, args.dtype)
    print(f"load_s={load_s:.1f}")
    score(
        model, processor, args.device, [state("warm.py", [1, "x"], [1, "y"])]
    )  # warm-up

    rows, single_ms, tokens = [], [], 0
    batch_start = time.perf_counter()
    for file, a, b, _ in replay.cases:
        pairs = [(j, k) for j in range(len(a)) for k in range(len(b))]
        states = [state(file, a[j], b[k]) for j, k in pairs]
        if args.batch == 1:
            probs = []
            for s in states:
                t = time.perf_counter()
                (p,), n = score(model, processor, args.device, [s])
                single_ms.append(1000 * (time.perf_counter() - t))
                probs.append(p)
                tokens += n
        else:
            probs = []
            for i in range(0, len(states), args.batch):
                chunk, n = score(
                    model, processor, args.device, states[i : i + args.batch]
                )
                probs += chunk
                tokens += n
        rows.append(
            {"file": file, **{f"clef_{j}{k}": p for (j, k), p in zip(pairs, probs)}}
        )
    wall = time.perf_counter() - batch_start

    out = Path(args.out)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    n = sum(len(r) - 1 for r in rows)
    print(
        f"pairs={n} wall_s={wall:.1f} pairs_per_s={n / wall:.2f} input_tokens={tokens} batch={args.batch}"
    )
    if single_ms:
        q = statistics.quantiles(single_ms, n=20)
        print(f"warm_ms p50={statistics.median(single_ms):.0f} p95={q[18]:.0f}")
    if args.device == "mps":
        print(f"mps_driver_gib={torch.mps.driver_allocated_memory() / 2**30:.2f}")
    print(f"peak_rss_gib={peak_rss_gib():.2f}")
    evaluate(replay, out)


THRESHOLDS = (0.4, 0.5, 0.6, 0.9)


def rank_auc(positives, negatives):
    """Mann-Whitney AUC: the share of positive-negative pairs ranked correctly, ties half."""
    wins = sum((p > n) + 0.5 * (p == n) for p in positives for n in negatives)
    return wins / (len(positives) * len(negatives))


def evaluate(replay, path):
    gold = set()
    with path.open() as f:
        table = {r["file"]: r for r in csv.DictReader(f)}
    for file, a, b, labels in replay.cases:
        gold.update((file, j, k) for j, k in labels)
    dups = replay.incoming(gold)
    total = sum(len(a) for _, a, _, _ in replay.cases)
    scores = {
        (file, j, k): float(table[file][f"clef_{j}{k}"])
        for file, a, b, _ in replay.cases
        for j in range(len(a))
        for k in range(len(b))
    }
    auc = rank_auc(
        [v for e, v in scores.items() if e in gold],
        [v for e, v in scores.items() if e not in gold],
    )
    print(f"auc={auc:.4f}")
    print(
        "threshold true_pairs/141 false_joins distinct_lost/66 duplicates_left/78 band_files"
    )
    for th in THRESHOLDS:
        pred = {e for e, v in scores.items() if v >= th}
        band = len({file for (file, _, _), v in scores.items() if 0.10 <= v < 0.90})
        hits = replay.incoming(pred)
        print(
            th,
            len(gold & pred),
            len(pred - gold),
            len(hits - dups),
            len(dups - hits),
            band,
        )
    print(f"incoming={total} duplicates={len(dups)}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["smoke", "bench", "eval"])
    p.add_argument(
        "--device", default="mps" if torch.backends.mps.is_available() else "cpu"
    )
    p.add_argument(
        "--dtype", default="bfloat16", choices=["bfloat16", "float16", "float32"]
    )
    p.add_argument("--batch", type=int, default=1)
    p.add_argument("--out", default="clef_flash.csv")
    p.add_argument("--question", default="noul", choices=["noul", "choice"])
    args = p.parse_args()
    args.dtype = getattr(torch, args.dtype)
    QUESTIONS[0] = CHOICE if args.question == "choice" else QUESTION
    if args.command == "eval":
        sys.path.insert(0, str(FROZEN))
        import replay

        evaluate(replay, Path(args.out))
        return
    print(f"torch={torch.__version__} device={args.device} dtype={args.dtype}")
    {"smoke": cmd_smoke, "bench": cmd_bench}[args.command](args)


if __name__ == "__main__":
    main()
