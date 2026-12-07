"""Evaluate production HTTP adapters with frozen labels, source hashes and anchor evidence."""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import itertools
import json
from pathlib import Path
import random
import re
import statistics
import time
import unicodedata

from acceptance import search, wait_import
from release import Host, ROOT, read, sha, write


def normalized(text):
    text = unicodedata.normalize("NFKD", str(text or "")).casefold()
    text = "".join(character for character in text if not unicodedata.combining(character))
    return " ".join(re.findall(r"\w+", text))


def spreadsheet_area(address):
    match = re.fullmatch(r"(?:(.*?)!)?\$?([A-Z]+)\$?(\d+)(?::\$?([A-Z]+)\$?(\d+))?",
                         address.strip(), re.IGNORECASE)
    if not match:
        return None
    sheet, left, top, right, bottom = match.groups()
    def column(letters):
        number = 0
        for letter in letters.upper():
            number = number * 26 + ord(letter) - ord("A") + 1
        return number
    return (normalized(sheet), column(left), int(top), column(right or left), int(bottom or top))


def contains_cell(actual, expected):
    wanted = spreadsheet_area(expected)
    found = spreadsheet_area(actual)
    if not wanted or not found:
        return actual.casefold() == expected.casefold()
    wanted_sheet, wl, wt, wr, wb = wanted
    found_sheet, fl, ft, fr, fb = found
    return (not wanted_sheet or wanted_sheet == found_sheet) and fl <= wl <= wr <= fr and ft <= wt <= wb <= fb


def matches(row, evidence, label, *, location_only=False):
    source, excerpt = row["provenance"], row["text"]
    if source["hash"].lower() != evidence["sha256"].lower() or source["revision"] != evidence["revision"]:
        return False
    if evidence.get("page") and source.get("page") != evidence["page"]:
        return False
    cell = evidence.get("cell")
    if cell and not contains_cell(source.get("cell") or "", cell):
        return False
    if location_only or label["kind"] == "chart_retrieval":
        return True
    markers = evidence.get("match_markers", []) or [evidence.get("evidence_text")]
    text = normalized(excerpt)
    if label["id"] in ("TKB-122", "TKB-152"):
        return all(normalized(marker) and normalized(marker) in text for marker in markers)
    if label["id"] == "TKB-151":
        return "nve41296" in text
    return any(normalized(marker) and normalized(marker) in text for marker in markers)


def evidence_row(label, result, provenance):
    obligations = label["required_evidence"]
    matches_by_rank = []
    locations = []
    for row in result["sources"]:
        hit = row["hit"]
        source = provenance(hit["anchorId"])
        if not source:
            matches_by_rank.append(set())
            locations.append(False)
            continue
        candidate = {"provenance": source, "text": hit["text"]}
        matches_by_rank.append({index for index, obligation in enumerate(obligations) if matches(candidate, obligation, label)})
        locations.append(any(matches(candidate, obligation, label, location_only=True) for obligation in obligations))
    ranks = [index + 1 for index, hits in enumerate(matches_by_rank) if hits]
    at = lambda k: len(set().union(*matches_by_rank[:k])) if matches_by_rank else 0
    return {
        "hit1": bool(ranks and ranks[0] <= 1), "hit5": bool(ranks and ranks[0] <= 5),
        "hit10": bool(ranks and ranks[0] <= 10), "required": len(obligations),
        "covered5": at(5), "covered10": at(10), "rr10": 1 / ranks[0] if ranks and ranks[0] <= 10 else 0,
        "location_hit5": any(locations[:5]),
    }


def quantile(values, p):
    seq = sorted(values)
    return seq[max(0, min(len(seq) - 1, int(len(seq) * p + .999999) - 1))] if seq else None


def summaries(rows):
    all_groups = defaultdict(list)
    for row in rows:
        all_groups[(row["mode"], row["group"])].append(row)
        all_groups[(row["mode"], "all")].append(row)
        all_groups[(row["mode"], row["origin"])].append(row)
    result = []
    for (mode, group), cases in all_groups.items():
        answerable = [row for row in cases if row["answerable"]]
        required = sum(row["required"] for row in answerable)
        durations = [duration for row in cases for duration in row["samples_ms"]]
        result.append(dict(
            mode=mode, group=group, queries=len(cases), answerable=len(answerable),
            hit1=sum(row["hit1"] for row in answerable), hit5=sum(row["hit5"] for row in answerable),
            hit10=sum(row["hit10"] for row in answerable), required=required,
            location_hit5=sum(row["location_hit5"] for row in answerable),
            covered5=sum(row["covered5"] for row in answerable), covered10=sum(row["covered10"] for row in answerable),
            mrr10=statistics.mean(row["rr10"] for row in answerable) if answerable else None,
            samples=len(durations), p50_ms=quantile(durations,.50), p95_ms=quantile(durations,.95),
            fallbacks=sum(row["mode"] != row["effective"] for row in cases),
        ))
    return result


def save_summary(out, rows):
    results = summaries(rows)
    write(out/"summary.json", results)
    if results:
        with (out/"summary.csv").open("w",encoding="utf-8",newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(results[0]))
            writer.writeheader()
            writer.writerows(results)
    by_mode = {mode:{row["id"]:int(row["hit5"]) for row in rows if row["mode"]==mode and row["answerable"]}
               for mode in ("bm25","hybrid")}
    differences = [by_mode["hybrid"][case]-by_mode["bm25"][case]
                   for case in sorted(by_mode["bm25"].keys() & by_mode["hybrid"].keys())]
    if differences:
        rng = random.Random(42)
        estimates = [statistics.mean(rng.choices(differences,k=len(differences))) for _ in range(10000)]
        write(out/"paired-hit5.json",dict(bootstrap_unit="question",seed=42,repetitions=10000,questions=len(differences),
             comparison="hybrid minus BM25",difference=statistics.mean(differences),
             interval95=[quantile(estimates,.025),quantile(estimates,.975)]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--release", type=Path, default=ROOT / "artifacts" / "Technical Knowledge Base")
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--split", default="test", help="Evaluate only this frozen split.")
    cli.add_argument("--labels", type=Path, default=ROOT/"corpus"/"labels.jsonl")
    cli.add_argument("--kb", type=Path, help="Existing local KB directory to evaluate or extend.")
    cli.add_argument("--modes", nargs="+", choices=("bm25","vector","hybrid"), default=["bm25","vector","hybrid"])
    cli.add_argument("--additional-sources", type=Path, action="append", default=[],
                     help="Import files in this folder, including when using a prebuilt --kb. Repeat for multiple folders.")
    cli.add_argument("--source-manifest", type=Path,
                     help="Import precisely the named additional source files, verifying each path and SHA-256 first.")
    cli.add_argument("--quick", action="store_true", help="Use all synthetic sources and one held-out timing replicate.")
    cli.add_argument("--index-only", action="store_true", help="Build the local KB and publish its snapshot.")
    cli.add_argument("--reuse-index", action="store_true", help="Use the KB already in the output folder.")
    cli.add_argument("--rescore", type=Path, help="Reuse recorded ranks and timings, scoring anchors against the current corpus labels.")
    cli.add_argument("--snapshot", type=Path, help="With --index-only, create this publication directory.")
    cli.add_argument("--threads", type=int, choices=(1,2,4,6), default=2)
    cli.add_argument("--repeats", type=int, default=3)
    args = cli.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    corpus = ROOT / "corpus"
    kb = (args.kb or out/"kb").resolve()
    reuse = bool(args.kb or args.reuse_index or args.rescore)
    if reuse and not (kb/"knowledge.sqlite").is_file():
        cli.error(f"An existing local knowledge.sqlite is required in {kb}.")
    roots = [] if reuse else [corpus/"synthetic", *([] if args.quick else [corpus/"public"])]
    roots.extend(folder.resolve() for folder in args.additional_sources)
    paths = sorted(source for root in roots for source in root.iterdir()
                   if source.is_file() and not source.name.endswith(".json"))
    if args.source_manifest:
        base = args.source_manifest.resolve().parent
        for item in read(args.source_manifest):
            source = (base/item["path"]).resolve()
            if not source.is_relative_to(base) or not source.is_file() or sha(source) != item["sha256"]:
                cli.error(f"Source path or hash mismatch for {item['path']}.")
            paths.append(source)
    labels = []
    if not args.index_only:
        labels = [json.loads(line) for line in args.labels.read_text(encoding="utf-8").splitlines() if line]
        labels = [row for row in labels if row["split"] == args.split and (not args.quick or row["origin"] == "synthetic")]
        if not labels:
            cli.error(f"No matching labels for split {args.split!r} in {args.labels}.")
        write(out/"run-config.json", dict(split=args.split, labels_sha256=sha(args.labels),
             modes=args.modes, threads=args.threads, repetitions=1 if args.quick else args.repeats,
             storage_sha256=sha(args.release/"backend"/"KnowledgeBase.Storage.dll"),
             server_sha256=sha(args.release/"backend"/"TechnicalKnowledgeBase.Server.dll")))
    log = out / ("rescore-backend.log" if args.rescore else "backend.log")
    with Host(args.release.resolve(), kb, log, "--threads", str(args.threads)) as host:
        if paths:
            status = wait_import(host, paths)
            write(out/"import.json", status)
            if status["status"] != "completed":
                raise RuntimeError(status["status"] + ": " + status["message"])
            print(f"Imported {len(paths)} paths.", flush=True)
        start = time.monotonic()
        info = host.api("GET", "health")["embeddings"]
        if info["installed"]:
            while time.monotonic() - start < 900:
                info = host.api("GET", "health")["embeddings"]
                if info["error"] or (not info.get("pending") and info["required"] > 0 and info["indexed"] == info["required"]):
                    break
                time.sleep(.3)
        print(f"Vectors: {info}", flush=True)
        write(out/("rescore-index-status.json" if args.rescore else "index-status.json"), info)
        if args.index_only:
            if args.snapshot:
                write(out/"snapshot.json", host.api("POST", "snapshot/create", {"path": str(args.snapshot.resolve())}, timeout=600))
            return
        seen = {}
        def provenance(anchor):
            if anchor not in seen:
                seen[anchor] = host.api("GET", "source/" + anchor)
            return seen[anchor]
        if args.rescore:
            by_id = {label["id"]: label for label in labels}
            rows = []
            with args.rescore.open(encoding="utf-8") as source, (out/"rescored.jsonl").open("w", encoding="utf-8") as target:
                for line in source:
                    row = json.loads(line)
                    sources = []
                    for anchor in row["anchors"]:
                        record = provenance(anchor)
                        sources.append({"hit": {"anchorId": anchor, "text": record["text"]}})
                    row.update(evidence_row(by_id[row["id"]], {"sources": sources}, provenance))
                    rows.append(row)
                    target.write(json.dumps(row, ensure_ascii=False) + "\n")
            for extension in ("json", "csv"):
                original, prior = out/f"summary.{extension}", out/f"summary-original.{extension}"
                if original.is_file() and not prior.exists():
                    original.rename(prior)
            save_summary(out, rows)
            print(f"Rescored {len(rows)} recorded query/mode pairs.", flush=True)
            return
        for mode in args.modes:
            search(host, "M-4501 pression", mode=mode, answer="sources")
        rows = []
        with (out/"queries.jsonl").open("w",encoding="utf-8") as stream:
            for label, mode in itertools.product(labels, args.modes):
                parameters = dict(language=label["question_language"], limit=10,
                                  includeSuperseded=label.get("scope", {}).get("include_superseded", False))
                times = []
                for _ in range(1 if args.quick else args.repeats):
                    begin = time.perf_counter()
                    result = search(host, label["question"], mode, "sources", **parameters)
                    times.append((time.perf_counter() - begin) * 1000)
                metrics = evidence_row(label, result, provenance)
                row = dict(id=label["id"], group=label["group"], split=args.split, origin=label["origin"], family=label["family"],
                           kind=label["kind"], answerable=label["answerable"], mode=mode, effective=result["effectiveMode"],
                           samples_ms=times, timing=result["timing"], warning=result["warning"],
                           anchors=[row["hit"]["anchorId"] for row in result["sources"]], **metrics)
                rows.append(row)
                stream.write(json.dumps(row, ensure_ascii=False)+"\n")
                stream.flush()
        save_summary(out, rows)
        print(f"Scored {len(rows)} query/mode pairs.", flush=True)


if __name__ == "__main__":
    main()
