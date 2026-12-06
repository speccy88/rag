from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path

from provision import ROOT, sha256


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def result(rows, threshold):
    answered = [row for row in rows if row["null_margin"] > threshold]
    abstained = [row for row in rows if row["null_margin"] <= threshold]
    positives=sum(row["answerable"] for row in rows)
    negatives=len(rows)-positives
    true_positive=sum(row["answerable"] for row in answered)
    true_negative=sum(not row["answerable"] for row in abstained)
    value_and_source=sum(
        row["answerable"] and row["correct_source"] and bool(row["required_assertions"]) and all(row["required_assertions"])
        for row in answered
    )
    return {
        "n":len(rows),"answerable":positives,"unanswerable":negatives,
        "answered":len(answered),"correct_abstentions":true_negative,"false_abstentions":positives-true_positive,
        "answered_unanswerable":negatives-true_negative,"answered_with_all_assertions_and_source":value_and_source,
        "balanced_answerability_accuracy": ((true_positive/positives)+(true_negative/negatives))/2 if positives and negatives else None,
    }


def freeze(path):
    grouped=defaultdict(list)
    for row in read(path):
        if row.get("event")=="qa" and row["split"]=="dev":
            grouped[row["model"],row["subset"]].append(row)
    output={}
    for (model,subset), rows in grouped.items():
        margins=sorted(set(row["null_margin"] for row in rows))
        thresholds=[margins[0]-1,*((a+b)/2 for a,b in zip(margins,margins[1:])),margins[-1]+1]
        composite=lambda record:record[1]["balanced_answerability_accuracy"] or -1
        if not any(row["answerable"] for row in rows) or not any(not row["answerable"] for row in rows):
            continue
        threshold,overall=max(((threshold,result(rows,threshold)) for threshold in thresholds),
                              key=lambda record:(composite(record),record[1]["answered_with_all_assertions_and_source"],record[0]))
        grouped_language={lang:result([row for row in rows if row["group"]==lang],threshold)
                          for lang in sorted(set(row["group"] for row in rows))}
        output[model+"|"+subset]={"threshold":threshold,"overall":overall,"language_groups":grouped_language}
    return output


def holdout(path, frozen):
    grouped=defaultdict(list)
    for row in read(path):
        if row.get("event")=="qa" and row["split"]=="test":
            grouped[row["model"]+"|"+row["subset"]].append(row)
    output={}
    for key, rows in grouped.items():
        if key in frozen:
            threshold=frozen[key]["threshold"]
            output[key]={"threshold":threshold,"overall":result(rows,threshold),
                         "language_groups":{lang:result([row for row in rows if row["group"]==lang],threshold)
                                            for lang in sorted(set(row["group"] for row in rows))}}
    return output


def main(args):
    frozen=freeze(args.development)
    output={"development_sha256":sha256(args.development),"thresholds":frozen,
            "selection":"Maximum balanced answerability accuracy on development with supported assertions then higher threshold as tie-breakers."}
    if args.holdout:
        output["test"]=holdout(args.holdout,frozen)
        output["test_sha256"]=sha256(args.holdout)
    args.output.write_text(json.dumps(output,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(str(args.output),len(frozen))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--development",required=True,type=Path)
    parser.add_argument("--holdout",type=Path)
    parser.add_argument("--output",type=Path,default=ROOT/"results"/"qa-calibration.json")
    main(parser.parse_args())
