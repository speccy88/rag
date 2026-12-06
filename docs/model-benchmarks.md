# Reproduce the model experiments

Run the following from the repository root on Windows x64 with Python 3.12 and PowerShell 7. Model artifacts are downloaded from pinned public URLs into the ignored `experiments/cache` folder. The dataset extractor reads documents locally.

```powershell
py -3.12 -m venv experiments/.venv
& experiments/.venv/Scripts/python.exe -m pip install --extra-index-url https://download.pytorch.org/whl/cpu -r experiments/requirements.lock
pwsh -NoProfile -File experiments/Run-ModelBenchmarks.ps1 -Mode Quick -Provision
```

The quick path verifies the production E5 files, Windows llama.cpp CPU pack and the required Q4 artifacts, then runs a five-input CPU parity check and one pass of the six generation fixtures on Qwen3-0.6B Q4_K_M. Artifact download, initialization and transient failures have separate records. The quick run requires model space measured in gigabytes.

For the complete experiment harness, first produce `corpus/derived/passages.jsonl` from the local corpus according to [Corpus fixtures](corpus.md), then run this command. Its candidate sweep can take many minutes on the i5, and the full shared corpus encoder pass can take substantially longer. Use an idle machine for clean timing.

```powershell
pwsh -NoProfile -File experiments/Run-ModelBenchmarks.ps1 -Mode Full -Provision -Threads 2
```

To recreate selected intermediate results independently:

```powershell
& experiments/.venv/Scripts/python.exe experiments/provision.py all
& experiments/.venv/Scripts/python.exe experiments/provision_encoders.py
& experiments/.venv/Scripts/python.exe experiments/benchmark_encoders.py --run reproduce-encoders
& experiments/.venv/Scripts/python.exe experiments/benchmark_generation.py --run generation-reproduce
& experiments/.venv/Scripts/python.exe experiments/benchmark_genai.py --run genai-cpu-win-reproduce
& experiments/.venv/Scripts/python.exe experiments/e5_parity.py --repo ibm-granite/granite-embedding-107m-multilingual --output experiments/results/granite-parity-reproduce.json
& experiments/.venv/Scripts/python.exe experiments/report_models.py
```

The encoder benchmark exports Granite and the QA models from pinned safetensors when their publisher repositories omit an ONNX model. Local exports record opset 17 with a native CPU forward pass. Preserve the generated Granite graph alongside its tokenizer and SentencePiece model. A re-export can produce byte-different artifacts even if vectors agree, so reuse a matched snapshot fingerprint or rebuild the index.

For resumable downloading, incomplete downloads use a `.partial` filename. Models are activated only after expected file length and SHA-256 match. If a completed local file fails verification, move it aside and repeat provisioning. The release distribution has a separate runtime provisioner, so normal launch does not execute these commands.
