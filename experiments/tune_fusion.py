from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import random

from benchmark_encoders import evidence_match
from provision import ROOT, sha256

GRANITE = "ibm-granite/granite-embedding-107m-multilingual"


def read(path):
    with path.open(encoding="utf-8-sig") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def blend(vector, lexical, depth, weight, k):
    ranks = defaultdict(float)
    for candidate, order in ((1.0, vector), (weight, lexical)):
        if candidate > 0:
            for rank, key in enumerate(order[:depth], 1):
                ranks[key] += candidate / (k + rank)
    return sorted(ranks, key=lambda key:(-ranks[key], key))[:10]


def metrics(score):
    output = {}
    for key, rows in score.items():
        output[key] = {
            "hit5":sum(0 < rank <= 5 for rank in rows),"hit1":sum(rank == 1 for rank in rows),
            "n":len(rows),"mrr10":sum(1/rank if rank else 0 for rank in rows)/len(rows),
        }
    return output


def evaluate(rows, labels, passages, depth, weight, k):
    counts = defaultdict(list)
    cases = {}
    for key, methods in rows.items():
        row = labels[key]
        truth = row["required_evidence"]
        if not truth:
            continue
        ordered = blend(methods["vector"],methods["bm25"],depth,weight,k)
        rank = next((rank for rank, anchor in enumerate(ordered,1)
                     if any(evidence_match(passages[anchor], expected) for expected in truth)),0)
        counts[row["group"]].append(rank)
        counts[row["origin"]].append(rank)
        cases[key] = rank
    return {"depth":depth,"bm25_weight":weight,"vector_weight":1.0,"k":k,"groups":metrics(counts),"cases":cases}


def interval(rows, baseline):
    differences = [int(0 < rows[key] <= 5)-int(0 < baseline[key] <= 5) for key in rows]
    rng = random.Random(874)
    replicas = sorted(sum(rng.choices(differences,k=len(differences)))/len(differences) for _ in range(2000))
    return {"absolute_delta":sum(differences)/len(differences), "paired_percentile_interval":[replicas[50],replicas[1949]]}


def score(result):
    groups = [values for key,values in result["groups"].items() if key not in {"public","synthetic"}]
    return (sum(values["hit5"]/values["n"] for values in groups)/len(groups),
            sum(values["mrr10"] for values in groups)/len(groups))


def main(args):
    data = defaultdict(dict)
    for row in read(args.ranks):
        if (row["event"] == "corpus_query" and row["model"] == args.model and row["split"] == args.split
                and row["scope"] == args.scope and row["method"] in {"vector","bm25"} and row["answerable"]):
            data[row["id"]][row["method"]] = row["candidate_anchors"]
    labels = {row["id"]:row for row in read(args.labels)}
    passages = {row["id"]:row for row in read(args.passages)}
    if not data:
        raise ValueError("No qualifying exact vector and BM25 ranking rows")
    if args.split == "dev":
        plans = [(depth,weight,k) for depth in (10,20) for weight in (0.0,0.05,0.10,0.20,0.35,0.50,0.75,1.0) for k in (12,60)]
        results = [evaluate(data,labels,passages,*plan) for plan in plans]
        best = max(results,key=score)
        baseline = next(result for result in results if result["depth"] == 20 and result["bm25_weight"] == 1.0 and result["k"] == 60)
    else:
        if args.profile is None:
            raise ValueError("A frozen development profile is required for held-out evaluation")
        settings = json.loads(args.profile.read_text(encoding="utf-8"))["selected"]
        best = evaluate(data,labels,passages,settings["depth"],settings["bm25_weight"],settings["k"])
        baseline = evaluate(data,labels,passages,20,1.0,60)
        results = [best,baseline]
    stats = interval(best["cases"],baseline["cases"])
    output = {"model":args.model,"reference":str(args.ranks), "rank_sha256":sha256(args.ranks), "scope":args.scope,
              "split":args.split,"selected":best,"equal_weight_baseline":baseline,"paired_hit5":stats,"grid":results}
    args.output.write_text(json.dumps(output,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print({key:value for key,value in best.items() if key != "cases"})
    print(stats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ranks", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--model", default=GRANITE)
    parser.add_argument("--split", choices=("dev","test"),default="dev")
    parser.add_argument("--scope", choices=("all","label_filters"),default="all")
    parser.add_argument("--labels", type=Path, default=ROOT.parent/"corpus"/"labels.jsonl")
    parser.add_argument("--passages", type=Path, default=ROOT.parent/"corpus"/"derived"/"passages.jsonl")
    main(parser.parse_args())
