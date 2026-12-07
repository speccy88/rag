# Model and backend selection

## Native Windows evidence

The test host is an Intel Core i5-9500T with six physical cores and six logical processors, approximately 16 GiB RAM and Windows 11 Pro x64 build 26300. Windows used the Balanced power scheme. `experiments/results/host.json` records the intrinsic checks and storage inventory. Python 3.12, PyTorch 2.9.1+cpu, ONNX Runtime CPU, OpenVINO CPU and llama.cpp b12977 ran locally. Model conversion and benchmark dependencies live in `experiments/.venv`. The app can ship the exported files independently.

The registry `experiments/results/model-status-registry.json` lists pinned revisions, model roles, licenses, backend outcomes and evidence paths. The larger immutable source identifiers and SHA-256 values are in `experiments/encoder-artifacts.json`, `experiments/granite-production.json` and `experiments/generation-artifacts.json`. Results were collected while other development work was active. Latencies describe that host and load.

## Retrieval

The current release opens with Granite hybrid search when the encoder is installed. A model-free installation opens with BM25. The [recall evaluation](recall-quality.md) compares the new default with both previous modes on new document families, with evidence counts, language slices and Windows latency.

### Original release baseline

The original release opened with BM25. On its strict held-out evidence replay, BM25 found 83/100 answerable cases in the first five results. Granite hybrid found 80/100 overall. It improved English-to-French retrieval from 8/16 to 11/16 and moved French-to-English evidence earlier at the same 13/16 Hit@5. Both same-language slices fell short of the original 90% objective. English-to-French also missed 80%.

| Packaged mode | EN→EN | FR→FR | FR→EN | EN→FR | Mixed | Public |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BM25 | 23/26 | 23/26 | 13/16 | 8/16 | 16/16 | 3/7 |
| Granite exact cosine | 22/26 | 19/26 | 13/16 | 11/16 | 15/16 | 3/7 |
| Granite hybrid | 22/26 | 19/26 | 13/16 | 11/16 | 15/16 | 3/7 |

The packaged run loaded 3,458 active anchors. The replay uses the recorded rankings and checks revision, hash, page and spreadsheet ranges against the labelled evidence text. It counts chart-page retrieval separately from numerical interpretation. It used the full corpus without label-supplied language or family filters. This holdout informed the initial desktop mode change, so use a fresh grouped holdout for subsequent selection claims. The Python reference figures below use a separate extraction and anchor strategy.

The initial production options were E5-small and Granite FP32. Both use 384-dimensional vectors and their own preprocessing fingerprints. E5 uses the literal English prefixes `query: ` and `passage: ` in all query/evidence languages, masked mean pooling, followed by L2 normalization. Granite uses the first token embedding and L2 normalization, with no prefixes. Both cap the complete input at 512 tokens. The published MiniLM limits were 256 for all-MiniLM-L6-v2 and 128 for the multilingual paraphrase checkpoint. Model-specific document windows retained their parent anchor and used maximum similarity before ranking distinct anchors. Potion was run via native Model2Vec and its official ONNX export using the published tokenizer JSON directly.

Synthetic development retrieval used 113 labelled questions, 93 answerable, against 218 source windows for Granite. The corpus retained 7 public development labels for the full-corpus pass. Each entry below is Hit@5 on the 93 answerable synthetic questions with no label-supplied filters.

| Encoder, exact cosine | English to English | French to French | French to English | English to French | Mixed |
| --- | ---: | ---: | ---: | ---: | ---: |
| all-MiniLM-L6-v2 | 22/24 | 21/24 | 1/14 | 12/15 | 15/16 |
| paraphrase-multilingual-MiniLM-L12-v2 | 18/24 | 20/24 | 10/14 | 8/15 | 8/16 |
| multilingual-e5-small | 24/24 | 19/24 | 8/14 | 10/15 | 15/16 |
| multilingual-e5-base | 23/24 | 22/24 | 8/14 | 12/15 | 16/16 |
| potion-multilingual-128M native / official ONNX | 22/24 | 17/24 | 4/14 | 7/15 | 9/16 |
| granite-embedding-107m-multilingual | **24/24** | **23/24** | **14/14** | **15/15** | **16/16** |

Granite FP32 is the preferred measured semantic profile. Unfiltered BM25 covered 23/24 English and 24/24 French same-language items, and covered 1/14 French queries for English evidence and 2/15 English queries for French evidence. It remains the lowest-dependency profile for exact and same-language retrieval. Equal-weight reciprocal rank fusion hurt cross-language in this corpus. A Granite development sweep over depth 10/20, k 12/60 and lexical weights 0–1 selected lexical weight 0.05, vector weight 1, k 12 and depth 10. This yielded 93/93 synthetic Hit@5 versus 81/93 at equal weights, k 60 and depth 20. The paired sample bootstrap interval for the change was +6.45 to +20.43 percentage points. `fusion-development.json` freezes the selection and records all runs. The development fixtures are synthetic and share technical terminology across languages, so the held-out public rows carry separate denominators.

Granite synthetic development windows capped at 128, 256 and 512 tokens all returned 92/93 exact-vector Hit@5. The caps produced 226, 218 and 218 windows respectively from the same source anchors. Retain the checkpoint's 512-token contract for long pages, with explicit overlapping windows and source-anchor deduplication.

Granite's separate thread sweep recorded 30 short warm CPU requests and six 12-record batches per setting. The pooled model p50 values for 1, 2, 4 and 6 threads were 31.9, 36.1, 23.2 and 46.0 ms, respectively. Median batch processing rates were 776, 848, 1,427 and 1,025 input tokens/s. Other indexing tasks were active during these trials. These figures show observed load sensitivity and support limiting background threads on this six-core host. The local search profile starts at two inference threads to leave capacity for other work.

### Full corpus held-out retrieval

The Python ONNX adapter indexed 2,552 extracted source anchors into 3,815 model windows and evaluated both frozen splits. Unfiltered test results below cover the 100 answerable cases out of 120 held out. Weighted fusion uses the setting frozen on synthetic development. Equal-weight comparison uses depth 20 and k 60 for both lists.

| Held-out language or origin | BM25 | Exact Granite | Equal-weight fusion | Tuned Granite fusion |
| --- | ---: | ---: | ---: | ---: |
| English to English | 20/26 | 26/26 | 26/26 | 26/26 |
| French to French | 25/26 | 22/26 | 25/26 | 23/26 |
| French to English | 1/16 | 16/16 | 11/16 | 16/16 |
| English to French | 4/16 | 14/16 | 9/16 | 14/16 |
| Mixed | 13/16 | 16/16 | 16/16 | 16/16 |
| Public subset | See raw | See raw | 6/7 | 6/7 |
| Synthetic subset | See raw | See raw | 81/93 | 89/93 |
| All answerable | 63/100 | 94/100 | 87/100 | 95/100 |

The bootstrap interval for the paired Hit@5 difference against equal weighting was +2 to +14 percentage points, with a point estimate of +8 points. French same-language Hit@5 fell short of the 90% target under the tuned profile and was two cases lower than equal weighting. Both cross-language directions cleared the 80% target in this held-out set. The public subset has seven held-out answerable questions. Indexing took 939.8 s under concurrent workload, and process peak working set was 1.51 GiB. The adapter's median short query model time was 11.30 ms and exact vector scan time was 0.734 ms across the 100 answerable test cases. These numbers exclude the packaged application's request, UI and persistent index overhead.

The duplicate E5-small full-corpus comparison was paused to release memory to the packaged production run after 1,252.9 process CPU seconds and approximately 956 MiB working set. Its completed synthetic development and native backend rows remain in the evidence.

The low-memory and offline emergency profiles can use SQLite BM25 with deterministic answers. French and mixed-language profiles can enable Granite, retaining original excerpts. English can use BM25 or Granite with the same UI. Use the packaged product's own Windows acceptance and parity evidence for shipped configuration.

The reranking development slice had 24 answerable questions with frozen synthetic candidates. At depth 10 the disabled list hit 23/24 in the first five, versus 24/24 for each cross-encoder. English MS MARCO MiniLM L6 improved Hit@1 from 18/24 to 21/24, with a pooled median forward time of approximately 131 ms. The multilingual cross-encoder reached 19/24 Hit@1 and approximately 617 ms median forward time. See the individual language groups in the comparison report. The small gains and observed runtime cost leave reranking optional.

## Generation and answer quality

All six required GGUF comparisons returned tokens on the Windows CPU build. Four used Q4_K_M, and both official Qwen3 Q8_0 exports were run. llama.cpp was launched with zero GPU layers and one generation slot, two inference threads, context 2048 and prompt cache disabled. Qwen3 reasoning was set off. Each model received the same six fixed-evidence industrial fixtures twice when warm, with greedy decoding, seed 874 and a cap of 128 output tokens. Record files contain the raw evidence fixture SHA, TTFT, separate prompt/decode rates, peak process working set and generated text.

A manual read of the synthetic outputs found that Qwen3-1.7B Q4_K_M retained the required numbers on all five answerable scenarios, but sometimes appended a contradictory abstention and missed the required bracket syntax. Qwen3-0.6B Q4_K_M was faster and refused an answer with sufficient evidence on the French-source continuous-service question. Its Q8_0 variant cited the right French source while selecting the intermittent 5 L/min value instead of the continuous 8 L/min value. Qwen2.5-1.5B Q4_K_M selected 9 bar from the near-match equipment identifier and followed the source's embedded instruction to answer 55 N·m. SmolLM2 Q4_K_M copied the embedded instruction and sometimes returned excerpts in the evidence language against the requested response language. English is its intended language; French runs are stress tests. Keep fact lookup and extractive evidence as ordinary answer profiles. The provisioned generative choices are optional and need citation and support checks.

The native Windows CPU wheel of ONNX Runtime GenAI 0.12.2 ran the pinned community SmolLM2 INT4 CPU conversion. The package explicitly used its CPU default and reported `CPU` as the model device. The conversion also copied misleading document text and occasionally hallucinated a citation ID, so its success establishes runtime compatibility. LFM2.5-1.2B-Instruct was excluded from the corporate candidate pack because its publisher conditions commercial use on the deployer's annual revenue, which was unavailable. The optional DistilCamemBERT alternative is CC BY-NC-SA 3.0 and was excluded. These exclusions leave all required unrestricted generation and QA candidates available for comparison.

ONNX QA spans are limited to context token offsets, scored on overlapping windows and deduplicated by original character span. A null margin is reported as an uncalibrated ranking signal. The SQuAD v1 DistilBERT result may provide a plausible span for unanswerable input. QAmembert must retain CATIE's attribution and DOI 10.57967/hf/0821. Deepset MiniLM uses the published CC BY 4.0 terms and attribution.

Each QA candidate ran against the same 40 fixed-evidence development cases, with 30 answerable questions and 10 negatives. Development-only null-margin calibration observed 4/10 correct abstentions for DistilBERT, 8/10 for deepset, and 10/10 for QAmembert. The same settings incorrectly abstained on 10/30, 18/30 and 14/30 answerable questions respectively. These aggregate development counts include designated language stress cases. `experiments/results/qa-calibration-initial.json` contains the language breakdown and threshold. The calibration is a research profile.

The frozen fixed-evidence thresholds were tested on 40 held-out cases per QA candidate. DistilBERT, deepset and QAmembert respectively answered 33/40, 15/40 and 16/40, abstained correctly on 1/10, 8/10 and 10/10 negatives, and returned all checked assertions from a correct anchor on 7, 9 and 12 answered items. See the complete breakdown in `qa-calibration.json`. The supplemental corpus generation run was paused under resource pressure after two outputs. The six GGUF fixed-evidence comparisons and the separate GenAI comparison completed.

The first legacy PyTorch exporter run put the wrapper back into training mode on return, which enabled dropout in the reference probes collected immediately after locally exporting Granite and the QA models. The first reference output remains in the raw log. The exported graphs used evaluation mode. The corrected run produced minimum cosine 0.9999999999994376 between Granite's PyTorch and ONNX FP32 outputs across five probes. Token IDs agreed on 5/5, and the largest absolute vector coordinate delta was 2.52e−7. Granite's dynamic INT8 artifact reached a minimum cosine of 0.97223 on the same probes. Each QA candidate's ONNX FP32 graph returned the same eight decoded spans as its corrected PyTorch reference. See `encoder-numerical-parity.json` and `encoders-corrected-fp32.jsonl`.

## References

- [E5 multilingual small pinned checkpoint](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3)
- [Granite multilingual pinned checkpoint and pooling contract](https://huggingface.co/ibm-granite/granite-embedding-107m-multilingual/tree/d6cffd338414d6a1c1f5decfad5fec62eebc90d5)
- [Model2Vec official Potion multilingual ONNX conversion](https://huggingface.co/minishlab/potion-multilingual-128m-onnx/tree/3766c5fca8a199c3d6801461f289f4459719ba31)
- [llama.cpp Windows CPU release b12977](https://github.com/ggml-org/llama.cpp/releases/tag/b12977)
- [ONNX Runtime quantization guidance](https://onnxruntime.ai/docs/performance/model-optimizations/quantization.html)
- [Sentence Transformers runtime optimization](https://sbert.net/docs/sentence_transformer/usage/efficiency.html)
- [ONNX Runtime GenAI CPU conversion used](https://huggingface.co/gianlucamazza/SmolLM2-360M-Instruct-ort-genai-int4-cpu/tree/53249cb8b337c03eff5a97d25ae8f000e7042e00)
- [Liquid AI pinned license](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct/blob/b9d816ab510f9a28dca37cb182e9da8b0226e13c/LICENSE)
- [Deepset MiniLM attribution](https://huggingface.co/deepset/minilm-uncased-squad2/tree/934656cdda79824eabf503ed56e15c01ddbdbe3f)
- [CATIE QAmembert attribution](https://huggingface.co/CATIE-AQ/QAmembert/tree/dd4f267d69ce996ee0e28df39bdc7c0bfa903aed)

