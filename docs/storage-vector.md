# Windows CPU vector storage evaluation

The vector suite is separate from model weights and retrieves seeded synthetic FP32 vectors with 384 dimensions. It uses the same 30 query vectors per engine, cosine similarity, `k=10`, and two warm measurements per request per filter. The filtered slice admits exactly rows whose ID modulo 5 is 2. A NumPy FP32 one-thread exact baseline produces reference neighbors. The controlled vector comparison does not measure evidence-label relevance. Use the embedding and retrieval report for that.

The six modes are NumPy exact, sqlite-vec exact and int8, SQLite-Vector exact and int8, and vectorlite HNSW cosine. The planned vector counts are 10,000, 50,000 and 100,000. Build, load, query, reopen, concurrent reads, persisted size, process memory, update, delete and reference overlap are recorded. The sqlite-vec comparison pushes down a partition key. Vectorlite uses the release's metadata-rowid pushdown and `ef=100`. SQLite-Vector 1.2.0 takes a table of authorized rows as input, so it searches a materialized table holding that subset and includes its storage in disk size. No post-filter truncation is used.

| Candidate | Native artifact and decision |
| --- | --- |
| SQLite FTS5 | Production keyword engine. The application provider supports `ENABLE_FTS5`. FTS search and escaped highlight extraction are in `artifacts/storage/acceptance.jsonl`. [SQLite FTS5](https://www.sqlite.org/fts5.html) |
| sqlite-vec v0.1.9 | MIT or Apache-2.0. Pinned upstream x64 `vec0.dll`. The vector type is explicit. The ordinary INT8 `UPDATE` rejected `vec_int8` as float32 on this release. The scale harness used an atomic delete-and-reinsert fallback after recording the error. [Release](https://github.com/asg017/sqlite-vec/releases/tag/v0.1.9), [tagged metadata API](https://github.com/asg017/sqlite-vec/blob/v0.1.9/site/features/vec0.md) |
| SQLite-Vector 1.2.0 | Apache-2.0. Pinned upstream x64 `vector.dll` reported AVX2 for cosine. The FP32 exact scan read base-table updates. The INT8 scan did not show an updated matching row after changing the base row without rebuilding its quantized state. [Release](https://github.com/sqliteai/sqlite-vector/releases/tag/1.2.0), [tagged API](https://github.com/sqliteai/sqlite-vector/blob/1.2.0/API.md) |
| vectorlite v0.2.0 | Apache-2.0. Extracted the DLL from the pinned official GitHub Windows x64 wheel. It reported an SSE build. The GitHub wheel hash differs from the PyPI wheel, so the manifest pins the GitHub URL, its measured archive SHA-256 and the extracted DLL SHA-256. `ROLLBACK` did not restore a deleted vector. After a committed SQLite metadata row and sudden process termination, a new connection saw the row without its vector. Removing the HNSW sidecar opened an empty index. Malformed sidecar bytes yielded a loader error. [Release](https://github.com/1yefuwang1/vectorlite/releases/tag/v0.2.0), [tagged SQL API](https://github.com/1yefuwang1/vectorlite/blob/v0.2.0/README.md) |
| sqlite-vss v0.1.2 | Unsupported in this evaluation. The pinned GitHub release and PyPI file lists provide Linux/macOS assets and no native Windows x64 asset. The tagged project requires Faiss and documents Linux-specific binary dependencies for its closest prebuilt route. A Windows port or an unversioned third-party DLL was outside the bounded compatibility check. [Release](https://github.com/asg017/sqlite-vss/releases/tag/v0.1.2), [published wheels](https://pypi.org/project/sqlite-vss/0.1.2/#files) |

The production engine keeps original FP32 vectors in SQLite and scores filtered candidates in managed code. Using an external native extension would add a derived index maintenance and distribution path. The native scale tests help size future changes. The development test provider for the timing suite is Python 3.12's native SQLite 3.49.1. The same three pinned DLLs are separately load-tested under the application's SQLite 3.53.3 provider. No model timestamps, answer caches or Python development tools are needed to use the production engine.

## Commands and evidence

```powershell
py -3.12 -m venv .work/vector-venv
.work/vector-venv/Scripts/python.exe -m pip install -r experiments/vector/requirements.lock
.work/vector-venv/Scripts/python.exe experiments/vector/measure.py --out artifacts/vector/quick --sizes 10000 --queries 8
.work/vector-venv/Scripts/python.exe experiments/vector/measure.py --out artifacts/vector/full --sizes 10000 50000 100000 --queries 30
.work/vector-venv/Scripts/python.exe experiments/vector/probe.py --out artifacts/vector/recovery
.work/vector-venv/Scripts/python.exe experiments/vector/report.py artifacts/vector/full/summary.jsonl artifacts/vector/full/report.html
```

Use fresh output directories for each benchmark/recovery run. `experiments/vector/artifacts.json` pins archive URLs, licenses and archive and extracted DLL SHA-256. `summary.jsonl` includes exact commands and case outcomes. The case directories contain timed per-query results, selected row IDs, SQLite databases, and loader/measurement failure logs. The initial quick-run sqlite-vec INT8 update error remains in `artifacts/vector/quick/sqlite-vec-int8-10000/native.log`. Recovery/rollback outcomes appear in `artifacts/vector/recovery/recovery.json`.

The profiling process shares the i5 host with development and other experiment processes. The recorded timings include that background variation, use warm engine queries and do not make OS-cache-cold or production throughput claims. Memory includes CPython, NumPy and the reference vectors still resident in each child process. Installed bytes include all SQLite materialization and HNSW sidecars, as applicable.
