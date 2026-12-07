"""Launch the portable WPF desktop offline, import a real scan and verify the cited default search."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time

from generation_lifecycle import process_list, until
from release import ROOT, sha, write


QUERY = "When alarm E118 appears as S-9401 is starting, what should be inspected first?"
PROOF = "nozzle screen"
SOURCE_HASH = "1c2836fdf1752614f1d17b9ad7447396358cb7edef19d7aa2d91f148855a762f"


def run(args):
    release, out = args.release.resolve(), args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    original = ROOT / "corpus" / "synthetic" / "spray R2 en.png"
    if sha(original) != SOURCE_HASH:
        raise RuntimeError("Synthetic spray-manifold scan does not match its recorded hash.")
    source = out / "Épreuve S-9401 — image.png"
    shutil.copy2(original, source)
    # Only the pixels are imported. No fact, title, or answer sidecar accompanies the scan.
    kb = out / "Banc épreuve"
    shutil.copytree(release / "demo", kb)
    local = out / "application-data"
    local.mkdir()
    env = os.environ.copy()
    env["LOCALAPPDATA"] = str(local)
    env["PATH"] = str(Path(os.environ["SYSTEMROOT"]) / "System32")
    for key in ("DOTNET_ROOT", "PYTHONPATH", "PYTHONHOME", "TESSDATA_PREFIX"):
        env.pop(key, None)
    obs = out / "wpf-result.json"
    exe = release / "TechnicalKnowledgeBase.exe"
    proc = subprocess.Popen([
        str(exe), "-KnowledgeBase", str(kb), "-SettingsFile", str(out / "settings.json"),
        "-Language", "en", "-SmokeImport", str(source), "-SmokeQuery", QUERY, "-SmokeResult", str(obs),
    ], env=env, cwd=out)
    child = None
    result = {"wpf_pid": proc.pid, "expected_mode": args.expected_mode, "query": QUERY, "input_sha256": SOURCE_HASH,
              "app_sha256": sha(exe), "ui_sha256": sha(release / "TechnicalKnowledgeBase.ps1"),
              "server_sha256": sha(release / "backend" / "TechnicalKnowledgeBase.Server.dll"),
              "storage_sha256": sha(release / "backend" / "KnowledgeBase.Storage.dll")}
    try:
        deadline = time.monotonic() + 100
        while not obs.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(.2)
        if not obs.is_file():
            raise RuntimeError(f"No WPF observation, desktop exit code {proc.poll()}. See {local}.")
        child = next((p for p, pp, name in process_list()
                      if pp == proc.pid and name.casefold() == "technicalknowledgebase.server.exe"), None)
        if child is None:
            raise RuntimeError("The WPF process does not own the backend.")
        record = json.loads(obs.read_text(encoding="utf-8-sig"))
        result.update({"backend_pid": child, "requested_mode": record["requestedMode"],
                       "effective_mode": record["effectiveMode"], "visible_window": record["visibleWindow"],
                       "answer": record["answer"], "hits": record["hits"]})
        if record["requestedMode"] != args.expected_mode or record["effectiveMode"] != args.expected_mode:
            raise RuntimeError(f"Wrong selected or executed default: {record['requestedMode']}, {record['effectiveMode']}")
        if not record["visibleWindow"] or record["query"] != QUERY or PROOF not in record["answer"].casefold():
            raise RuntimeError("Expected visible WPF answer was missing.")
        answer_text = record["answer"].casefold()
        other_station = ("v-4711", "e056", "check valve seat")
        if any(marker in answer_text for marker in other_station):
            raise RuntimeError("The S-9401 answer contains a maintenance instruction from the V-4711/E056 case.")
        result["excludes_other_station_instruction"] = True
        with sqlite3.connect((kb / "knowledge.sqlite").resolve().as_uri() + "?mode=ro", uri=True) as db:
            for ranked in record["sources"]:
                anchor = ranked["hit"]["anchorId"]
                source_row = db.execute("""
                    SELECT r.hash,r.status,a.page,a.bounds,a.raw_text FROM revisions r
                    JOIN anchors a ON a.revision_id=r.id WHERE a.id=? AND r.superseded=0
                """, (anchor,)).fetchone()
                if not source_row or source_row[0] != SOURCE_HASH or PROOF not in source_row[4].casefold():
                    continue
                if "[" + ranked["citation"] + "]" not in record["answer"]:
                    continue
                if source_row[1] != "ocr-indexed" or source_row[2] != 1 or not json.loads(source_row[3])["BoxHeight"]:
                    raise RuntimeError("OCR source location or bounds are missing.")
                result.update(citation=ranked["citation"], anchor=anchor, page=source_row[2],
                              bounds=json.loads(source_row[3]), ocr_text=source_row[4])
                break
            else:
                raise RuntimeError("The answer does not cite the imported scan's actual evidence.")
        print(f"WPF {proc.pid} shows {args.expected_mode}, {record['answer']}", flush=True)
        result["status"] = "pass"
        write(out / "desktop.json", result)
        if args.hold_seconds:
            # A real OS accessibility observer may close the desktop earlier.
            try:
                proc.wait(timeout=args.hold_seconds)
            except subprocess.TimeoutExpired:
                pass
    except Exception as error:
        result.update(status="fail", error=repr(error))
        raise
    finally:
        if child is None:
            child = next((p for p, pp, name in process_list()
                          if pp == proc.pid and name.casefold() == "technicalknowledgebase.server.exe"), None)
        if proc.poll() is None:
            # Restrict cleanup to the handle returned by this launch. The backend
            # has an explicit --parent monitor and exits when its own parent ends.
            proc.terminate()
        proc.wait(timeout=10)
        stopped = child is None or bool(until(lambda: all(p != child for p, _, _ in process_list()), 15))
        result["owned_backend_exited"] = stopped
        if not stopped:
            result.update(status="fail", cleanup_error=f"Owned backend {child} survived parent exit")
        write(out / "desktop.json", result)
        if not stopped:
            raise RuntimeError(result["cleanup_error"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--release", required=True, type=Path)
    cli.add_argument("--output", required=True, type=Path, help="Use a new directory to preserve other runs.")
    cli.add_argument("--expected-mode", required=True, choices=["hybrid", "bm25"])
    cli.add_argument("--hold-seconds", type=int, choices=range(0, 121), default=0, metavar="0..120",
                     help="Keep the verified window open for a Windows UI Automation inspection.")
    run(cli.parse_args())
