# Research and implementation choices

| Owner documentation | Application decision |
| --- | --- |
| [SQLite FTS5](https://www.sqlite.org/fts5.html) | Use Unicode tokenization and ascending weighted BM25. Treat user text as terms and use bound MATCH expressions. |
| [SQLite write-ahead logging](https://www.sqlite.org/wal.html), [SQLite online backup](https://www.sqlite.org/backup.html) | Keep writes on the owning machine and create consistent snapshots with the backup API. |
| [WPF threading](https://learn.microsoft.com/en-us/dotnet/desktop/wpf/advanced/threading-model), [SQLite async limitations](https://learn.microsoft.com/en-us/dotnet/standard/data/sqlite/async) | Keep UI objects in the STA process. Use an independent self-contained backend and background HTTP calls. |
| [.NET releases](https://learn.microsoft.com/en-us/dotnet/core/releases-and-support), [ONNX Runtime C#](https://onnxruntime.ai/docs/get-started/with-csharp.html) | Use .NET 10 LTS in its own process and the ONNX Runtime CPU package. |
| [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small) | Use English query and passage prefixes across languages, masked mean pooling, normalization and the model's actual tokenizer. |
| [Sentence Transformers export efficiency](https://sbert.net/docs/sentence_transformer/usage/efficiency.html), [ORT quantization](https://onnxruntime.ai/docs/performance/model-optimizations/quantization.html) | Verify pooling outside token-output exports, and evaluate weight quantization independently from vector storage. |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | Host the model in an owned CPU-only subprocess. Separate generation from search, using a single slot. |
| [Microsoft integrated authentication](https://learn.microsoft.com/en-us/aspnet/core/security/authentication/windowsauth) | Domain identity depends on deployment and testing. A separate explicit LAN profile can use TLS and configured scoped identities without making Kerberos a local launch dependency. |
| [Model2Vec](https://github.com/MinishLab/model2vec), [FastEmbed](https://github.com/qdrant/fastembed) | Static embeddings and lightweight ONNX implementations are comparison inputs. |
| [Docling](https://github.com/docling-project/docling), [RAGFlow](https://github.com/infiniflow/ragflow), [AnythingLLM](https://github.com/Mintplex-Labs/anything-llm) | Keep extraction and stable source provenance distinct from model windows. Keep model provisioning out of ordinary startup. |
