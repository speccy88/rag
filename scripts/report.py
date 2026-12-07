"""Generate a local HTML comparison and acceptance report from observed outputs."""
import argparse
import html
import json
from pathlib import Path

from release import ROOT, read


def esc(value):
    return html.escape(str(value))


def table(headers, rows):
    head = "".join(f'<th scope="col">{esc(header)}</th>' for header in headers)
    body = "".join("<tr>"+"".join("<td>"+esc(value)+"</td>" for value in row)+"</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def holdout(path):
    if not path.is_file():
        return "<p>The packaged-adapter held-out run is pending. See the separately measured model comparison.</p>"
    rows = read(path)
    compiled = []
    for row in rows:
        n, m = row["answerable"], row["required"]
        compiled.append((row["mode"],row["group"],f"{row['hit1']}/{n}",f"{row['hit5']}/{n}",
                         f"{row['hit10']}/{n}",f"{row['covered5']}/{m}",f"{row['covered10']}/{m}",
                         f"{row['mrr10'] or 0:.3f}",row["samples"],f"{row['p50_ms']:.1f}",f"{row['p95_ms']:.1f}",row["fallbacks"]))
    chart = []
    for row in rows:
        if row["mode"] != "hybrid" or row["group"] in ("all","public","synthetic"):
            continue
        percent = 100 * row["hit5"] / max(1, row["answerable"])
        chart.append(f'<div class="metric"><span>{esc(row["group"])}</span><meter min="0" max="100" value="{percent:.2f}"></meter>'
                     f'<strong>{row["hit5"]}/{row["answerable"]}</strong></div>')
    return ("<h3>Hybrid evidence Hit@5 by language</h3>" + "".join(chart) +
            table(("Mode","Slice","Hit@1","Hit@5","Hit@10","Recall@5","Recall@10","MRR@10","Samples","p50 ms","p95 ms","Fallbacks"),compiled))


def acceptance(path):
    if not path.is_file():
        return "<p>See the accompanying Windows acceptance report for release status.</p>"
    return table(("Check","Status"),[(row["test"],row["status"]) for row in read(path)])


def reference_profile():
    source = ROOT / "experiments" / "results" / "fusion-held-out.json"
    if not source.is_file():
        return ""
    data = read(source)
    selected, equal = data["selected"]["groups"], data["equal_weight_baseline"]["groups"]
    rows = [(group, f"{selected[group]['hit5']}/{selected[group]['n']}",
             f"{equal[group]['hit5']}/{equal[group]['n']}") for group in
            ("en_en", "fr_fr", "fr_en", "en_fr", "mixed", "public", "synthetic", "all") if group in selected and group in equal]
    return ("<h3>Python ONNX reference holdout</h3><p>Retrieval on the separately extracted corpus. "
            "The production adapter uses different anchors and is scored above.</p>" +
            table(("Slice","Tuned profile Hit@5","Equal-weight RRF Hit@5"),rows))


def answers(path):
    if not path or not path.is_file():
        return ""
    rows = [row for row in read(path) if row["group"] == "all"]
    return ("<h3>Deterministic answer audit</h3>"
            "<p>Automated checks count explicit assertion strings or numeric values with units, and compare cited anchors to the labels. "
            "Coverage and evidence checks do not establish broader claim support.</p>" +
            table(("Mode","Answered","False answers","False abstentions","All checks passed among answered"),
                  [(row["mode"],f"{row['answered']}/{row['questions']}",row["false_answers"],row["false_abstentions"],
                    f"{row['fully_checked_answers']}/{row['answered']}") for row in rows]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product", type=Path, required=True)
    parser.add_argument("--acceptance", type=Path, required=True)
    parser.add_argument("--answers", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "report.html")
    args = parser.parse_args()
    intro = """<h1>Technical Knowledge Base</h1>
<p>Native Windows CPU comparison · Intel Core i5-9500T · 6 cores · 16 GB RAM · Windows 11 Pro · SSD</p>
<nav><a href="#product">Packaged search</a> · <a href="#models">Model comparisons</a> · <a href="#windows">Acceptance</a></nav>
<section id="product"><h2>Packaged retrieval</h2>
<p>Frozen held-out labels. Answerable cases form the denominators; recall counts distinct labelled evidence obligations. Times include local HTTP, repeated queries with answer caching absent. Shared desktop load can affect the measured percentiles.</p>"""
    model = """<section id="models"><h2>Model and backend comparisons</h2>
<p>Granite 107M multilingual FP32 used the development-selected fusion configuration. BM25 remains available as a model-free mode. The candidate report records embedding, reranking, QA, generation, parity and restriction outcomes.</p>
<p><a href="model-comparison.html">Open the candidate model comparison</a></p>
<h3>Fixed-evidence GGUF checks</h3>
<p>Six common fixture questions, two warm observations each. Regex checks cover assertions and output format; verify source support independently.</p>"""
    gen = table(("GGUF (Q4_K_M)","Passing observations","Median first token s","Median total s"),[
        ("Qwen3-0.6B","10/12","1.002","2.384"),("Qwen3-1.7B","10/12","2.775","5.441"),
        ("Qwen2.5-1.5B Instruct","0/12","2.620","4.266"),("SmolLM2-360M Instruct","4/12","1.565","2.309")])
    vector = """<h3>Vector engine scale</h3>
<p>100,000 synthetic 384-dimensional vectors, unfiltered, 60 repeat observations per engine. These scores measure exact-neighbor recall rather than evidence relevance. See <a href="docs/storage-vector.md">the vector engine inventory</a> for filters, updates and recovery.</p>"""
    vec = table(("Engine","p50 ms","p95 ms","Neighbor recall"),[
        ("FP32 NumPy exact","48.62","88.53","600/600"),("sqlite-vec exact FP32","650.27","1056.59","600/600"),
        ("sqlite-vec INT8","274.16","374.14","564/600"),("SQLite-Vector FP32","817.80","1100.66","600/600"),
        ("SQLite-Vector INT8","176.17","312.00","578/600"),
    ])
    styles = """html{font:16px/1.55 'Segoe UI',sans-serif;background:#f2f5f7;color:#203746}body{margin:35px auto;max-width:1100px;padding:0 16px}
h1,h2,h3{line-height:1.2}a{color:#00665f}section{padding:16px 20px 24px;background:white;border:1px solid #d4dfe5;border-radius:8px;margin:18px 0;overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.9rem}th,td{padding:7px 9px;border-bottom:1px solid #d4dfe5;text-align:start}
th{background:#e4edf0}tbody tr:nth-child(even){background:#f6f9fa}.metric{display:grid;grid-template-columns:90px minmax(100px,1fr) 55px;gap:15px;max-width:500px}
meter{width:100%;accent-color:#007a70}nav{margin-bottom:18px}"""
    page = (f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>Technical Knowledge Base · Windows CPU evaluation</title><style>{styles}</style><main>{intro}"
            + holdout(args.product) + answers(args.answers) + "</section>" + model + reference_profile() + gen + vector + vec
            + '</section><section id="windows"><h2>Windows acceptance</h2>'
            + acceptance(args.acceptance) + '<p><a href="docs/acceptance.md">Acceptance scope and reproduction</a></p></section></main></html>')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
