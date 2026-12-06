"""Compare the application PDF text engine with Docling on four pinned pages."""

import argparse
import hashlib
import importlib.metadata
import json
import os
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


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normal(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def score(raw, markers):
    text = raw.pop("text")
    normalized = normal(text)
    return raw | {"markers_present": [normal(marker) in normalized for marker in markers],
                  "extraction_characters": len(text), "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def docling_runner():
    import torch
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    assert torch.version.cuda is None, "require CPU-only torch wheel"
    options = PdfPipelineOptions(do_ocr=False, do_table_structure=True,
                                 accelerator_options=AcceleratorOptions(num_threads=2, device=AcceleratorDevice.CPU))
    return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["pdfpig", "docling"], required=True)
    parser.add_argument("--repetitions", type=int, default=3)
    args = parser.parse_args()
    cache = ROOT / ".docling-cache"
    os.environ["HF_HOME"] = str(cache)
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["OMP_NUM_THREADS"] = "2"
    cache.mkdir(exist_ok=True)

    staging = ROOT / "derived" / "pdf-comparison"
    staging.mkdir(parents=True, exist_ok=True)
    native = ROOT / "pdf-native" / "bin" / "Release" / "net10.0" / "PdfNative.dll"
    docling = docling_runner() if args.backend == "docling" else None
    rows = []
    for index, (origin, source, physical, markers) in enumerate(CASES, 1):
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
                    raw = {"elapsed_ms": (perf_counter() - start) * 1000, "iteration": iteration,
                           "text": result.document.export_to_markdown(), "tables": len(result.document.tables)}
                    extracted.append(score(raw, markers))
            else:
                native_result = subprocess.run(["dotnet", str(native), str(single), str(args.repetitions)], check=True,
                                               timeout=35, capture_output=True, encoding="utf-8")
                extracted = [score(json.loads(line), markers) for line in native_result.stdout.splitlines()]
            status = "measured"
        except Exception as error:
            status = "failed"
            extracted.append({"error": f"{type(error).__name__}: {error}"})
        rows.append({"source": source, "source_sha256": digest(path), "physical_page": physical, "marker_count": len(markers),
                     "status": status, "runs": extracted})
        print(f"{args.backend} {path.name} page {physical}: {status} {extracted}", flush=True)
    measured = [case for case in rows if case["status"] == "measured"]
    warm = [run["elapsed_ms"] for case in measured for run in case["runs"] if run["iteration"] > 0]
    result = {"backend": args.backend, "device": "CPU", "pages_measured": len(measured), "pages_planned": len(rows),
              "markers_found": sum(sum(case["runs"][0]["markers_present"]) for case in measured), "markers_planned": sum(case["marker_count"] for case in rows),
              "warm_median_ms": statistics.median(warm) if warm else None, "warm_samples": len(warm), "cases": rows}
    if docling:
        result["dependency_versions"] = {name: importlib.metadata.version(name) for name in ("docling", "docling-core", "docling-parse", "torch")}
        result["cpu_threads"] = 2
        result["artifact_hash_blob_files"] = {file.name: digest(file) for file in cache.rglob("blobs/*") if file.is_file()}
    else:
        result["dependency_versions"] = {"PdfPig": "0.1.16", "runtime": ".NET 10"}
    output = ROOT / "evidence" / f"pdf-{args.backend}.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
