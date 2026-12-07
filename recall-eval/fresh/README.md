# Blinded retrieval follow-up

The 70 questions cover ten new synthetic station families and two new public technical publications. The real sources are the Texas Instruments TMP117 datasheet (SNOSD82D) and INRS technical note NT 96 from *Hygiène & sécurité du travail*, issue 266. The source URLs, download date and file digests are in [the source manifest](sources.json). The manufacturer and INRS editions identify a month, so the metadata import date field uses the first day of that month.

There are 58 answerable questions, including ten which require two separate documents in different languages. Twelve request information absent from the index. Of the positive questions, 12 are English/English, 12 French/French, 12 French/English, 12 English/French and 10 mixed. Ten adjacent-station documents act as live distractors with similar identifiers and conflicting details. The English and French synthetic records for each target describe different observations. No family appears in the previous development or test split.

The evaluation author wrote these examples without viewing development results or candidate rankings. The tuning agent receives no test questions, labels or scores until the selected build is frozen. The authoring data and labels stay separate from indexed sources. The questions are author-designed examples and do not estimate frequencies in field use.

## Reproduce

Run in the repository root on Windows. The public PDFs are downloaded to the test fixture and excluded from Git and release distribution.

```powershell
py -3 recall-eval/fresh/build.py --download --verify
& '.\corpus\.venv\Scripts\python.exe' recall-eval/fresh/build.py --verify --public-proof
```

The second command also checks the proof phrases against the actual physical PDF pages with the existing corpus environment. The regular verifier works with the standard library. The one-time authoring script produced `freeze.json` before candidate scoring. That file covers both labels and the exact source bytes. Source sidecars are included in the digest check.

With the original public corpus provisioned, the following builds a fresh combined index through the local Windows application and then scores it. Set `--release` to the exact build under evaluation when reproducing a comparison. This example uses the installed build. The longer index build runs once.

```powershell
py -3 scripts/benchmark.py --index-only --source-manifest recall-eval/fresh/sources.json --output artifacts/replay-fresh
py -3 scripts/benchmark.py --kb artifacts/replay-fresh/kb --output artifacts/replay-fresh/scores --labels recall-eval/fresh/labels.jsonl --split fresh --modes bm25 hybrid --repeats 3
py -3 scripts/recall_compare.py availability --db artifacts/replay-fresh/kb/knowledge.sqlite --split fresh --labels recall-eval/fresh/labels.jsonl --out artifacts/replay-fresh/proof
```

## Scoring plan

1. Make a consistent copy of the full previous 88-document index. Add exactly the 32 files in `sources.json`, preserving their adjacent metadata sidecars. Wait until all vectors are built. Both builds must use this same search corpus. Avoid pooling the fresh set with earlier results.
2. Freeze the candidate configuration using previous development data. Run the old and new configurations using the same queries, authorizations, language settings and top ten. Do not filter candidates by expected answer language, document or family. Record and identify any lexical fallback.
3. Report source-evidence Hit@1/5/10, MRR@10 and required evidence covered at ranks 5 and 10. A hit requires the correct source hash, revision, PDF page where applicable and the proof in the returned anchor. Report strictly complete top-five coverage on the ten dual-source questions as well. Page-only matches are diagnostic.
4. Break out same-language use, both translation directions, mixed evidence and public versus synthetic results. Report wins and losses against the old default on the same answerable questions. Resample whole families for any paired confidence interval. Exclude the 12 unanswerable cases from retrieval-recall denominators. An ordinary search returning sources for them is not itself a false factual answer.

Public label locations were verified against the pinned original documents. This is a programmatic reference check. Source titles and proof fragments remain in their original language.
