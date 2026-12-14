"""Rebuild the synthetic cases and score saved decisions without model calls."""

import csv
import hashlib
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
rng = random.Random(1960)
cases = []
for i, row in enumerate((HERE / "seeds.txt").read_text().splitlines()):
    f, x, y, p, q, r, s = row.split("|")
    base = rng.randrange(20, 180)

    def finding(
        n, b, locs=(x, y), claims=((p, q), (r, s)), start=base, gap=7 if i % 2 else 60
    ):
        loc = locs[n // 2]
        msg = claims[n % 2][int(b)]
        line = start + n // 2 * gap
        if b:
            line += rng.choice([-3, -1, 0, 2, 5])
        if rng.random() < 0.22:
            line = None
        return [
            line,
            rng.choice(
                [
                    f"{loc}(): {msg}.",
                    f"In {loc}, {msg}.",
                    f"{msg.capitalize()} ({loc}).",
                ]
            ),
        ]

    a = [0, 1, 2, 3] if i % 4 else [0, 0, 1, 2]
    b = [
        [0, 0, 3, 3],
        [0, 1, 1, 0],
        [2, 2, 1, 2],
        [3, 3, 3, 3],
        [0, 2, 3, 3],
        [1, 2, 3, 1],
    ][i % 6].copy()
    rng.shuffle(a)
    rng.shuffle(b)
    cases.append(
        [
            f + ".py",
            [finding(n, False) for n in a],
            [finding(n, True) for n in b],
            [[j, k] for j, n in enumerate(a) for k, m in enumerate(b) if n == m],
        ]
    )
data = json.dumps(cases, indent=1).encode()
if (
    hashlib.sha256(data).hexdigest()
    != "2b85ad699a745de9ecaea0f69a00d16ee60023375e1a313fe0b215d03e0c216f"
):
    raise ValueError("Synthetic fixture differs from the frozen benchmark")


def incoming(edges):
    return {(file, a) for file, a, _ in edges}


def replay():
    gold = set()
    predictions = {
        name: set()
        for name in ("sonnet_1", "sonnet_2", "opus", "snap", "fallback_1", "fallback_2")
    }
    escalations = 0
    with (HERE / "predictions.csv").open() as f:
        for (file, a, b, labels), row in zip(cases, csv.DictReader(f), strict=True):
            if row["file"] != file:
                raise ValueError(file)
            gold.update((file, j, k) for j, k in labels)
            scores = {
                (file, j, k): float(row[f"snap_{j}{k}"])
                for j in range(len(a))
                for k in range(len(b))
            }
            if not all(0 <= v <= 1 for v in scores.values()):
                raise ValueError(file)
            for name in ("sonnet_1", "sonnet_2", "opus"):
                for j, k in row[name].split():
                    edge = (file, int(j), int(k))
                    if edge not in scores:
                        raise ValueError(edge)
                    predictions[name].add(edge)
            predictions["snap"].update(e for e, v in scores.items() if v >= 0.90)
            escalate = any(0.10 <= v < 0.90 for v in scores.values())
            escalations += escalate
            for run in (1, 2):
                source = f"sonnet_{run}" if escalate else "snap"
                predictions[f"fallback_{run}"].update(
                    scores.keys() & predictions[source]
                )
    duplicates = incoming(gold)
    total = sum(len(a) for _, a, _, _ in cases)
    print(
        f"{len(gold)} true pairs, {len(duplicates)} duplicates, {total - len(duplicates)} distinct, {escalations} escalations"
    )
    print("method  true_pairs  false_joins  distinct_lost  duplicates_left")
    for name, pairs in predictions.items():
        hits = incoming(pairs)
        print(
            name,
            len(gold & pairs),
            len(pairs - gold),
            len(hits - duplicates),
            len(duplicates - hits),
        )
    for name in ("sonnet", "fallback"):
        print(
            name,
            "changed pairs",
            len(predictions[name + "_1"] ^ predictions[name + "_2"]),
        )


if __name__ == "__main__":
    replay()
