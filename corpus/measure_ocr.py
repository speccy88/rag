"""Measure Tesseract CPU OCR on the four noisy English and French fixtures."""

import argparse
import hashlib
import json
import re
import statistics
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from time import perf_counter

from pypdf import PdfReader

from extract_passages import TESSERACT, ocr
from generate import STATIONS, number, record_text

ROOT = Path(__file__).resolve().parent


def tokens(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return re.findall(r"[−-]?[0-9]+(?:[ ,.]\d+)*|[\w]+(?:[\-'’][\w]+)*", normalized)


def distance(a, b):
    previous = list(range(len(b) + 1))
    for index, left in enumerate(a, 1):
        row = [index]
        for j, right in enumerate(b, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (left != right)))
        previous = row
    return previous[-1]


def integrity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tesseract", type=Path, default=TESSERACT)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--output", type=Path, default=ROOT / "evidence" / "ocr.json")
    args = parser.parse_args()
    langs = subprocess.run([str(args.tesseract), "--list-langs"], check=True, capture_output=True, text=True).stdout
    version = subprocess.run([str(args.tesseract), "--version"], check=True, capture_output=True, text=True).stdout
    tessdata = args.tesseract.parent / "tessdata"
    hashes = {name: integrity(tessdata / f"{name}.traineddata") for name in ("eng", "fra")}
    runs = []
    failures = []
    with tempfile.TemporaryDirectory(prefix="tkb-ocr-test-") as directory:
        scratch = Path(directory)
        invalid = scratch / "malformed.png"
        invalid.write_bytes(b"not a PNG")
        try:
            ocr(args.tesseract, invalid, "en")
            failures.append({"fixture": invalid.name, "expected": "rejection", "status": "unexpected_success"})
        except subprocess.CalledProcessError as error:
            failures.append({"fixture": invalid.name, "expected": "rejection", "status": "pass", "return_code": error.returncode, "stderr": error.stderr})
        for station in STATIONS:
            for language, format_ in zip(("en", "fr"), station.formats):
                if format_ not in ("png", "scan"):
                    continue
                path = ROOT / "synthetic" / f'{station.slug} R2 {language}.{"pdf" if format_ == "scan" else "png"}'
                if format_ == "scan":
                    bitmap = scratch / f"{station.slug}-{language}.png"
                    pdf = PdfReader(path)
                    assert not pdf.pages[0].extract_text().strip()
                    pdf.pages[0].images[0].image.save(bitmap)
                else:
                    bitmap = path
                title = f"{station.tag} — {station.name_en if language == 'en' else station.name_fr}"
                reference = tokens(" ".join([title] + [text for row in record_text(station, language, False) for text in row]))
                critical = [station.tag, station.decoy_tag, station.alarm, "20", number(station.nominal, language),
                            number(station.trip, language), number(station.cold, language), number(station.capacity, language)]
                for repetition in range(args.repetitions):
                    started = perf_counter()
                    text = ocr(args.tesseract, bitmap, language)
                    elapsed_ms = 1000 * (perf_counter() - started)
                    observed_tokens = tokens(text)
                    found = {value: tokens(value)[0] in observed_tokens for value in critical}
                    runs.append({"path": path.name, "sha256": integrity(path), "format": format_, "language": language,
                                 "repetition": repetition + 1, "milliseconds": elapsed_ms, "critical": found, "transcript": text,
                                 "word_errors": distance(reference, observed_tokens), "reference_words": len(reference)})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    summary = {}
    for language in ("en", "fr"):
        samples = [row for row in runs if row["language"] == language]
        firsts = [row for row in samples if row["repetition"] == 1]
        summary[language] = {"unique_documents": len(firsts), "timing_samples": len(samples),
                             "median_ms": statistics.median(row["milliseconds"] for row in samples),
                             "critical_exact": sum(sum(row["critical"].values()) for row in firsts),
                             "critical_total": sum(len(row["critical"]) for row in firsts),
                             "word_errors": sum(row["word_errors"] for row in firsts),
                             "reference_words": sum(row["reference_words"] for row in firsts)}
    output = {"tesseract_version": version, "tesseract_sha256": integrity(args.tesseract), "available_languages": langs,
              "traineddata_sha256": hashes, "inference_options": {"psm": 6, "OMP_THREAD_LIMIT": 1},
              "summary": summary, "runs": runs, "malformed": failures}
    args.output.write_text(json.dumps(output, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
