"""Compare paired retrieval runs, with family-cluster bootstrap and evidence availability."""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import gzip
import hashlib
import json
from pathlib import Path
import random
import sqlite3

from benchmark import matches, quantile
from release import read, write


def read_rows(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def by_group(rows):
    groups = defaultdict(list)
    for item in rows:
        for group in ("all", item["group"], item["origin"]):
            groups[group].append(item)
    return groups


def compare(args):
    labels = {r["id"]: r for r in read_rows(args.labels)}
    left = {r["id"]: r for r in read_rows(args.before) if r["mode"] == args.before_mode}
    right = {r["id"]: r for r in read_rows(args.after) if r["mode"] == args.after_mode}
    if not left or left.keys() != right.keys():
        raise ValueError("Baseline and candidate must contain the same nonempty question set.")
    rows = []
    for key, before in left.items():
        after, label = right[key], labels[key]
        if any(before[field] != after[field] or before[field] != label[field]
               for field in ("group","origin","answerable","split")) or before["required"] != after["required"]:
            raise ValueError("Unpaired metadata for " + key)
        rows.append(dict(id=key, family=label["family"], group=before["group"], origin=before["origin"],
                         answerable=before["answerable"], before=before, after=after))

    summaries = []
    for group, cases in by_group(rows).items():
        scored = [r for r in cases if r["answerable"]]
        if not scored:
            continue
        record = {"group":group, "queries":len(cases), "answerable":len(scored)}
        multiple = [row for row in scored if row["before"]["required"] > 1]
        record["multiple_evidence_questions"] = len(multiple)
        for at in (5, 10):
            for phase in ("before", "after"):
                record[f"{phase}_all_multiple_evidence_at{at}"] = sum(
                    row[phase][f"covered{at}"] == row[phase]["required"] for row in multiple)
        for metric in ("hit1","hit5","hit10","covered5","covered10","required"):
            for phase in ("before","after"):
                record[f"{phase}_{metric}"] = sum(r[phase][metric] for r in scored)
        for phase in ("before","after"):
            latencies = [s for r in cases for s in r[phase]["samples_ms"]]
            record[f"{phase}_samples"] = len(latencies)
            record[f"{phase}_p50_ms"] = quantile(latencies, .50)
            record[f"{phase}_p95_ms"] = quantile(latencies, .95)
            record[f"{phase}_mrr10"] = sum(r[phase]["rr10"] for r in scored) / len(scored)
            record[f"{phase}_fallbacks"] = sum(r[phase]["mode"] != r[phase]["effective"] for r in cases)
        differences = defaultdict(list)
        for r in scored:
            differences[r["family"]].append(int(r["after"]["hit5"]) - int(r["before"]["hit5"]))
        deltas = [d for ds in differences.values() for d in ds]
        record.update(families=len(differences), gains=deltas.count(1), losses=deltas.count(-1),
                      delta_pp=100 * sum(deltas)/len(deltas))
        lo = hi = None
        if len(differences) >= 2:
            randomizer = random.Random(61)
            sums = [(sum(group_deltas),len(group_deltas)) for group_deltas in differences.values()]
            boot = []
            for _ in range(10000):
                chosen = randomizer.choices(sums, k=len(sums))
                boot.append(100 * sum(delta for delta,_ in chosen) / sum(size for _,size in chosen))
            lo, hi = quantile(boot,.025), quantile(boot,.975)
        record.update(cluster_ci95_low_pp=lo, cluster_ci95_high_pp=hi)
        summaries.append(record)
    args.out.mkdir(parents=True, exist_ok=True)
    write(args.out/"paired.json", {"before_mode":args.before_mode,"after_mode":args.after_mode,
          "bootstrap":"sample source families with replacement; paired query-weighted ratio within each resample",
          "bootstrap_seed":61,"bootstrap_draws":10000,"groups":summaries})
    with (args.out/"paired.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=summaries[0])
        writer.writeheader()
        writer.writerows(summaries)
    write(args.out/"discordant.json", [
        {"id":r["id"],"group":r["group"],"family":r["family"],"before_hit5":r["before"]["hit5"],"after_hit5":r["after"]["hit5"]}
        for r in rows if r["answerable"] and r["before"]["hit5"] != r["after"]["hit5"]])
    print(json.dumps(summaries[0]))


def availability(args):
    rows = []
    with sqlite3.connect(args.db.resolve().as_uri()+"?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        by_hash = defaultdict(list)
        for row in db.execute("SELECT r.hash,r.revision,r.superseded,a.page,a.cell,a.raw_text,a.id "
                              "FROM revisions r JOIN anchors a ON a.revision_id=r.id"):
            by_hash[row["hash"].lower()].append(dict(row))
        for label in read_rows(args.labels):
            if label["split"] != args.split or not label["answerable"]:
                continue
            allowed_old = label.get("scope",{}).get("include_superseded",False)
            obligations = []
            for gold in label["required_evidence"]:
                anchors = [record for record in by_hash[gold["sha256"].lower()] if allowed_old or not record["superseded"]]
                hits = [record["id"] for record in anchors if matches(
                    {"provenance":record,"text":record["raw_text"]},gold,label)]
                obligations.append({"source":gold["path"],"matching_anchors":hits,"indexed_candidates":len(anchors)})
            rows.append({"id":label["id"],"family":label["family"],"group":label["group"],"origin":label["origin"],
                         "obligations":obligations,"possible_hit":any(o["matching_anchors"] for o in obligations)})
    args.out.mkdir(parents=True, exist_ok=True)
    write(args.out/"availability.json", rows)
    totals = [{"group":g,"scored":len(group),"possible_hits":sum(r["possible_hit"] for r in group),
               "obligations":sum(len(r["obligations"]) for r in group),
               "possible_obligations":sum(bool(o["matching_anchors"]) for r in group for o in r["obligations"])}
              for g, group in by_group(rows).items()]
    write(args.out/"availability-summary.json", totals)
    print(json.dumps(totals[0]))


def verify_replay(args):
    """Verify question order, ordered anchors, strict metrics and run metadata for the release."""
    certificate = {"ignore_in_query_records":["samples_ms","timing"],"splits":[]}
    excluded = set(certificate["ignore_in_query_records"])
    for split in ("dev","historical","fresh"):
        original = args.frozen_root / (split+"-frozen")
        replay = args.replay_root / split
        baseline = read(original/"run-config.json")
        candidate = read(replay/"run-config.json")
        for key in ("split","labels_sha256","modes","threads"):
            if baseline[key] != candidate[key]:
                raise ValueError(f"{split} configuration mismatch in {key}")
        streams = []
        records = []
        for folder in (original,replay):
            rows = [{key:value for key,value in row.items() if key not in excluded}
                    for row in read_rows(folder/"queries.jsonl")]
            data = b"".join((json.dumps(row, ensure_ascii=False, separators=(",",":"), sort_keys=True)
                            + "\n").encode("utf-8") for row in rows)
            records.append(rows)
            streams.append(data)
        keys = [(r["id"],r["mode"]) for r in records[0]]
        if not keys or len(keys) != len(set(keys)) or keys != [(r["id"],r["mode"]) for r in records[1]]:
            raise ValueError(f"{split} has missing, duplicated or reordered queries")
        different = [key for key,left,right in zip(keys,*records) if left != right]
        certificate["splits"].append(dict(
            split=split,queries=len(keys),ordered_anchors=sum(len(row["anchors"]) for row in records[0]),
            records_equal=streams[0] == streams[1],differences=different,
            frozen_records_sha256=hashlib.sha256(streams[0]).hexdigest(),
            release_records_sha256=hashlib.sha256(streams[1]).hexdigest(),
            frozen_config=baseline,release_config=candidate))
    certificate["passed"] = all(s["records_equal"] for s in certificate["splits"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    write(args.out, certificate)
    if not certificate["passed"]:
        raise ValueError(f"Rank replay differs. See {args.out}")
    print(f"All {sum(s['queries'] for s in certificate['splits'])} replayed rankings match.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("paired")
    for key in ("before","after"):
        p.add_argument("--"+key, type=Path, required=True)
        p.add_argument("--"+key+"-mode", required=True)
    a = commands.add_parser("availability")
    a.add_argument("--db", type=Path, required=True)
    a.add_argument("--split", required=True)
    v = commands.add_parser("verify-replay")
    for key in ("frozen-root","replay-root","out"):
        v.add_argument("--"+key, type=Path, required=True)
    for command in (a,p):
        command.add_argument("--labels", type=Path, required=True)
        command.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    {"paired":compare, "availability":availability, "verify-replay":verify_replay}[args.command](args)

if __name__ == "__main__":
    main()
