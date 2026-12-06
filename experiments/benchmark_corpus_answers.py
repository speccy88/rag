from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby
import json
from pathlib import Path
import re
from time import perf_counter_ns
import traceback

import numpy as np
from transformers import AutoTokenizer

from benchmark_encoders import ROOT, TransformerBackend, contract, elapsed, evidence_match, is_eligible, log, qa_span
from provision import sha256
from provision_encoders import RESTRICTED, load_models, repository_path


def load(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line]


def pick_cases(labels, split, limit):
    eligible = [row for row in labels if row["split"] == split]
    if not limit:
        return eligible
    groups = defaultdict(list)
    for row in eligible:
        groups[row["group"]].append(row)
    # Retain negatives and distinct categories before filling remaining slots.
    chosen = []
    for rows in groups.values():
        distinct = {}
        for row in rows:
            distinct.setdefault((row["answerable"], row["kind"]), row)
        group = sorted(distinct.values(), key=lambda x:(x["answerable"], x["id"]))[:limit]
        rest = [row for row in rows if row not in group]
        chosen.extend(group + rest[:max(0, limit - len(group))])
    return chosen


def reencode(tokenizer, question, passage, max_tokens):
    encoding = tokenizer(question, passage, truncation="only_second", max_length=max_tokens,
                         return_overflowing_tokens=True, stride=96, return_offsets_mapping=True)
    return [{key: encoding[key][window] for key in tokenizer.model_input_names if key in encoding}
            for window in range(len(encoding["input_ids"]))]


def rank_candidates(backend, tokenizer, question, items, maximum):
    start = perf_counter_ns()
    windows = [(idx, enc) for idx, item in enumerate(items) for enc in reencode(tokenizer, question, item["text"], maximum)]
    ordered = [score for _, score in windows]
    tokenizer_ms = elapsed(start)
    start = perf_counter_ns()
    result = np.full(len(items), -np.inf)
    for offset in range(0, len(ordered), 12):
        features = tokenizer.pad(ordered[offset:offset + 12], return_tensors="np")
        scores = backend(features).reshape(-1)
        np.maximum.at(result, [idx for idx, _ in windows[offset:offset + 12]], scores)
    return result, tokenizer_ms, elapsed(start), len(windows)


def evidence_ranks(ranked, truth):
    return [rank for rank, source in enumerate(ranked, 1) if any(evidence_match(source, expected) for expected in truth)]


def run_rerank(writer, benchmark, models, args):
    if not benchmark.frozen:
        raise ValueError("Reranking requires frozen corpus candidates.")
    for question in benchmark.labels:
        candidates = benchmark.get_candidates(question)
        for depth in (5,10,20):
            ranking = candidates[:depth]
            if ranking:
                hits = evidence_ranks(ranking, question["required_evidence"])
                log(writer, event="reranking", model="disabled", id=question["id"], group=question["group"], split=args.split,
                    origin=question["origin"], depth=depth, candidate_count=len(ranking), first=min(hits, default=0), hits=hits)
    for model in models:
        repo = model["repo"]
        folder = repository_path(repo)
        try:
            tokenizer = AutoTokenizer.from_pretrained(str(folder), local_files_only=True, trust_remote_code=False)
            maximum = contract(repo, "reranking", folder, tokenizer)["limit"]
            backend = TransformerBackend(repo, "reranking", folder, args.backend, args.threads, tokenizer)
            for question in benchmark.labels:
                candidates = benchmark.get_candidates(question)
                if not candidates:
                    continue
                for depth in (5,10,20):
                    batch = candidates[:depth]
                    scores, tokenizer_ms, inference_ms, windows = rank_candidates(backend, tokenizer, question["question"], batch, maximum)
                    ranking = np.argsort(-scores, kind="stable")
                    hits = evidence_ranks([batch[index] for index in ranking], question["required_evidence"])
                    log(writer, event="reranking", model=repo, revision=model["revision"], backend=args.backend,
                        id=question["id"], group=question["group"], split=args.split, origin=question["origin"],
                        depth=depth, candidate_count=len(batch), windows=windows, tokenizer_ms=tokenizer_ms, model_ms=inference_ms,
                        first=min(hits,default=0), hits=hits, scores=scores.tolist(), order=ranking.tolist())
        except Exception:
            log(writer, event="failed", model=repo, step="corpus-reranking", traceback=traceback.format_exc())


def assertion_regex(assertion):
    value = str(assertion.get("value", "")).strip()
    unit = (assertion.get("unit") or "").strip()
    if not value:
        return None
    text_pattern = {".": r"[.,]", ",": r"[.,]", "-": "[-−]", "−": "[-−]", " ": r"\s+"}
    pattern = "".join(text_pattern.get(char, re.escape(char)) for char in value)
    return (r"(?<![\w.])" + pattern + (r"\s*" + re.escape(unit) if unit else "") + r"(?!\w)")


def run_qa(writer, benchmark, models, args):
    subsets = ("fixed", "retrieved") if benchmark.frozen else ("fixed",)
    for model in models:
        repo = model["repo"]
        folder = repository_path(repo)
        try:
            tokenizer = AutoTokenizer.from_pretrained(str(folder), local_files_only=True, trust_remote_code=False)
            maximum = contract(repo, "qa", folder, tokenizer)["limit"]
            backend = TransformerBackend(repo, "qa", folder, args.backend, args.threads, tokenizer)
            for question in benchmark.labels:
                for subset in subsets:
                    if subset == "fixed":
                        evidence = benchmark.get_correct_contexts(question)
                    else:
                        evidence = benchmark.get_candidates(question)[:3]
                    if not evidence:
                        log(writer, event="unscorable", model=repo,id=question["id"], subset=subset, reason="No eligible local extraction")
                        continue
                    fixture = {
                        "evidence":"\n".join(item["text"] for item in evidence),
                        "question":question["question"],"answerable":question["answerable"],
                        "required_patterns":[pattern for assertion in question["expected_assertions"] if (pattern := assertion_regex(assertion))],
                    }
                    result = qa_span(backend, tokenizer, fixture, maximum)
                    begin, end = result["offset"]
                    running = 0
                    source = None
                    for item in evidence:
                        high = running + len(item["text"])
                        if begin >= running and end <= high:
                            source = item
                            break
                        running = high + 1
                    result.pop("token_ids")
                    result.pop("attention_masks")
                    log(writer, event="qa", model=repo, revision=model["revision"], backend=args.backend,
                        id=question["id"], group=question["group"], split=args.split, origin=question["origin"],
                        subset=subset, kind=question["kind"], answerability_threshold="raw, calibrate on development only",
                        source_anchor=source["id"] if source else None,
                        correct_source=(source is not None and any(evidence_match(source, gold) for gold in question["required_evidence"])),
                        **result)
        except Exception:
            log(writer, event="failed", model=repo, step="corpus-qa", traceback=traceback.format_exc())


@dataclass
class Benchmark:
    labels: list
    passages: dict
    frozen: dict

    def get_candidates(self, label):
        return [self.passages[anchor] for anchor in self.frozen.get(label["id"], []) if anchor in self.passages]

    def get_correct_contexts(self, label):
        if label["answerable"]:
            return [passage for gold in label["required_evidence"] if
                    (passage := next((item for item in self.passages.values() if evidence_match(item, gold)),None))]
        distractors = [item for item in self.passages.values() if is_eligible(item,label,"label_filters")]
        tokens = set(re.findall(r"\w+",label["question"].casefold()))
        return sorted(distractors,key=lambda item:-len(tokens & set(re.findall(r"\w+",item["text"].casefold()))))[:1]


def main(args):
    passages = {row["id"]:row for row in load(args.passages)}
    labels = pick_cases(load(args.labels), args.split, args.max_per_group)
    frozen = {}
    for source in args.frozen or []:
        frozen.update({row["id"]:row["candidate_anchors"] for row in load(source)
                       if row["event"] == "corpus_query" and row["method"] == "hybrid" and row["scope"] == "label_filters"
                       and row["model"] == args.freeze_model})
    benchmark = Benchmark(labels, passages, frozen)
    candidates = [model for model in load_models() if model["role"] == args.role and model["repo"] not in RESTRICTED]
    target = ROOT / "results" / (args.run + ".jsonl")
    with target.open("x", encoding="utf-8") as writer:
        log(writer,event="config", role=args.role, candidate_count=len(candidates), case_count=len(labels),
            frozen_count=len(frozen), split=args.split, threads=args.threads, backend=args.backend,
            label_sha256=sha256(args.labels), passage_sha256=sha256(args.passages), frozen_inputs=[str(path) for path in args.frozen or []])
        if args.role == "reranking":
            run_rerank(writer, benchmark, candidates, args)
        else:
            run_qa(writer, benchmark, candidates, args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=("qa","reranking"))
    parser.add_argument("--run", required=True)
    parser.add_argument("--labels", type=Path, default=ROOT.parent / "corpus" / "labels.jsonl")
    parser.add_argument("--passages", type=Path, default=ROOT.parent / "corpus" / "derived" / "passages.jsonl")
    parser.add_argument("--frozen", type=Path, nargs="*")
    parser.add_argument("--freeze-model", default="intfloat/multilingual-e5-small")
    parser.add_argument("--split", choices=("dev","test"), default="dev")
    parser.add_argument("--max-per-group", type=int, default=8)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--backend", choices=("onnx-fp32","onnx-int8","openvino-fp32","pytorch-fp32"), default="onnx-fp32")
    main(parser.parse_args())
