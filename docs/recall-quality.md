# Windows recall update

On 58 answerable questions from new source families, the updated desktop default found supporting evidence in its first five results for **57 questions**, up from **50** with the former BM25 default. All seven gains were new hits. The paired difference was **+12.1 percentage points** with a 95% source-family bootstrap interval of **+5.0 to +20.8**. The largest gain was for French questions using English sources. [Paired counts and timing](../recall-eval/results/fresh-vs-old-default.json)

## Fresh questions

The release uses hybrid search when the configured encoder is installed. The provisioned trial uses Granite 107M multilingual FP32 on the CPU. BM25 opens automatically with a model-free installation. Both releases searched the same 120 source revisions, comprising the original corpus and 32 new sources. The 70 new questions covered ten synthetic equipment families and two public technical publications. Twelve questions had no supporting evidence and are excluded from retrieval-hit counts. Eight answerable questions use public PDFs. These are author-designed cases, and the two public documents give limited manufacturer coverage. [Fixture, source manifests and split](../recall-eval/fresh/README.md)

| Query → evidence | Former BM25, top 5 | Previous hybrid, top 5 | Updated hybrid, top 5 |
| --- | ---: | ---: | ---: |
| English → English | 11/12 | 12/12 | 12/12 |
| French → French | 12/12 | 12/12 | 12/12 |
| French → English | 6/12 | 11/12 | 11/12 |
| English → French | 11/12 | 12/12 | 12/12 |
| Mixed | 10/10 | 10/10 | 10/10 |
| **Overall** | **50/58** | **57/58** | **57/58** |
| Public documents | 4/8 | 7/8 | 7/8 |
| Synthetic documents | 46/50 | 50/50 | 50/50 |

| Fresh metric | Former BM25 | Previous hybrid | Updated hybrid |
| --- | ---: | ---: | ---: |
| Answerable questions with evidence first | 30/58 | **49/58** | 36/58 |
| Answerable questions with evidence in first 10 | 52/58 | 58/58 | 58/58 |
| Required passages in first 5 | 60/68 | 67/68 | 67/68 |
| Two-source questions with both passages in first 5 | 10/10 | 10/10 | 10/10 |
| MRR@10 | 0.644 | **0.903** | 0.776 |
| Warm median / p95, milliseconds | **50 / 80** | 213 / 252 | 216 / 256 |

Switching the desktop default to hybrid accounts for the fresh top-five gain. Both hybrid versions found the same cases. The revised ordering lost first place on balance, most noticeably on cross-language synthetic questions. On the eight public cases it placed the evidence first three times, compared with twice for the previous hybrid. The one fresh top-five miss asked in French what state the TI TMP117 enters after completing a one-shot measurement. Both hybrid versions returned the supporting English passage on page 15 in the top ten. The updated version ranked it sixth. Neither the ranking nor the evaluation thresholds were adjusted after seeing these results. [Comparison with the previous hybrid](../recall-eval/results/fresh-vs-old-hybrid.json)

Timing used the Windows 11 i5-9500T, six cores, 16 GB RAM, a local SSD and two inference threads. The evaluator used one client, warmed the production HTTP paths and took three measurements for each of the 70 questions, or 210 per mode. All searches ran without neural fallback. Quality counts include each question once. [Replay the compressed raw query records](../recall-eval/results/README.md)

## What changed

**OCR recovered missing evidence.** Tesseract's named `tsv` configuration was absent from the portable language pack. Tesseract could return plain text successfully, which the former importer interpreted as zero TSV passages. The new importer requests the TSV renderer directly and indexes wrapped OCR paragraphs with bounding boxes. It sends the input bytes over stdin so Windows paths containing characters outside the active ANSI code page work. Four formerly empty scans yielded 28 citable regions. On a cloned index the same legacy hybrid ranker gained ten development Hit@5 successes after reimport. OCR still misreads some degraded numeric text, including a French thousands separator and a degree-Celsius unit. Use the page preview for those readings. [Tesseract 5.4 TSV configuration](https://github.com/tesseract-ocr/tesseract/blob/5.4.0/tessdata/configs/tsv)

**The revised ranker considers more lexical candidates.** The previous Granite hybrid gave BM25 a 0.05 weight against the vector branch's 1. The revision combines equal-weight reciprocal ranks, normally to depth 40 per branch, then gives a bounded preference to identifier matches, explicit source-language requests, literal headings, fault codes and matching English/French technical vocabulary. Collection and source filters still apply before ranking. A request such as “in the French manual” affects source preference. Changing the interface language does not. [Frozen profile](../recall-eval/profile.json) and [development ablations](../experiments/results/recall-ranking-dev.json)

| Original development set | Hit@1 | Hit@5 | Required passages in first 5 |
| --- | ---: | ---: | ---: |
| Former BM25 default, original index | 54/100 | 76/100 | 91/126 |
| Previous hybrid, original index | 43/100 | 84/100 | 93/126 |
| Previous hybrid, repaired OCR only | 49/100 | 94/100 | 103/126 |
| Updated hybrid, repaired OCR | 88/100 | 97/100 | 121/126 |

The repaired development index contained strictly matching evidence for 97/100 answerable questions. The updated hybrid found every matchable obligation in the first five. Several development queries concerned the same scanned equipment family, so the ten additional question hits from OCR are clustered. On the previously used test split, the former BM25 default reached 83/100, the previous hybrid 80/100, and the updated hybrid 99/100. That split serves as regression evidence. [Development comparison](../recall-eval/results/dev-vs-old-default.json) and [historical regression](../recall-eval/results/historical-vs-old-default.json)

## Release checks

The Windows desktop test imported an English spray-manifold scan from its pixels alone. For S-9401 and alarm E118 the extractive answer cited the nozzle-screen instruction on page 1. An earlier trial also included a maintenance instruction for V-4711 and E056. The release now checks the subject of a sentence against explicit IDs when assembling deterministic excerpts and short summaries. The nearby source stays available for inspection in the results list. A separate integration fixture verified that an explicit comparison still returns instructions for both named assets.

The Unicode-path check reimported the same four scans into a folder containing Chinese and accented characters. All 28 passages, page numbers and bounding boxes matched the frozen extraction. A replay through the final installed binaries reproduced all 310 recorded hybrid searches, including all 3,100 ordered source anchors and evidence metrics. The latency figures come from the serial timed runs on the frozen profile. [Exact-assembly release replay](../recall-eval/results/release-replay.json)

## Try it and reproduce the search

Launch `artifacts\Technical Knowledge Base\Launch.cmd`. To try a recovered scan, search the new packaged demo for **When V-4711 raises E056, which component should be inspected first?** The English scanned PDF identifies the check valve seat. Select its source and choose **Preview page** to see the region. An existing local library needs the affected original reimported with the original metadata. If your local demo came from the previous release, copy the release's `demo` folder to a new local folder and open the copy through **Knowledge base**. A published library needs the repaired snapshot from its owner.

From the repository root the following runs the native adapter against the saved fresh comparison index. The benchmark uses the source hash, revision, page or spreadsheet coordinate and supporting text to check each hit. Retrieval scores do not measure answer correctness.

```powershell
py -3.12 scripts/benchmark.py --release "artifacts/Technical Knowledge Base" --kb artifacts/recall-candidate/fresh/kb --labels recall-eval/fresh/labels.jsonl --split fresh --modes hybrid --repeats 3 --output artifacts/recall-recheck
```

The [source setup](../recall-eval/fresh/README.md), [evaluation protocol](recall-protocol.md) and [raw results and replay commands](../recall-eval/results/README.md) also support reproduction without the saved index.
