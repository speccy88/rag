# Implementation status

The [recall follow-up](recall-quality.md) records the revised desktop default, scan repair, before/after comparisons and release validation. Earlier results below refer to the original build.

## Host inspection

- Microsoft Windows 11 Pro, 26H2, build 26300.9974, Windows x64.
- Intel Core i5-9500T, six physical cores and six logical processors. AVX2 and FMA available, AVX-VNNI unavailable.
- 16,546,088 KiB visible memory, 5,292,188 KiB free at initial inspection. CUSU CV3500Q 1 TB SSD with 238.8 GB free. Balanced power scheme.
- Medium integrity account. .NET SDK 10.0.401, runtime 10.0.12, Windows PowerShell 5.1.26100.9818 (STA confirmed), Python 3.12 and 3.14, Git 2.56.0.
- Workspace started empty. A local Git repository was initialized.

## Work order

1. Import, index, search and a cited answer in WPF.
2. Portable sources, notes and publication workflows.
3. Native neural adapters, candidate evaluation and comparison report.
4. Portable build and fresh-location Windows acceptance.

## Recorded progress

- The corpus directory contains 76 synthetic originals, a manifest for 12 verified manufacturer PDFs, 240 grouped and frozen questions, and the extraction and chart evidence. Manufacturer originals are kept in the ignored download directory.
- The WPF vertical slice has been observed through Windows UI Automation. The built-in question returned the English and French M-4501 sources, with 5.4 bar and 5,4 bar at 20 °C from revision R2. Desktop screenshots are in `artifacts/screenshots`.
- Storage has its own Windows acceptance harness and a separate synthetic vector-engine scale suite. The initial release API acceptance exercised the local demo, notes, imports, provenance, publication and Granite parity; early failures and rebuild logs are preserved.
- Model experiments include all required encoders and variants, controlled reranking and QA tests, four Q4_K_M and two Q8_0 generator comparisons, and a Windows native GenAI smoke. The selection report distinguishes held-out quality from the production adapter run and identifies restricted models.
- The model provisioner uses pinned and hashed artifacts. Generation remains optional because the fixed-evidence runs exposed incorrect numeric answers and justification failures.
- Final release paths are `artifacts/Technical Knowledge Base`, `artifacts/TechnicalKnowledgeBase-win-x64.zip` and `artifacts/TechnicalKnowledgeBase-models-win-x64.zip`. The application ZIP was extracted under a new Unicode path, passed model-free API acceptance, and displayed a cited answer from a file imported through its WPF startup smoke path.
- The full packaged benchmark completed 1,080 timing observations across 360 query/mode pairs from the frozen test split. Strict evidence scoring and raw results are in `artifacts/production-heldout-final`. Four deterministic answer modes were additionally measured on 480 question/mode observations.
