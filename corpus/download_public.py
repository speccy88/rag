"""Download only manifest-listed manufacturer originals and verify their bytes."""

import argparse
import hashlib
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "public-manifest.json"


def schneider(reference, name, document_type="User guide"):
    query = urlencode({"p_Doc_Ref": reference, "p_File_Name": name, "p_enDocType": document_type})
    return f"https://download.se.com/files?{query}"


def collect_sources():
    rows = []
    abb = "https://library.e.abb.com/public/"
    ti = "https://www.ti.com/lit/ds/symlink/"
    for name, revision, reference, language, location in [
        ("acs355-user-manual-en", "E", "3AUA0000066143", "en", "805f31a82d524d8aa8a750011e2cd001/EN_ACS355_UM_E_A5.pdf"),
        ("acs355-user-manual-fr", "D", "3AUA0000071760", "fr", "64c2910050f24049a31e653660fc04d1/FR_ACS355_UM_D.pdf"),
        ("acs355-quick-guide-en", "C", "3AXD50000622467", "en", "80127fbfd73f4ce98e8228c8dc643a86/EN_ACS355_QISG_C_A3.pdf"),
        ("acs355-quick-guide-fr", "A", "3AXD50000629435", "fr", "7d85f37f599e4f1da53a482d79c12634/FR_ACS355_QISG_A_A3.pdf"),
    ]:
        rows.append(dict(id=name, revision=revision, reference=reference, language=language,
                         family="ABB ACS355", equipment=["ACS355"], publisher="ABB", url=abb + location))
    for name, revision, reference, language, filename in [
        ("atv320-programming-en", "06", "NVE41295", "en", "ATV320_Programming_Manual_EN_NVE41295_06.pdf"),
        ("atv320-programming-fr", "05", "NVE41296", "fr", "ATV320_Programming_manual_FR_NVE41296_05.pdf"),
        ("atv320-installation-en", "09", "NVE41289", "en", "ATV320_Installation_manual_EN_NVE41289_09.pdf"),
        ("atv320-installation-fr", "09", "NVE41290", "fr", "ATV320-Installation-manual-FR-NVE41290-09.pdf"),
        ("atv320-getting-started-en", "04", "NVE21763", "en", "ATV320_Getting_Started_EN_NVE21763_04.pdf"),
        ("atv320-getting-started-fr", "04", "NVE21771", "fr", "ATV320_Getting_Started_FR_NVE21771_04.pdf"),
    ]:
        kind = "Instruction sheet" if "getting-started" in name else "User guide"
        rows.append(dict(id=name, revision=revision, reference=reference, language=language,
                         family="Schneider ATV320", equipment=["ATV320"], publisher="Schneider Electric",
                         url=schneider(reference, filename, kind)))
    for name, revision, reference in [("lm358", "AB", "SLOS068AB"), ("lm393", "AH", "SLCS005AH")]:
        rows.append(dict(id="ti-" + name, revision=revision, reference=reference, language="en",
                         family="TI " + name.upper(), equipment=[name.upper()], publisher="Texas Instruments",
                         url=ti + name + ".pdf"))
    for row in rows:
        row.update(path=row["id"] + ".pdf", collection="Public manufacturer documents",
                   redistribution="Direct manufacturer download. Redistribution permission unverified. Excluded from release.")
    return rows


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_sidecar(target, row):
    sidecar = target.with_suffix(".pdf.tkb.json")
    metadata = {key: row[key] for key in ("family", "language", "revision", "equipment", "collection")}
    metadata.update(documentId=row["id"], title=f"{row['family']} — {row['id']} ({row['reference']})")
    sidecar.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def get_one(row, output, capture):
    target = output / row["path"]
    temporary = target.with_suffix(".pdf.part")
    expected = row.get("sha256")
    if not expected and not capture:
        raise ValueError(f"{row['id']}: no pinned SHA-256")
    if target.exists() and expected and digest(target) == expected:
        write_sidecar(target, row)
        return row
    request = Request(row["url"], headers={"User-Agent": "Technical-Knowledge-Base-fixture/1.0"})
    try:
        with urlopen(request, timeout=45) as remote, temporary.open("wb") as destination:
            if remote.read(5) != b"%PDF-":
                raise ValueError("download does not begin with a PDF header")
            destination.write(b"%PDF-")
            shutil.copyfileobj(remote, destination)
        actual = digest(temporary)
        if expected and expected != actual:
            raise ValueError(f"expected {expected}; received {actual}. Existing file preserved.")
        temporary.replace(target)
        write_sidecar(target, row)
    finally:
        temporary.unlink(missing_ok=True)
    return dict(row, sha256=actual, bytes=target.stat().st_size,
                retrieved_utc=datetime.now(UTC).date().isoformat())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "public")
    parser.add_argument("--capture-manifest", action="store_true", help="Maintainer mode, before freezing labels")
    args = parser.parse_args()
    rows = collect_sources() if args.capture_manifest else json.loads(MANIFEST.read_text(encoding="utf-8"))["sources"]
    args.output.mkdir(parents=True, exist_ok=True)
    errors = 0
    with ThreadPoolExecutor(max_workers=4) as executor:
        jobs = [(row, executor.submit(get_one, row, args.output, args.capture_manifest)) for row in rows]
        for index, (row, future) in enumerate(jobs):
            try:
                rows[index] = future.result()
                print(f"verified {row['path']}: {rows[index]['sha256']}", flush=True)
            except (OSError, ValueError) as error:
                errors += 1
                print(f"failed {row['path']}: {error}", flush=True)
    if args.capture_manifest:
        MANIFEST.write_text(json.dumps({"format": 1, "sources": rows}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return int(errors != 0)


if __name__ == "__main__":
    raise SystemExit(main())
