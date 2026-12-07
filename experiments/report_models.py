from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from html import escape
import json
from pathlib import Path

from provision import ROOT
from provision_encoders import GENAI, RESTRICTED, load_models


def read(path):
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def percentile(rows, p):
    values = sorted(x for x in rows if isinstance(x, (int, float)))
    if not values:
        return None
    pos = (len(values) - 1) * p / 100
    lower = int(pos)
    return values[lower] + (pos - lower) * (values[min(lower + 1, len(values)-1)] - values[lower])


def fmt(value, digits=2):
    return "—" if value is None else f"{value:.{digits}f}" if isinstance(value,float) else str(value)


def val(rows, key):
    return [row[key] for row in rows if row.get(key) is not None]


def p50(rows, key):
    return percentile(val(rows,key), 50)


def p95(rows, key):
    return percentile(val(rows,key), 95)


def by(rows, key):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row[key]].append(row)
    return grouped


def generation_data():
    for path in sorted((ROOT / "results").glob("generation-*/generation.jsonl")):
        for row in read(path):
            if row["event"] == "measured":
                yield {"runtime":"llama.cpp b12977","run":path.parent.name,**row}
    paths = sorted((ROOT / "results").glob("genai-cpu-win*.jsonl"))
    for path in paths:
        for row in read(path):
            if row["event"] == "measured":
                yield {"runtime":"ORT GenAI 0.12.2","model":"smollm2-360m-genai-int4","run":path.stem,
                       "latency_ms":row["total_ms"],"timings":{
                            "prompt_per_second":row["prompt_tokens"] / row["prompt_ms"] * 1000,
                            "predicted_per_second":row["predicted_tokens"] / row["predicted_ms"] * 1000,
                        },**row}


def encoder_data():
    for path in sorted((ROOT / "results").glob("encoder*.jsonl")):
        for row in read(path):
            yield {"run":path.stem, **row}


def corpus_data():
    for path in sorted((ROOT / "results").glob("corpus-*.jsonl")):
        for row in read(path):
            yield {"run":path.stem, **row}


def counts(rows, pred):
    return f"{sum(bool(pred(row)) for row in rows)}/{len(rows)}"


def status_registry(encoders, generators, corpus):
    gen_manifest = json.loads((ROOT / "generation-artifacts.json").read_text(encoding="utf-8"))
    rows = []
    for model in load_models():
        name = model["repo"]
        record = {"role":model["role"], "model":name,"revision": model["revision"],"license":model["license"],
                  "source_url":f"https://huggingface.co/{name}/tree/{model['revision']}"}
        if name in RESTRICTED:
            explanation = (
                "Publisher license CC BY-NC-SA excludes ordinary workplace use."
                if name.startswith("cmarkea") else
                "LFM Open License v1.0 section 5 conditions commercial rights on the annual revenue threshold. Eligible organization status was not established."
            )
            rows.append({**record,"backend":"all","status":"license-restricted","finding":explanation})
            continue
        if name == GENAI:
            measured = [row for row in generators if row["runtime"].startswith("ORT")]
            rows.append({**record,"backend":"ORT GenAI Windows CPU INT4",
                         "status":"measured" if measured else "not completed",
                         "evidence":["results/genai-cpu-win.jsonl"] if measured else [],"samples":len(measured)})
            continue
        matching = [row for row in encoders if row.get("model") == name and row.get("event") == "measured"]
        variants = ("static-native",) if name == "minishlab/potion-multilingual-128M" else (
            ("static-onnx",) if name == "minishlab/potion-multilingual-128m-onnx" else ("pytorch-fp32", "onnx-fp32", "onnx-int8"))
        variants += ("openvino-fp32",) if name in {
            "intfloat/multilingual-e5-small","cross-encoder/ms-marco-MiniLM-L2-v2",
            "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1",
        } else ()
        for variant in variants:
            measured = [row for row in matching if row["backend"] == variant]
            errors = [row for row in encoders if row.get("model") == name and row.get("event") == "failed" and row.get("backend") in {variant,"preflight"}]
            semantic = [row for row in corpus if row.get("model") == name and row.get("backend") == variant and row["event"] in {"corpus_query","qa","reranking"}]
            rows.append({
                **record,"backend":variant,"status":"measured" if measured else "failed" if errors else "not completed",
                "samples":len(measured),"labelled_rows":len(semantic),
                "evidence":[f"results/{key}.jsonl" for key in sorted(set(row["run"] for row in measured+semantic))],
                "failed_attempts":[{"run":row["run"],"detail":row.get("error",row.get("step","See log"))} for row in errors],
            })
    for model in gen_manifest["models"]:
        matching = [row for row in generators if row.get("model") == model["id"]]
        rows.append({"role":"generation","status":"measured" if matching else "not completed","model":model["source"],
                     "revision":model["source_revision"], "license":model["license"], "sha256":model["sha256"],
                     "backend":f"llama.cpp b12977 {model['quantization']}", "samples":len(matching),
                     "source_url":f"https://huggingface.co/{model['repo']}/tree/{model['revision']}",
                     "evidence":[f"results/{run}/generation.jsonl" for run in sorted(set(row["run"] for row in matching))]})
    return rows


def table(columns, rows):
    thead = "".join(f"<th>{escape(str(title))}</th>" for title in columns)
    body = "".join(f"<tr>{''.join('<td>'+escape(fmt(value))+'</td>' for value in row)}</tr>" for row in rows)
    return f"<div class=scroll><table><thead><tr>{thead}</tr></thead><tbody>{body}</tbody></table></div>"


def generator_tables(generators):
    rows = []
    plots = []
    for name, group in sorted(by(generators,"model").items()):
        report = group
        latency = p50(report,"latency_ms")
        prompt = percentile([item["timings"]["prompt_per_second"] for item in report],50)
        tokens = percentile([item["timings"]["predicted_per_second"] for item in report],50)
        rows.append((name, len(report), counts(report,lambda x:x["fixture_pass"]), p50(report,"first_token_ms"),
                     p95(report,"first_token_ms"), latency, p95(report,"latency_ms"), prompt, tokens,
                     max(item["peak_working_set_bytes"] for item in report)/ (2**20)))
        plots.append((name, latency))
    language = [(name,lang,len(group),counts(group,lambda x:x["fixture_pass"]),
                 counts(group,lambda x:not x["forbidden_matches"]),p50(group,"latency_ms"))
                for name, records in sorted(by(generators,"model").items())
                for lang,group in sorted(by(records,"group").items())]
    maxms = max((value for _,value in plots),default=1)
    bars = "".join(
        f"<div class=bar-row><strong>{escape(name)}</strong><div class=bar style='--width:{value/maxms*100:.2f}%'><div></div></div>"
        f"<span>{value/1000:.2f} s</span></div>" for name,value in sorted(plots,key=lambda x:x[1])
    )
    return (
        table(["Model", "n", "Checks pass", "TTFT p50 ms", "TTFT p95 ms", "Total p50 ms", "Total p95 ms",
               "Prompt tok/s p50","Output tok/s p50","Peak MiB"], rows)
        + "<figure><figcaption>Median total latency on six fixed-evidence probes, repeated twice</figcaption>" + bars + "</figure>"
        + table(["Model", "Group","n","Checks pass","No forbidden matched","p50 ms"],language)
    )


def write_csv_exports(encoders, generators, corpus):
    rows_by_file = {
        "generation-timings.csv": [
            {key: row.get(key) for key in (
                "run", "runtime", "model", "group", "probe", "repeat", "fixture_pass",
                "latency_ms", "first_token_ms", "peak_working_set_bytes"
            )} | {
                "prompt_tokens_per_second": row["timings"]["prompt_per_second"],
                "decode_tokens_per_second": row["timings"]["predicted_per_second"],
            }
            for row in generators
        ],
        "encoder-timings.csv": [
            {key: row.get(key) for key in (
                "run", "role", "model", "backend", "fixture", "group", "repeat",
                "tokenizer_ms", "model_ms", "cosine_to_pytorch"
            )}
            for row in encoders if row["event"] == "measured"
        ],
        "retrieval-ranks.csv": [
            {key: row.get(key) for key in (
                "run", "model", "backend", "split", "origin", "group", "id", "method",
                "scope", "answerable", "first", "found5", "found10", "expected",
                "expected_available", "tokenizer_ms", "model_ms", "exact_search_ms", "bm25_ms", "fusion_ms"
            )}
            for row in corpus if row["event"] == "corpus_query"
        ],
    }
    for filename, records in rows_by_file.items():
        if records:
            with (ROOT / "results" / filename).open("w", encoding="utf-8-sig", newline="") as writer:
                output = csv.DictWriter(writer, fieldnames=list(records[0]))
                output.writeheader()
                output.writerows(records)


def encoder_table(encoders):
    rows = []
    matched = defaultdict(list)
    startup = {}
    for row in encoders:
        if row["event"] == "startup":
            startup[(row["run"],row["model"],row["backend"])] = row
        elif row["event"] == "measured":
            matched[(row["run"],row["role"],row["model"],row["backend"])].append(row)
    for (name,role,model,backend),items in sorted(matched.items()):
        if name == "encoder-first":
            continue
        # The first legacy export restored the Torch wrapper to train mode.
        exported_reference = name == "encoders-all" and backend == "pytorch-fp32" and (
            role == "qa" or model == "ibm-granite/granite-embedding-107m-multilingual"
        )
        if exported_reference:
            continue
        timing = startup[(name,model,backend)]
        cosine = (None if name == "encoders-all" and model == "ibm-granite/granite-embedding-107m-multilingual"
                  else p50(items,"cosine_to_pytorch"))
        rows.append((name,role,model,backend,len(items),p50(items,"model_ms"),p95(items,"model_ms"),p50(items,"tokenizer_ms"),
                     timing["startup_ms"], timing["artifact_bytes"]/(2**20),cosine))
    return table(["Run","Role","Model","Backend","n","Model p50 ms","Model p95 ms","Tokenizer p50 ms",
                  "Load ms","Artifact MiB","Cosine to FP32 p50"],rows)


def corp_tables(corpus):
    observed = defaultdict(list)
    for row in corpus:
        if row["event"] == "corpus_query" and row["answerable"]:
            observed[(row["run"],row["model"],row["backend"],row["scope"],row["origin"],row["group"],row["method"])].append(row)
    rows = []
    for key, group in sorted(observed.items()):
        hit = lambda limit: counts(group,lambda x:0 < x["first"] <= limit)
        mrr = sum((1 / row["first"] if row["first"] else 0.0) for row in group) / len(group)
        total = sum(row["expected"] for row in group)
        aggregate = lambda key:f"{sum(row[key] for row in group)}/{total}"
        rows.append((*key, len(group),hit(1),hit(5),hit(10),aggregate("found5"),
                     aggregate("found10"),aggregate("expected_available"),mrr))
    comparisons = defaultdict(list)
    for row in corpus:
        if row["event"] == "reranking":
            comparisons[(row["run"],row["model"],row["group"],row["depth"])].append(row)
    rr = [(*key,len(r),counts(r,lambda x:x["first"]==1),counts(r,lambda x:0<x["first"]<=5),p50(r,"model_ms"))
          for key,r in sorted(comparisons.items())]
    qa = defaultdict(list)
    for row in corpus:
        if row["event"] == "qa":
            qa[(row["run"],row["model"],row["group"],row["subset"])].append(row)
    qrows = []
    for key, group in sorted(qa.items()):
        earned = [row for row in group if row["answerable"] and row["required_assertions"]]
        negatives = [row for row in group if not row["answerable"]]
        qrows.append((*key,len(group),counts(earned,lambda row:row["correct_source"] and all(row["required_assertions"])),
                      len(negatives),p50(group,"model_ms")))
    return (
        table(["Run","Model","Backend","Scope","Origin","Group","Method","Answerable n","Hit@1","Hit@5","Hit@10",
               "Recall@5","Recall@10","Evidence available","MRR@10"],rows),
        table(["Run","Model","Group","Depth","n","Hit@1","Hit@5","Model p50 ms"],rr),
        table(["Run","Model","Group","Evidence mode","n","All regex assertions + correct source",
               "Unanswerable n", "Model p50 ms"],qrows),
    )


def fused_holdout_table():
    file = ROOT / "results" / "fusion-held-out.json"
    if not file.is_file():
        return "<p>The frozen full-corpus fusion report was unavailable at report generation.</p>"
    data = json.loads(file.read_text(encoding="utf-8"))
    tuned = data["selected"]["groups"]
    baseline = data["equal_weight_baseline"]["groups"]
    rows = [
        (key, f"{value['hit5']}/{value['n']}", f"{baseline[key]['hit5']}/{baseline[key]['n']}", value["mrr10"], baseline[key]["mrr10"])
        for key, value in sorted(tuned.items())
    ]
    interval = data["paired_hit5"]["paired_percentile_interval"]
    delta = data["paired_hit5"]["absolute_delta"]
    return (
        f"<p>The paired Hit@5 difference is {100*delta:+.1f} percentage points with a percentile interval "
        f"from {100*interval[0]:+.1f} to {100*interval[1]:+.1f} points.</p>"
        + table(["Held-out group", "Tuned Hit@5", "Equal-weight Hit@5", "Tuned MRR@10", "Equal-weight MRR@10"], rows)
    )


CSS = """
*{box-sizing:border-box} body{background:#ebf2f3;color:#172d35;margin:0;font:14px 'Segoe UI',sans-serif}
main{max-width:1420px;margin:auto;padding:36px 30px} header{border-bottom:2px solid #3b747a;padding:0 0 22px}
h1{font-size:42px;letter-spacing:-1px;margin:0 0 8px} h2{font-size:24px;margin:28px 0 12px}
p{line-height:1.55;max-width:960px} .scroll{background:white;overflow:auto;border:1px solid #c9d9dc;border-radius:8px;margin:14px 0}
table{width:100%;border-collapse:collapse;text-align:left;border-spacing:0} td,th{padding:9px 10px;white-space:nowrap}
th{background:#edf5f6;font-weight:650;color:#235056} tr:not(:last-child)>td{border-bottom:1px solid #e7eded}
tr:hover td{background:#f5fbfb} footer{padding-top:22px;border-top:1px solid #b5cbd0;margin-top:32px}
figure{background:white;padding:17px 20px;border:1px solid #c9d9dc;border-radius:8px;margin:16px 0;max-width:850px}
figcaption{font-weight:650;margin-bottom:12px}.bar-row{display:grid;grid-template-columns:180px 1fr 65px;gap:12px;align-items:center;margin:8px 0}
.bar{background:#edf5f6;height:17px;border-radius:3px}.bar div{width:var(--width);background:#347d81;height:100%;border-radius:3px}
"""


def main(args):
    encoders, generators, corpus = list(encoder_data()), list(generation_data()), list(corpus_data())
    registry = status_registry(encoders,generators,corpus)
    write_csv_exports(encoders, generators, corpus)
    (ROOT/"results"/"model-status-registry.json").write_text(json.dumps(registry,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    args.output.parent.mkdir(parents=True,exist_ok=True)
    corpus_table, rerank_table, qa_table = corp_tables(corpus)
    status_table = table(["Role","Model","Backend","Status","Raw smoke rows","Labelled rows","License"],
                         [(r["role"],r["model"],r["backend"],r["status"],r.get("samples"),r.get("labelled_rows"),r["license"]) for r in registry])
    args.output.write_text(f"""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Technical Knowledge Base CPU model evidence</title><style>{CSS}</style><main>
<header><h1>CPU model evidence</h1><p>Technical Knowledge Base &middot; Windows 11 Pro build 26300 &middot; Intel Core i5-9500T, 6 cores &middot; Balanced power</p></header>
<h2>Generation</h2><p>Six fixed industrial-evidence fixtures, two warm repetitions, two configured inference threads, 128 output tokens, greedy decoding.
Checks cover regular-expression assertions, forbidden numeric values and exact citation IDs. They can pass when a model gives unsafe surrounding claims or uses the wrong language.
Run windows overlapped with other development activity, so these latency summaries carry resource contention.</p>
{generator_tables(generators)}
<h2>Vector retrieval on frozen language groups</h2><p>Exact cosine over development or held-out windows. Label-filter scope applies collection family, language and revision before ranking.
Each required evidence match checks source hash, revision and an extracted page, cell or section reference.
BM25 and hybrid use the same anchors. Deduplicated anchor rank is evaluated independently of vector score.</p>
{corpus_table}
<h2>Frozen weighted-fusion test</h2>{fused_holdout_table()}
<h2>Reranking on frozen candidate lists</h2><p>English-only cross-encoder results outside English are exploratory. Timing columns exclude initial retrieval.</p>{rerank_table}
<h2>Extractive QA</h2><p>Short development slices use local extracted evidence. Regex assertion coverage and provenance are shown with sample counts.
These rows do not certify abstention. Raw null logit margins and span offsets remain available.</p>{qa_table}
<h2>Native encoder runtime checks</h2><p>PyTorch FP32 uses CPU tensors. ONNX explicitly chooses CPUExecutionProvider. OpenVINO compiles for CPU.
Static models use their published native or ONNX contracts. Artifact size is graph or weight bytes, excluding common tokenizer files.</p>{encoder_table(encoders)}
<h2>Candidate outcomes</h2><p>Measured means inference returned successfully for stated inputs. Corpus quality and production acceptance remain separately scoped.</p>
{status_table}<footer>Rebuild with experiments/report_models.py. The JSONL and registry are available in experiments/results.</footer></main></html>""",encoding="utf-8")
    print(str(args.output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT.parent/"docs"/"model-comparison.html")
    main(parser.parse_args())
