"""Compare the application PDF text engine with Docling on four pinned pages."""

import argparse
import hashlib
import importlib.metadata
import json
import os
import shutil
import statistics
import subprocess
import unicodedata
from pathlib import Path
from time import perf_counter

from pypdf import PdfReader, PdfWriter

ROOT = Path(__file__).resolve().parent
CASES = [
    ("synthetic", "transfer R2 fr.pdf", 1, ["P-612O", "8,3 bar", "9,7 bar", "-18 °C", "bride d’aspiration"]),
    ("public", "acs355-quick-guide-en.pdf", 2, ["2001", "2202", "0001", "OVERCURRENT", "trip limit"]),
    ("public", "ti-lm358.pdf", 10, ["LM358A", "Electrical Characteristics", "VOS", "Input offset voltage", "20 kHz"]),
    ("public", "atv320-installation-fr.pdf", 16, ["NVE21777", "NVE41296", "Français", "Documents à consulter"]),
]
DOCLING_ARTIFACTS = {
    "docling-project/docling-layout-heron": ("8f39ad3c0b4c58e9c2d2c84a38465abf757272d8", ["*.json", "model.safetensors"]),
    "docling-project/docling-models": ("fc0f2d45e2218ea24bce5045f58a389aed16dc23", ["model_artifacts/tableformer/*/*"]),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normal(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def score(raw, markers, transcript_path):
    text = raw.pop("text")
    transcript_path.write_text(text, encoding="utf-8", newline="\n")
    normalized = normal(text)
    return raw | {"markers_present": [normal(marker) in normalized for marker in markers],
                  "extraction_characters": len(text), "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def docling_runner(cache, offline, table_mode, case_timeout):
    import torch
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, TableFormerMode, TableStructureOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from huggingface_hub import snapshot_download

    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    assert torch.version.cuda is None, "require CPU-only torch wheel"
    artifacts_path = cache / "pinned"
    for repo_id, (revision, patterns) in DOCLING_ARTIFACTS.items():
        snapshot = Path(snapshot_download(repo_id, revision=revision, allow_patterns=patterns,
                                          local_files_only=offline))
        shutil.copytree(snapshot, artifacts_path / repo_id.replace("/", "--"), dirs_exist_ok=True)
    options = PdfPipelineOptions(do_ocr=False, do_table_structure=True, document_timeout=case_timeout, artifacts_path=artifacts_path,
                                 table_structure_options=TableStructureOptions(mode=TableFormerMode(table_mode)),
                                 accelerator_options=AcceleratorOptions(num_threads=2, device=AcceleratorDevice.CPU))
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["pdfpig", "docling"], required=True)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--offline", action="store_true", help="Use previously provisioned Docling weights")
    parser.add_argument("--cases", nargs="+", type=int, choices=range(1, len(CASES) + 1), help="Run only specified one-based cases")
    parser.add_argument("--results", type=Path, help="Optional location for the trial's JSON results")
    parser.add_argument("--table-mode", choices=["accurate", "fast"], default="accurate")
    parser.add_argument("--case-timeout", type=float, default=120)
    args = parser.parse_args()
    cache = ROOT / ".docling-cache"
    os.environ["HF_HOME"] = str(cache)
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["OMP_NUM_THREADS"] = "2"
    if args.offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
    cache.mkdir(exist_ok=True)

    staging = ROOT / "derived" / "pdf-comparison"
    staging.mkdir(parents=True, exist_ok=True)
    native = ROOT / "pdf-native" / "bin" / "Release" / "net10.0" / "PdfNative.dll"
    docling = docling_runner(cache, args.offline, args.table_mode, args.case_timeout) if args.backend == "docling" else None
    output = args.results or ROOT / "evidence" / f"pdf-{args.backend}.json"
    output.parent.mkdir(exist_ok=True)
    incremental_output = output.with_suffix(".cases.jsonl")
    incremental_output.write_text("", encoding="utf-8", newline="\n")
    rows = []
    for index, (origin, source, physical, markers) in enumerate(CASES, 1):
        if args.cases and index not in args.cases:
            continue
        path = ROOT / origin / source
        single = staging / f"case-{index}.pdf"
        writer = PdfWriter()
        writer.add_page(PdfReader(path).pages[physical - 1])
        writer.write(single)
        extracted = []
        try:
            if docling:
                for iteration in range(args.repetitions):
                    start = perf_counter()
                    result = docling.convert(single)
                    raw = {"elapsed_ms": (perf_counter() - start) * 1000, "iteration": iteration, "conversion_status": result.status.value,
                           "text": result.document.export_to_markdown(), "tables": len(result.document.tables)}
                    transcript = staging / f"{output.stem}-case-{index}-{iteration}.txt"
                    extracted.append(score(raw, markers, transcript))
                    print(f"{args.backend} case {index} repetition {iteration + 1} elapsed {raw['elapsed_ms']:.1f} ms", flush=True)
                    if raw["conversion_status"] != "success":
                        break
            else:
                native_result = subprocess.run(["dotnet", str(native), str(single), str(args.repetitions)], check=True,
                                               timeout=35, capture_output=True, encoding="utf-8")
                extracted = [score(json.loads(line), markers, staging / f"{output.stem}-case-{index}-{iteration}.txt")
                             for iteration, line in enumerate(native_result.stdout.splitlines())]
            status = "partial" if any(run.get("conversion_status", "success") != "success" for run in extracted) else "measured"
        except Exception as error:
            status = "failed"
            extracted.append({"error": f"{type(error).__name__}: {error}"})
        row = {"source": source, "source_sha256": digest(path), "physical_page": physical, "marker_count": len(markers),
               "status": status, "runs": extracted}
        rows.append(row)
        with incremental_output.open("a", encoding="utf-8", newline="\n") as progress:
            progress.write(json.dumps(row, ensure_ascii=True) + "\n")
        print(f"{args.backend} {path.name} page {physical}: {status} {extracted}", flush=True)
    measured = [case for case in rows if case["status"] == "measured"]
    warm = [run["elapsed_ms"] for case in measured for run in case["runs"] if run["iteration"] > 0]
    result = {"backend": args.backend, "device": "CPU", "pages_measured": len(measured), "pages_planned": len(rows),
              "markers_found": sum(sum(case["runs"][0]["markers_present"]) for case in measured), "markers_planned": sum(case["marker_count"] for case in rows),
              "warm_median_ms": statistics.median(warm) if warm else None, "warm_samples": len(warm), "cases": rows}
    if docling:
        result["dependency_versions"] = {name: importlib.metadata.version(name) for name in ("docling", "docling-core", "docling-parse", "torch")}
        result["cpu_threads"] = 2
        result["offline_cached_weights"] = args.offline
        result["table_mode"] = args.table_mode
        result["case_timeout_seconds"] = args.case_timeout
        result["artifact_revisions"] = {repo_id: revision for repo_id, (revision, _) in DOCLING_ARTIFACTS.items()}
        result["artifact_sha256"] = {
            file.relative_to(cache).as_posix(): digest(file)
            for file in cache.rglob("*")
            if file.is_file() and "snapshots" in file.parts and not file.name.endswith(".lock")
        }
    else:
        result["dependency_versions"] = {"PdfPig": "0.1.16", "runtime": ".NET 10"}
    output.write_text(json.dumps(result, indent=2, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n")
    if docling and len(measured) != len(rows):
        # A timed-out Docling stage can retain non-daemon model threads after returning.
        # This isolated command has closed its result files, so the process can exit.
        os._exit(2)


if __name__ == "__main__":
    main()
