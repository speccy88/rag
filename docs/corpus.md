# Corpus, labels and extraction trials

The corpus contains 76 synthetic sources in English, French and bilingual formats and 12 manufacturer PDFs. Synthetic source types include Markdown, TXT, HTML, DOCX, XLSX, CSV, native PDF, noisy image-only PDF and noisy PNG. Records cover equipment identification, successive revisions, troubleshooting, pressure limits, temperatures, tank capacities and measurements. XLSX fixtures have merged headers and a cached result for a formula. Twelve synthetic flow-versus-vibration charts have fixed calibration scales, legends and separately recorded data.

The eight demo files include the bilingual M-4501 workshop example, a superseded revision, the distinct M-450I identifier, a native PDF, a chart PDF, a degraded scan and a French XLSX workbook. `corpus/demo-manifest.json` lists the sources and starter questions. Manufacturer originals are fetched from ABB, Schneider Electric and Texas Instruments. `corpus/public-manifest.json` records publisher, retrieval date, reference, revision, URL and SHA-256. It also records redistribution status. A changed manufacturer PDF must be reviewed and repinned before using it for evaluation.

## Reproduce

Run from the project root on Windows. The corpus and reference extraction trials used Python 3.12.10. Only the corpus authoring and benchmarking scripts require Python.

```powershell
py -3.12 -m venv corpus/.venv
corpus/.venv/Scripts/python.exe -m pip install -r corpus/requirements.lock
corpus/.venv/Scripts/python.exe corpus/download_public.py
corpus/.venv/Scripts/python.exe corpus/verify.py
corpus/.venv/Scripts/python.exe corpus/extract_passages.py
```

`corpus/.venv/Scripts/python.exe corpus/generate.py` regenerates the synthetic sources and label manifests. Use the committed fixtures for a frozen benchmark. `corpus/.venv/Scripts/python.exe corpus/make_reliability_fixtures.py` creates encrypted and malformed PDFs, an unreadable image, a Unicode test filename and a PDF with printed page labels and nested outline markers under `corpus/derived/reliability/` for application acceptance tests.

`corpus/synthetic/` and `corpus/public/` are the source folders. Each `.tkb.json` sidecar is metadata for its companion file. The exact labels, chart arrays and results stay outside those folders. `corpus/derived/passages.jsonl` includes extracted public-manufacturer text and is a local disposable benchmark artifact. Its sibling `passages.stats.jsonl` records timings and per-file status.

## Frozen labels

| Evaluation group | Development | Held-out |
| --- | ---: | ---: |
| English question and English evidence | 30 | 30 |
| French question and French evidence | 30 | 30 |
| French question and English evidence | 20 | 20 |
| English question and French evidence | 20 | 20 |
| Mixed wording or bilingual evidence | 20 | 20 |
| Total | 120 | 120 |

Each split has 20 unanswerable questions. The synthetic truth is declared before rendering. Families group companion translations, superseded editions, related questions and chart data. Each family belongs to one split. All sources can be searched during both evaluations. `corpus/splits.json` pins the family assignment and SHA-256 of `corpus/labels.jsonl`. Questions specify a response language, source scope, expected assertions and versioned evidence coordinates. A physical PDF page is one-based. Spreadsheet cells include a sheet name when applicable. The fixture audit checked 88 source hashes, 14 public page anchors and 4 workbooks with merged header and cache semantics. The audit checks publisher evidence locally against the downloaded page and saves shortened metadata in `corpus/evidence/corpus-audit.json`.

The synthetic groups include queries with exact equipment IDs and repeated templates. Inspect both synthetic and manufacturer rows when interpreting a retrieval score. Some cross-language questions explicitly request a source language. Benchmarks that apply that scope should report it as an evaluation condition.

## Extraction measurements on Windows 11 with Intel Core i5-9500T

| Trial | Result |
| --- | --- |
| Corpus passage export | 88/88 files returned text, with 2,552 indexed input passages before model windowing. The export uses pypdf 6.0.0, standard-library XML/CSV/HTML readers and Tesseract on raster fixtures. |
| Tesseract English | 15/16 exact critical fields across 2 noisy files. Median 684.6 ms over 6 calls. |
| Tesseract French | 12/16 exact critical fields across 2 noisy files. Median 646.8 ms over 6 calls. |
| Native synthetic chart extraction | The correctly supplied page yielded correct axis units on 12/12 charts and all 60 points within ±0.2 mm/s RMS. Median 9.7 ms for 12 pages. |
| Manufacturer chart attempts | Both selected TI PDF graph pages had unsupported layouts for this bounded method. No values were reported. |
| PdfPig PDF subset | All 19 markers survived on 4/4 physical pages. Warm median 49.1 ms across 8 in-process repetitions. Text extraction did not emit cell structure. |
| Docling accurate | The French synthetic page reached 4/5 strict markers in both trials. The missed phrase had a straight apostrophe in Docling's output and a curly apostrophe in the source. The initial dense ABB page exceeded the working allowance without a completed sample. An offline retry on the TI table reached the 120 s document timeout and returned empty text. |
| Docling fast tables | All 3 manufacturer pages reached the 60 s document timeout and returned empty partial results. End-to-end case durations were 82.5 s (ABB, including pipeline initialization), 61.4 s (TI) and 63.3 s (Schneider) on the shared experimental host. This run establishes a processing limit for the tested workload and does not establish table extraction quality. |

Tesseract 5.4.0.20240606 ran on the CPU with one OpenMP thread, page segmentation mode 6 and separate English and French language files. The results include raw synthetic transcripts, traineddata hashes and malformed-image rejection. OCR confused I/1 and O/0 in look-alike identifiers. The French raster thousands separators used a glyph that the OCR did not recover. Treat precise source numbers as requiring verification where OCR is uncertain.

The chart prototype extracts connected native PDF strokes with axes calibrated against recognized numeric tick labels. It supports this fixture’s single-series flow/vibration chart layout. Axis and point measurement starts from a supplied page. Findability is a separate retrieval measurement. A materially different chart or an ambiguous scale requires the source page and review. The ground-truth arrays are separate from the indexed source and sidecars.

The same French synthetic page took 2.63–2.66 s warm in the initial Docling trial and 21.0–27.7 s warm during the cached-weight retry with concurrent CPU benchmarks. The four-page PdfPig replay retained all 19 markers with a warm median of 186.6 ms under concurrent load. Use PdfPig for ordinary native-text indexing on this PC. Table reconstruction is a separate workload with a stricter need to verify the PDF cells and operating conditions.

```powershell
corpus/.venv/Scripts/python.exe corpus/measure_ocr.py
corpus/.venv/Scripts/python.exe corpus/measure_charts.py
dotnet build corpus/pdf-native/PdfNative.csproj -c Release --packages .nuget
corpus/.venv/Scripts/python.exe corpus/measure_pdf.py --backend pdfpig
```

The optional Docling comparison uses a separate Windows Python environment with two CPU threads and native-text input. OCR is disabled for that subset. The layout and table models initially download into `corpus/.docling-cache/`. For subsequent runs, use `--offline` with this cache. A timeout can leave Docling model threads alive after the result is returned. The benchmark command writes its results and then exits the isolated process with code 2 for any incomplete Docling case.

```powershell
py -3.12 -m venv corpus/.docling-venv
corpus/.docling-venv/Scripts/python.exe -m pip install --no-compile --extra-index-url https://download.pytorch.org/whl/cpu -r corpus/docling-requirements.lock
corpus/.docling-venv/Scripts/python.exe corpus/measure_pdf.py --backend docling
corpus/.docling-venv/Scripts/python.exe corpus/measure_pdf.py --backend docling --offline --table-mode fast --case-timeout 60 --repetitions 1 --cases 2 3 4 --results corpus/evidence/pdf-docling-fast.json
```

The layout checkpoint came from the Apache-2.0 [Docling Layout Heron model card](https://huggingface.co/docling-project/docling-layout-heron/tree/8f39ad3c0b4c58e9c2d2c84a38465abf757272d8). The TableFormer repository lists CDLA-Permissive-2.0 and Apache-2.0. The runtime artifacts stay in the local experiment cache. [Docling TableFormer model files](https://huggingface.co/docling-project/docling-models/tree/fc0f2d45e2218ea24bce5045f58a389aed16dc23/model_artifacts/tableformer).

Raw trial results are under `corpus/evidence/`. Authoring uses ReportLab 4.4.3 under its BSD license, Pillow 11.3.0 under MIT-CMU, charset-normalizer 3.4.3 under MIT and pypdf 6.0.0 under BSD-3-Clause. PdfPig and upstream Tesseract use Apache-2.0. Docling 2.156.0 uses MIT for the software. See [ReportLab](https://www.reportlab.com/dev/opensource/), [Pillow](https://github.com/python-pillow/Pillow/blob/11.3.0/LICENSE), [charset-normalizer](https://github.com/jawah/charset_normalizer/blob/3.4.3/LICENSE), [pypdf](https://github.com/py-pdf/pypdf/blob/6.0.0/LICENSE), [PdfPig](https://github.com/UglyToad/PdfPig/blob/v0.1.16/LICENSE), [Tesseract](https://github.com/tesseract-ocr/tesseract/blob/5.4.0/LICENSE) and [Docling](https://github.com/docling-project/docling/blob/v2.156.0/LICENSE).
