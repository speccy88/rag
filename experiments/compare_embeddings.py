from __future__ import annotations
import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np

from provision import ROOT, sha256
from provision_encoders import STATIC, STATIC_ONNX


def main(args):
    vector_rows={}
    for path in args.inputs:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            row=json.loads(line)
            if row["event"]=="measured" and "vector" in row and row.get("repeat")==0:
                vector_rows[row["model"],row["backend"],row["fixture"]]=row
    comparisons=defaultdict(list)
    for (model,backend,fixture),row in vector_rows.items():
        if backend in {"static-native","pytorch-fp32"}:
            continue
        if model==STATIC_ONNX:
            baseline=vector_rows.get((STATIC,"static-native",fixture))
        else:
            baseline=vector_rows.get((model,"pytorch-fp32",fixture))
        if not baseline:
            continue
        vector=np.asarray(row["vector"],dtype=np.float64)
        truth=np.asarray(baseline["vector"],dtype=np.float64)
        comparisons[model,backend,baseline["model"],baseline["backend"]].append({
            "fixture":fixture, "group":row["group"],"dimensions":vector.shape[0],
            "cosine":float(vector@truth/(np.linalg.norm(vector)*np.linalg.norm(truth))),
            "max_absolute_component_delta":float(np.max(np.abs(vector-truth))),
            "token_ids_match":row["token_ids"]==baseline["token_ids"],
            "attention_mask_matches":row["attention_mask"]==baseline["attention_mask"],
        })
    results=[]
    for (model,backend,reference,reference_backend),cases in sorted(comparisons.items()):
        results.append({"model":model,"backend":backend,"reference":reference,"reference_backend":reference_backend,
                        "n":len(cases),"lowest_cosine":min(row["cosine"] for row in cases),
                        "cases":cases})
    record={"input_files":[{"path":str(path),"sha256":sha256(path)} for path in args.inputs],"comparisons":results}
    args.output.write_text(json.dumps(record,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    for row in results:
        print(row["model"],row["backend"],row["n"],round(row["lowest_cosine"],6))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--inputs",type=Path,nargs="+",default=[ROOT/"results"/"encoders-all.jsonl",ROOT/"results"/"encoders-follow-up.jsonl"])
    parser.add_argument("--output",type=Path,default=ROOT/"results"/"encoder-numerical-parity.json")
    main(parser.parse_args())
