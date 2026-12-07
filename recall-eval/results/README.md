# Reproducing the paired recall comparison

The JSON files contain paired counts, timings, wins and losses, stratified by query/evidence language and source origin. `dev` is the tuning set. `historical` is the previously viewed test split. `fresh` refers to the newly authored families. The two comparisons use the same final hybrid results and compare them with the previous desktop default (BM25) and the previous hybrid ranker.

Hit@k counts answerable questions with at least one qualifying anchor among the first k returned sources. Covered@k counts the individual evidence requirements fulfilled. The complete multi-evidence count requires every labelled source for a question that has more than one requirement. Each strict match checks source hash and revision, applicable PDF page or sheet/cell range, and supporting excerpt. For chart-page retrieval the required page is the target. Timing includes the authenticated local HTTP search and excludes the separate evidence-scoring requests. Each comparative interval uses 10,000 paired resamples of whole source families with seed 61. A question appears once in quality denominators irrespective of timing repetitions. Interval estimates are omitted for a single family.

The compressed JSONL files in `ranks` retain per-question source ranks, retrieval metrics and timing samples. Their manifest records the row count and SHA-256 of each original uncompressed run. To recompute the two fresh comparisons from a clean checkout, start in the repository root. Each command writes paired JSON, CSV and individual gain/loss IDs.

```powershell
$ranks = 'recall-eval/results/ranks'
foreach ($prior in 'bm25', 'hybrid') {
  py -3 scripts/recall_compare.py paired --before "$ranks/fresh-old.jsonl.gz" --before-mode $prior --after "$ranks/fresh-frozen.jsonl.gz" --after-mode hybrid --labels recall-eval/fresh/labels.jsonl --out "artifacts/replay-fresh/vs-$prior"
}
```

The fresh source identity audit covers document ID, file SHA-256, revision, collection, language and supersession for every indexed revision. The eligibility rules were unchanged. The candidate index includes text recovered from four existing blank scans. The development availability summaries enumerate strict matches across the complete eligible index. They measure the indexing ceiling separately from ranking.

Full source and experiment setup are described in [the protocol](../../docs/recall-protocol.md) and [the fresh fixture](../fresh/README.md). The [profile](../profile.json) pins the server, storage assembly and labels.

## Release replay

The shipped build includes a Windows Unicode-path fix for Tesseract and equipment filtering in the extractive answer path. We replayed the frozen hybrid profile on the existing development, historical and fresh indexes from the installed application folder. The [final release certificate](release-replay.json) records the server and storage hashes, the exact number of ranked anchors and the SHA-256 of each canonical query stream. The verifier compares its UTF-8 bytes, including ordered anchors, warnings, effective mode and every evidence metric. It excludes the two timing fields. The original fresh comparison supplies the controlled latency results. The [intermediate OCR-build receipt](shipped-ocr-replay.json) preserves the separate check before the answer change.

```powershell
py -3 scripts/recall_compare.py verify-replay --frozen-root artifacts/recall-comparisons --replay-root artifacts/recall-installed-replay --out artifacts/replayed-certificate.json
```
