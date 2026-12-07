"""Audit deterministic answer coverage, labelled assertions and cited anchors."""
import argparse
import csv
import itertools
import json
from pathlib import Path
import re

from acceptance import search
from benchmark import evidence_row, normalized
from release import Host, ROOT, write


def assertion_found(assertion, answer):
    value = str(assertion["value"])
    unit = str(assertion.get("unit") or "")
    expected = re.fullmatch(r"[-−]?\d+(?:[.,]\d+)?", value)
    if expected:
        numeric = float(value.replace("−","-").replace(",","."))
        candidates = re.finditer(r"(?<![\w.,])[-−]?\d+(?:[.,]\d+)?(?![\w.,])",answer)
        tolerance = float(assertion.get("tolerance") or 0)
        return any(abs(float(match.group().replace("−","-").replace(",","."))-numeric) <= tolerance+1e-12
                   and (not unit or normalized(answer[match.end():match.end()+max(len(unit)*3,8)]).startswith(normalized(unit)))
                   for match in candidates)
    phrase = normalized(value)
    return bool(phrase and (" " + phrase + " ") in (" " + normalized(answer) + " "))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--release", type=Path, default=ROOT/"artifacts"/"Technical Knowledge Base")
    cli.add_argument("--kb", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True)
    labels = [json.loads(line) for line in (ROOT/"corpus"/"labels.jsonl").read_text(encoding="utf-8").splitlines()]
    labels = [label for label in labels if label["split"]=="test"]
    rows = []
    modes = ("facts","extractive","summary","document-summary")
    with Host(args.release,args.kb,out/"backend.log","--background-indexing","false") as host:
        records = {}
        def provenance(anchor):
            if anchor not in records:
                records[anchor] = host.api("GET","source/"+anchor)
            return records[anchor]
        with (out/"answers.jsonl").open("w",encoding="utf-8") as stream:
            for case,mode in itertools.product(labels,modes):
                result = search(host,case["question"],"hybrid",mode,language=case["response_language"],limit=10,
                                includeSuperseded=case.get("scope",{}).get("include_superseded",False))
                answer = result["answer"]
                has_answer = not answer["abstained"] and bool(answer["text"])
                checks = [assertion_found(assertion, answer["text"]) for assertion in case["expected_assertions"]]
                citations = set(answer["citations"])
                cited = [row for row in result["sources"] if row["citation"] in citations]
                evidence = evidence_row(case,{"sources":cited},provenance)
                row = dict(id=case["id"],group=case["group"],origin=case["origin"],kind=case["kind"],mode=mode,
                           answered=has_answer,answerable=case["answerable"],answer=answer["text"],
                           required_assertions=len(checks),matched_assertions=sum(checks),citations=sorted(citations),
                           valid_ids=bool(citations) and len(cited)==len(citations),
                           expected_anchors=evidence["required"],cited_gold_anchors=evidence["covered10"],
                           total_ms=result["timing"]["totalMs"])
                rows.append(row)
                stream.write(json.dumps(row,ensure_ascii=False)+"\n")
    totals = []
    for mode, group in itertools.product(modes,("all","en_en","fr_fr","fr_en","en_fr","mixed","public","synthetic")):
        group_rows = [row for row in rows if row["mode"]==mode and (group=="all" or group in (row["group"],row["origin"]))]
        answered = [row for row in group_rows if row["answered"]]
        true_answered = [row for row in answered if row["answerable"]]
        totals.append(dict(mode=mode,group=group,questions=len(group_rows),answered=len(answered),
                           false_answers=sum(not row["answerable"] for row in answered),
                           false_abstentions=sum(row["answerable"] and not row["answered"] for row in group_rows),
                           fully_checked_answers=sum(row["required_assertions"] > 0 and row["matched_assertions"]==row["required_assertions"]
                                                     and row["expected_anchors"]>0 and row["cited_gold_anchors"]==row["expected_anchors"]
                                                     for row in true_answered),
                           answered_with_valid_ids=sum(row["valid_ids"] for row in answered)))
    write(out/"summary.json",totals)
    with (out/"summary.csv").open("w",encoding="utf-8",newline="") as stream:
        writer = csv.DictWriter(stream,fieldnames=list(totals[0]))
        writer.writeheader()
        writer.writerows(totals)
    print(f"Scored {len(rows)} deterministic answer observations.")


if __name__ == "__main__":
    main()
