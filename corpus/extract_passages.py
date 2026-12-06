"""Export text and source coordinates from originals for retrieval experiments."""

import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from time import perf_counter

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent
TESSERACT = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tesseract-OCR/tesseract.exe"


class Sections(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.title = None
        self.parts = None

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "p"):
            self.parts = []

    def handle_data(self, data):
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "p") and self.parts is not None:
            value = "".join(self.parts)
            self.parts = None
            if tag == "p":
                self.rows.append((self.title, value, None, None))
            else:
                self.title = value


def extract_office(path):
    with zipfile.ZipFile(path) as package:
        if path.suffix == ".docx":
            root = ET.fromstring(package.read("word/document.xml"))
            section = None
            for paragraph in root.findall(".//{*}p"):
                text = "".join(node.text or "" for node in paragraph.findall(".//{*}t"))
                style = paragraph.find("./{*}pPr/{*}pStyle")
                if style is not None:
                    section = text
                elif text:
                    yield section, text, None, None
        else:
            workbook = ET.fromstring(package.read("xl/workbook.xml"))
            sheet_name = workbook.find(".//{*}sheet").get("name")
            sheet = ET.fromstring(package.read("xl/worksheets/sheet1.xml"))
            for row in sheet.findall(".//{*}row"):
                cells = {re.sub(r"\d+", "", cell.get("r")): cell for cell in row.findall("./{*}c")}
                if "A" in cells and "B" in cells:
                    section = cells["A"].findtext(".//{*}t")
                    text = cells["B"].findtext(".//{*}t")
                    if text:
                        yield section, text, None, f'{sheet_name}!{cells["B"].get("r")}'
                elif "C" in cells and cells["C"].find("./{*}f") is not None:
                    cell = cells["C"]
                    text = f'Formula: {cell.findtext("./{*}f")}; cached: {cell.findtext("./{*}v")}'
                    yield "Delta", text, None, f'{sheet_name}!{cell.get("r")}'


def ocr(executable, image, language):
    lang = {"fr": "fra", "en": "eng", "mixed": "eng+fra"}[language]
    command = [str(executable), str(image), "stdout", "-l", lang, "--psm", "6"]
    env = dict(os.environ, OMP_THREAD_LIMIT="1")
    result = subprocess.run(command, capture_output=True, encoding="utf-8", env=env, timeout=30, check=True)
    return result.stdout


def extract_pdf(path, tesseract, language):
    pdf = PdfReader(path)
    for index, page in enumerate(pdf.pages, 1):
        text = page.extract_text()
        if not text.strip() and tesseract and page.images:
            # Synthetic scan PDFs use a single full-page embedded bitmap.
            # Other image-only layouts are excluded from this baseline.
            if len(page.images) == 1:
                with tempfile.TemporaryDirectory(prefix="tkb-ocr-") as staging:
                    bitmap = Path(staging) / "scan.png"
                    page.images[0].image.save(bitmap)
                    text = ocr(tesseract, bitmap, language)
        if text.strip():
            yield None, text, index, None


def extract(path, tesseract, language):
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        yield from extract_pdf(path, tesseract, language)
    elif suffix in (".docx", ".xlsx"):
        yield from extract_office(path)
    elif suffix == ".csv":
        with path.open(encoding="utf-8", newline="") as stream:
            for index, cells in enumerate(csv.reader(stream), 1):
                if len(cells) == 2 and cells[1]:
                    yield cells[0], cells[1], None, f"B{index}"
    elif suffix in (".html", ".htm"):
        parser = Sections()
        parser.feed(path.read_text(encoding="utf-8"))
        yield from parser.rows
    elif suffix in (".txt", ".md"):
        text = path.read_text(encoding="utf-8")
        for block in re.split(r"^## ", text, flags=re.MULTILINE):
            section, _, content = block.partition("\n")
            if content.strip():
                yield section, content.strip(), None, None
    elif suffix == ".png" and tesseract:
        yield None, ocr(tesseract, path, language), 1, None


def export_source(base, source, tesseract):
    path = base / source["path"]
    started = perf_counter()
    stats = dict(path=source["path"], language=source["language"], sha256=source["sha256"])
    rows = []
    try:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != source["sha256"]:
                raise ValueError("source SHA-256 mismatch")
        for index, (section, text, page, cell) in enumerate(extract(path, tesseract, source["language"]), 1):
            rows.append({"id": f"{source['id']}:{index}", "path": source["path"], "text": text, "language": source["language"],
                         "page": page, "section": section, "cell": cell, "family": source["family"], "revision": source["revision"],
                         "sha256": source["sha256"], "superseded": source.get("superseded", False), "equipment": source["equipment"]})
        stats.update(status="ok" if rows else "empty")
    except Exception as error:
        stats.update(status="partial" if rows else "failed", error=f"{type(error).__name__}: {error}")
    stats.update(passages=len(rows), elapsed_ms=1000 * (perf_counter() - started))
    return rows, stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "derived" / "passages.jsonl")
    parser.add_argument("--tesseract", type=Path, default=TESSERACT)
    parser.add_argument("--synthetic-only", action="store_true")
    args = parser.parse_args()
    corpus_names = ["synthetic"] if args.synthetic_only else ["synthetic", "public"]
    sources = []
    for name in corpus_names:
        manifest = json.loads((ROOT / f"{name}-manifest.json").read_text(encoding="utf-8"))
        sources.extend((ROOT / name, {"id": row["path"], **row}) for row in manifest["sources"])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    stats_file = args.output.with_suffix(".stats.jsonl")
    tesseract = args.tesseract if args.tesseract.is_file() else None
    failures = 0
    with ThreadPoolExecutor(max_workers=4) as pool, args.output.open("w", encoding="utf-8", newline="\n") as passages, stats_file.open("w", encoding="utf-8", newline="\n") as stats_stream:
        jobs = [pool.submit(export_source, base, source, tesseract) for base, source in sources]
        for job in jobs:
            rows, stats = job.result()
            if stats["status"] != "ok":
                failures += 1
            for row in rows:
                passages.write(json.dumps(row, ensure_ascii=False) + "\n")
            stats_stream.write(json.dumps(stats, ensure_ascii=False) + "\n")
    print(f"{len(sources)} files, {failures} with absent/partial extraction; {args.output}")


if __name__ == "__main__":
    main()
