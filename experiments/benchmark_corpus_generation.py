from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import traceback

import psutil

from benchmark_corpus_answers import Benchmark, assertion_regex, pick_cases, load
from benchmark_generation import ROOT, run_case, server, write
from provision import sha256


def selected_cases(labels, split, per_group):
    pool = pick_cases(labels, split, 0)
    result = []
    for group in ("en_en","fr_fr","fr_en","en_fr","mixed"):
        subset = [label for label in pool if label["group"] == group]
        filter_positive = [label for label in subset if label["answerable"] and label["kind"] in {"table","conflict","fact","compare","conditions"}]
        if filter_positive:
            result.append(filter_positive[0])
        else:
            result.extend([label for label in subset if label["answerable"]][:1])
        result.extend([label for label in subset if not label["answerable"]][:1])
        more = [label for label in subset if label not in result]
        result.extend(more[:max(0, per_group - 2)])
    return result


def passage_window(text, markers, limit):
    """Stable display window centered near a matched gold marker where available."""
    if len(text) <= limit:
        return text
    lower = text.casefold()
    index = next((lower.find(marker.casefold()) for marker in markers if lower.find(marker.casefold()) != -1), 0)
    start = min(max(0,index - limit//3),len(text)-limit)
    return text[start:start+limit]


def fixture_rows(benchmark, labels):
    for label in labels:
        for mode in (("fixed","retrieved") if benchmark.frozen else ("fixed",)):
            items = benchmark.get_correct_contexts(label) if mode == "fixed" else benchmark.get_candidates(label)[:4]
            if not items:
                continue
            evidence = []
            citations = []
            links = {}
            for idx, source in enumerate(items,1):
                source_id=f"S{idx}"
                match_markers=[]
                for gold in label["required_evidence"]:
                    if source["path"]==gold["path"] and source.get("page")==gold.get("page") and source.get("cell")==gold.get("cell"):
                        citations.append(source_id)
                        if mode=="fixed":
                            match_markers.extend(gold.get("match_markers") or [])
                context=passage_window(source["text"],match_markers,512)
                evidence.append(f"[{source_id}] {source['path']}; {source.get('section') or ''}; revision {source.get('revision') or ''}\n{context}")
                links[source_id]=source["id"]
            patterns = [pattern for assertion in label["expected_assertions"] if (pattern:=assertion_regex(assertion))]
            if not label["answerable"]:
                patterns.append(r"\bINSUFFICIENT_EVIDENCE\b")
            yield {
                "fixture": {
                    "id": label["id"],"question":label["question"],"language":label["response_language"],
                    "group":label["group"],"evidence":"\n".join(evidence),"answerable":label["answerable"],
                    "required_patterns":patterns,"forbidden_patterns":[],"citations":sorted(set(citations)),
                },"source_anchors":links,"subset":mode,"origin":label["origin"],"kind":label["kind"],
            }


def main(args):
    labels=load(args.labels)
    passages={row["id"]:row for row in load(args.passages)}
    frozen={}
    for path in args.frozen or []:
        frozen.update({row["id"]:row["candidate_anchors"] for row in load(path) if
                       row["event"]=="corpus_query" and row["method"]=="hybrid" and row["scope"]=="label_filters"
                       and row["model"]==args.freeze_model and row["split"]==args.split})
    cases=selected_cases(labels,args.split,args.per_group)
    benchmark=Benchmark(cases,passages,frozen)
    fixtures=list(fixture_rows(benchmark,cases))
    options=json.loads((ROOT/"generation-artifacts.json").read_text(encoding="utf8"))["models"]
    models=[row for row in options if row["quantization"]=="Q4_K_M" and (not args.models or row["id"] in args.models)]
    location=ROOT/"results"/args.run
    location.mkdir(parents=True,exist_ok=False)
    output=location/"generation-corpus.jsonl"
    write({"event":"config","labels":len(cases),"rows":len(fixtures),"seed":874,"models":[row["id"] for row in models],
           "split":args.split,"context":2048,"tokens":args.tokens,"threshold":"regex and precise citation IDs",
           "label_sha256":sha256(args.labels),"passage_sha256":sha256(args.passages),"corpus_candidate_runs":[str(path) for path in args.frozen or []]},output)
    for model in models:
        try:
            with server(model,args,location) as (url,session,process,startup,command):
                write({"event":"startup","model":model["id"],"startup_ms":startup,"command":command,"sha256":model["sha256"]},output)
                for item in fixtures:
                    measured=run_case(url,session,item["fixture"],args)
                    write({"event":"corpus_generation","model":model["id"],**measured,
                           "source_anchors":item["source_anchors"],"subset":item["subset"],"origin":item["origin"],
                           "kind":item["kind"],"peak_working_set_bytes":process.memory_info().peak_wset},output)
        except Exception:
            write({"event":"failed","model":model["id"],"error":traceback.format_exc()},output)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--run",required=True)
    parser.add_argument("--labels", type=Path, default=ROOT.parent/"corpus"/"labels.jsonl")
    parser.add_argument("--passages",type=Path,default=ROOT.parent/"corpus"/"derived"/"passages.jsonl")
    parser.add_argument("--split", choices=("dev","test"), default="dev")
    parser.add_argument("--threads",type=int,default=2,choices=(1,2,4,6))
    parser.add_argument("--tokens",type=int,default=128)
    parser.add_argument("--per-group",type=int,default=2)
    parser.add_argument("--models",nargs="*")
    parser.add_argument("--frozen",type=Path,nargs="*")
    parser.add_argument("--freeze-model",default="ibm-granite/granite-embedding-107m-multilingual")
    main(parser.parse_args())
