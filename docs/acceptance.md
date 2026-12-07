# Windows acceptance

## Recall update

This update has its own [evaluation and scan recovery report](recall-quality.md). The final provisioned WPF trial imported a spray-manifold image, selected hybrid retrieval and displayed the S-9401/E118 procedure with a citation to the correct OCR region. The new scan check in `scripts/acceptance.py` exercises the packaged French image and English scanned PDF in a knowledge base whose path includes accented and Chinese characters. The Windows runs are recorded in `artifacts/recall-acceptance`, `artifacts/recall-wpf` and `artifacts/recall-archive-verification`. For a fresh model-free extraction, use `py -3.12 scripts/recall_desktop.py --release "path to extracted app" --expected-mode bm25 --output artifacts/new-desktop-check`. With the provisioned release use `--expected-mode hybrid`.

## Original release

This run used an Intel Core i5-9500T with six cores, 16 GB RAM and an SSD, on Windows 11 Pro x64 build 26300.9974 in Balanced mode. The account had medium integrity. The API harness starts the self-contained server with System32 as its executable search path, clears Python and .NET development variables and uses a temporary working directory. The subagent vector and model logs record shared Windows load.

| Test group | Result | Evidence |
| --- | --- | --- |
| WPF launch and bilingual demo | Pass | Windows UI Automation output and screenshots 01–02. Both examples cited the M-4501 revision R2 result with water at 20 °C. |
| Provisioned Windows release | 12/12 | `artifacts/windows-acceptance/acceptance.json` covers loopback authorization, port conflict, second owner rejection, multilingual demo, Unicode import, invalid PDF isolation, preview, notes, publication, backup and restore, tokenizer/runtime parity, concurrency and streaming. |
| Storage and publication | 17/17 | `artifacts/storage-verified/acceptance.jsonl`. Includes long-path relocation, mapped read-only source, migration, snapshots, concurrent readers, rollback, tampered/interrupted publication, invalid/encrypted documents, cell formulas and stale vectors. |
| HTTPS reader with scoped identities | 26/26 | `artifacts/lan-verified/results.json`. Two separate tokens tried concurrently and a third deny-all token. Validated TLS using a client-local fixture certificate. |
| Four supplied Q4 generators through the release | 4/4 streamed | Two answers passed the citation-ID and number-presence checks in the shared demo case. The other two were withheld after streaming, as recorded in `artifacts/windows-acceptance/acceptance.json`. |
| Worker cancellation, restart and shutdown | 4/4 | `artifacts/generation-lifecycle/results.json`. Four clients searched during generation, a second generation got 429, a client disconnect stopped the worker, a forcibly terminated worker restarted on the next request and graceful backend shutdown removed the replacement worker. |
| Corrupt model and resumed transfer integrity | 2/2 | `artifacts/model-failure-acceptance/results.json`. Correct-length corrupted model bytes caused BM25 fallback. A corrupt complete-size partial file failed SHA-256 before activation without an outside request. |
| Model-free ZIP extracted under a fresh Unicode path | 10/10 API checks | `artifacts/archive-verification/model-free-api/acceptance.json`. The ZIP inventory was hashed and the extracted release kept BM25 working without model files. |
| Fresh ZIP launched through Launch.cmd, WPF import to cited answer | Pass | With `-SmokeImport` the visible French WPF app imported an accented TXT path and displayed `42 kPa à 20 °C. [S1]`. The rendered control state and citation are in `artifacts/archive-verification/wpf-accessibility.txt` and `wpf-import-result.json`. |
| Offline model ZIP content verification | 23/23 files | `artifacts/archive-verification/models.json`. The provisioned release ran the same pinned weights in the independent release acceptance. |

The application leaves inbound access blocked unless the operator configures it. An explicit LAN test on all interfaces caused Windows to show its normal firewall permission prompt. TLS and collection isolation had already passed on the same host.

## Reproduce

```powershell
py -3.12 scripts/acceptance.py --release 'artifacts/Technical Knowledge Base' --output artifacts/acceptance-recheck
py -3.12 scripts/lan_acceptance.py --release 'artifacts/Technical Knowledge Base' --output artifacts/lan-recheck
py -3.12 scripts/generation_lifecycle.py --release 'artifacts/Technical Knowledge Base' --output artifacts/lifecycle-recheck
py -3.12 scripts/model_failure_acceptance.py --release 'artifacts/Technical Knowledge Base' --output artifacts/model-failure-recheck
py -3.12 scripts/benchmark.py --release 'artifacts/Technical Knowledge Base' --split test --repeats 3 --output artifacts/full-recheck
py -3.12 scripts/answer_benchmark.py --kb artifacts/full-recheck/kb --output artifacts/answer-recheck
```

## Boundaries of this release

- The desktop exposes source search, structured facts, cited extractive answers, short extractive summaries, cached section extracts and optional GGUF generation. Neural span QA and rerankers were evaluated through the experiments. They are not integrated as desktop modes. Full production answer calibration and a complete held-out answer-support audit remain open.
- PDF page previews and manual structured annotations are available. Arbitrary graph reconstruction and schematic interpretation remain experimental. Docling timed out in the bounded public-page trials. The native PDF parser can miss layout relationships. OCR made critical-field errors in the degraded fixtures.
- A second physical LAN workstation, domain/Kerberos, live SMB, a clean Windows VM with the OS network disconnected, full WPF DPI and drag-and-drop automation, and interrupted live model downloads were not run as end-to-end acceptance cases. The HTTPS run used localhost and scoped bearer credentials.
- For remote verification, issue separate credentials for two collections, install the organization's trusted CA through its normal deployment procedure, connect from the second workstation using the certificate's DNS name, and repeat the allowed and denied source/search/preview assertions in `scripts/lan_acceptance.py`. Leave firewall policy under the operator's control.
- Curated LAN sharing requires collection authorization at ingestion. The backend does not synchronize source ACLs. The local database must remain on its owning machine. Keep each snapshot's listed files together.
