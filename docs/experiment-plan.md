# Windows CPU experiment plan

Protocol established before long sweeps. Run on the Windows host in Balanced mode as a normal user. Log wall time, command, candidate revisions, Windows identity level, CPU provider, threads, stage, result and output files. Keep experimental environments outside startup. Use the grouped development split for tuning and the frozen held-out split for acceptance.

| Stage | Finite work | Advancement |
| --- | --- | --- |
| 1. Extraction | Synthetic format smoke, one native and one scan with English and French, one workbook, one diagram, and a public subset where downloads verify. Compare lightweight and Docling on the same pages. | Require correct provenance before including a source in quality counts. |
| 2. Compatibility | One fixed bilingual fixture for all named models, runtimes and vector extensions. Record API, artifact hash, license, failure or timeout. Bound setup attempts per dependency and log failures. | Expand measured compatible candidates. |
| 3. Embedding | All six candidates, common development labels and exact cosine. Run FP32 PyTorch/ORT and INT8 for compatible transformers. Include model-specific window counts. | Select two due to quality and CPU cost. Tune three chunk budgets on those two. |
| 4. Retrieval | BM25, vector and RRF using the two finalists. Keep document anchor evaluation identical, using 5/10/20 candidate depths and a small fusion-constant sweep. | Freeze common candidates. |
| 5. Ranking | Disabled and all three names on frozen candidates. Compare depths 5, 10 and 20 only on finalists. Include OpenVINO CPU compatibility runs. | Use paired change against disabled. |
| 6. Answering | Fixed correct evidence and production retrieved evidence. Deterministic modes, three QA names, four generators with Q4_K_M, both Qwen3 Q8_0; one compatibility attempt for ONNX GenAI. Use common language cases, 128-token short output first, with abstention and numeric checks. | Promote only verified artifacts and licenses. |
| 7. Vector scale | Shared seeded 384-D fixture at 10k, 50k, 100k. Compare float before quantized/ANN. Same query inputs and filters, one build per engine/mode/size, warm repetitions; check reopen, update, delete, recovery and exact-neighbor recall. | Promote a native extension only if it improves the shipped exact reference under filters and lifecycle tests. |
| 8. Product | Release archive extracted under a fresh path, native Windows UI and API, separate split/language reports. Practical finalist thread sweep 1/2/4/6, concurrency 1/2/4, generation cancellation and offline operation. | Publish locally after recording actual pass/fail/not-run states. |

Different candidate families use separate vector spaces. Report warm and process-cold observations separately. Run throughput and latency stages separately when possible and disclose shared host contention. Treat all experiments as CPU-only unless explicitly named otherwise. A smoke run is distinct from a development comparison or held-out result.
