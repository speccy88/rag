"""Audit frozen fixture integrity, public page markers and spreadsheet provenance."""

import json
import re
import unicodedata
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from pypdf import PdfReader

from generate import GROUPS, digest

ROOT = Path(__file__).resolve().parent


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def flat(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def verify():
    source_maps = {name: {row["path"]: row for row in load(f"{name}-manifest.json")["sources"]} for name in ("synthetic", "public")}
    counts = Counter()
    for name, sources in source_maps.items():
        for row in sources.values():
            source = ROOT / name / row["path"]
            assert digest(source) == row["sha256"], f"{source.name} SHA-256 mismatch"
            counts[f"{name}_source_hashes"] += 1
            if source.suffix == ".xlsx":
                with zipfile.ZipFile(source) as workbook:
                    sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
                    assert sheet.find(".//{*}mergeCell").get("ref") == "A1:C1"
                    formula = next(cell for cell in sheet.findall(".//{*}c") if cell.find("./{*}f") is not None)
                    assert formula.findtext("./{*}f") == "C4-C3"
                    values = {cell.get("r"): float(cell.findtext("./{*}v")) for cell in sheet.findall(".//{*}c") if cell.find("./{*}v") is not None}
                    assert abs(values["C4"] - values["C3"] - values[formula.get("r")]) < 0.000001
                    counts["workbook_merges_and_formula_caches"] += 1
    labels = [json.loads(line) for line in (ROOT / "labels.jsonl").read_text(encoding="utf-8").splitlines()]
    split_manifest = load("splits.json")
    assert digest(ROOT / "labels.jsonl") == split_manifest["labels_sha256"]
    assert len(labels) == len({row["id"] for row in labels}) == 240
    assert len({row["question"] for row in labels}) == len(labels)
    assert not set(split_manifest["families"]["dev"]) & set(split_manifest["families"]["test"])
    for split in ("dev", "test"):
        assert sum(row["split"] == split and not row["answerable"] for row in labels) == 20
        assert Counter(row["group"] for row in labels if row["split"] == split) == {key: row[2] for key, row in GROUPS.items()}
    readers = {}
    audit_rows = []
    for row in labels:
        counts["labels"] += 1
        counts["unanswerable"] += int(not row["answerable"])
        assert row["answerable"] == bool(row["expected_assertions"] and row["required_evidence"])
        assert row["family"] in split_manifest["families"][row["split"]]
        query_language, evidence_language, _ = GROUPS[row["group"]]
        assert row["question_language"] == query_language
        for evidence in row["required_evidence"]:
            path = evidence["path"]
            assert evidence["language"] == evidence_language
            source = source_maps[row["origin"]][path]
            for key in ("language", "revision", "sha256"):
                assert evidence[key] == source[key], f"{path} mismatched {key}"
            if row["origin"] == "public":
                if path not in readers:
                    readers[path] = PdfReader(ROOT / "public" / path)
                physical_page = evidence["page"]
                page = readers[path].pages[physical_page - 1]
                extracted = flat(page.extract_text())
                marks = evidence["match_markers"]
                for marker in marks:
                    assert flat(marker) in extracted, f"{row['id']} {path} physical page {physical_page}: absent marker {marker!r}"
                counts["public_page_anchors"] += 1
                audit_rows.append({"id": row["id"], "source": path, "sha256": source["sha256"], "page": physical_page,
                                   "printed_label_from_pdf": readers[path].page_labels[physical_page - 1], "marker_count": len(marks), "status": "pass"})
            if evidence["cell"]:
                assert re.fullmatch(r"(?:[\w ]+!)?[A-Z]+\d+", evidence["cell"])
                counts["labelled_cell_anchors"] += 1
    assert all(row["document"] in source_maps["synthetic"] for row in load("charts-ground-truth.json")["charts"])
    output = ROOT / "evidence" / "corpus-audit.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps({"counts": counts, "splits": split_manifest, "public_anchors": audit_rows}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return counts


if __name__ == "__main__":
    print(dict(verify()))
