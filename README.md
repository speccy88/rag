# Technical Knowledge Base

Local Windows 11 x64 desktop search for technical documents and maintenance records. The application uses Windows PowerShell 5.1 and WPF in an STA desktop host, a separate self-contained .NET 10 backend, SQLite and CPU inference.

## Screenshots

**English desktop.** Hybrid search retrieves English and French maintenance records. The structured answer cites the revision and the original pressure and temperature for pump M-4501.

![English Technical Knowledge Base showing hybrid results and the cited M-4501 service pressure](docs/screenshots/demo-english.png)

**French desktop.** The same demo shows the French interface, original-language excerpts and the recorded value of 5,4 bar with water at 20 °C.

![French Technical Knowledge Base showing bilingual source excerpts and a cited 5,4 bar answer](docs/screenshots/demo-french.png)

## Run

Build the Windows release using the commands below, then open `artifacts\Technical Knowledge Base\Launch.cmd`. Choose **Try an example** to get a cited pressure specification from the bilingual demo. See the [English quick start](docs/quickstart.en.md) or [guide de démarrage](docs/quickstart.fr.md).

The build writes the Windows x64 application and the optional offline model pack as separate ZIPs under `artifacts/`. The application ZIP includes the demo and works with BM25 before models are provisioned.

With the bundled encoder installed, the desktop opens with the revised bilingual hybrid search. See the [recall evaluation](docs/recall-quality.md) for results on new document families, including the cost in query latency. To recover an empty scan imported under the previous release, reimport its original file with the original metadata.

## Reproduce

Run PowerShell from this checkout. The build uses the SDK in `global.json`, Python 3.12 for staging and benchmarks, and project-local dependencies. The ordinary desktop launch requires neither development environment.

```powershell
py -3.12 experiments/provision.py core
py -3.12 experiments/provision.py generation
pwsh -NoProfile -File scripts/Build-Release.ps1 -Provisioned -Archive -ModelArchive -Locked
py -3.12 scripts/acceptance.py --output artifacts/acceptance-recheck
py -3.12 scripts/benchmark.py --quick --split test --output artifacts/quick-recheck
py -3.12 corpus/download_public.py
py -3.12 scripts/benchmark.py --split test --repeats 3 --output artifacts/full-recheck
```

For a clean build, create the experimental environment and export the pinned Granite FP32 artifact using [the model benchmark setup](docs/model-benchmarks.md). Use the local Tesseract 5.4.0 directory through `-Tesseract` to include OCR. `-VcCrt` can point to an authorized x64 CRT redistributable folder.

Additional documentation includes the [architecture and LAN guide](docs/architecture.md), [corpus and extraction studies](docs/corpus.md), [selection report](docs/model-selection.md), [experiment plan](docs/experiment-plan.md) and [Windows acceptance report](docs/acceptance.md).
