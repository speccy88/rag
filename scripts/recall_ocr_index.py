"""Clone the benchmark KB, then reimport its empty scan fixtures through the release API."""
import argparse
import hashlib
from pathlib import Path
import shutil
import sqlite3
import time

from acceptance import wait_import
from release import Host, ROOT, write


def connect_readonly(database):
    return sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--baseline-kb", required=True, type=Path)
    cli.add_argument("--release", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    target = args.output / "kb"
    target.mkdir(parents=True, exist_ok=False)
    if (args.baseline_kb / "active.json").exists():
        raise ValueError("Supply the standalone benchmark index.")
    with connect_readonly(args.baseline_kb / "knowledge.sqlite") as source:
        with sqlite3.connect(target / "knowledge.sqlite") as destination:
            source.backup(destination)
        empty = source.execute("""
            SELECT r.id,r.filename,r.hash,r.status
            FROM revisions r WHERE r.superseded=0 AND r.status='partial'
            AND NOT EXISTS (SELECT 1 FROM anchors a WHERE a.revision_id=r.id AND length(trim(a.raw_text))>0)
            ORDER BY r.filename
        """).fetchall()
    shutil.copytree(args.baseline_kb / "objects", target / "objects")
    paths = []
    for _, filename, digest, _ in empty:
        path = ROOT / "corpus" / "synthetic" / Path(filename).name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Missing verified benchmark source for {filename}")
        paths.append(path)
    if not paths:
        raise RuntimeError("The input has no empty partial fixtures to repair.")
    with Host(args.release, target, args.output / "ocr-reimport.log", "--threads", "2") as host:
        job = wait_import(host, paths)
        write(args.output / "ocr-import.json", job)
        if job["status"] != "completed" or any(item["status"] != "ocr-indexed" for item in job["files"]):
            raise RuntimeError("One or more scans did not produce OCR. See ocr-import.json.")
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            health = host.api("GET", "health")["embeddings"]
            if health["error"] or not health["installed"] or (
                not health.get("pending") and health["required"] == health["indexed"]
            ):
                break
            time.sleep(.25)
        if health["error"] or health["required"] != health["indexed"]:
            raise RuntimeError(str(health))
    results = []
    with connect_readonly(target / "knowledge.sqlite") as db:
        for revision, filename, digest, old_status in empty:
            passages = db.execute("""
                SELECT a.page,a.raw_text,a.bounds FROM anchors a JOIN revisions r ON a.revision_id=r.id
                WHERE r.id=? AND r.hash=? ORDER BY a.page,a.offset
            """, (revision, digest)).fetchall()
            if not passages or any(not text or not bounds for _, text, bounds in passages):
                raise RuntimeError(f"Missing text or bounding boxes for {filename}")
            results.append(dict(filename=filename, sha256=digest, prior_status=old_status,
                                prior_nonempty_anchors=0, passages=passages))
    write(args.output / "ocr-repair.json", {"scans": results, "embeddings": health})
    print(f"Recovered {sum(len(row['passages']) for row in results)} passages in {len(paths)} scans.")


if __name__ == "__main__":
    main()
