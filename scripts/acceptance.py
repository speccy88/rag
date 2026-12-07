"""Windows release acceptance against a fresh data directory and self-contained server."""
from __future__ import annotations

import argparse
import concurrent.futures
import math
from pathlib import Path
import shutil
import socket
import time
import urllib.error

from release import Host, ROOT, read, request, write


def wait_import(host, paths, options=None):
    job = host.api("POST", "import", {"paths": [str(path) for path in paths], "options": options})
    for _ in range(2000):
        job = host.api("GET", "jobs/" + job["id"])
        if job["status"] in {"completed", "failed", "cancelled"}:
            return job
        time.sleep(.12)
    raise TimeoutError("Import did not finish.")


def search(host, query, mode="bm25", answer="facts", **parameters):
    return host.api("POST", "search", dict(query=query, mode=mode, answer=answer, **parameters))


def check_unauthorized(host):
    try:
        request(host.url, "wrong-token", "GET", "collections")
    except urllib.error.HTTPError as error:
        assert error.code == 401
        return {"status": error.code}
    raise AssertionError("Unknown token accepted")


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True)) / (math.hypot(*a) * math.hypot(*b))


def parity(host):
    model = host.api("GET", "health")["embeddings"]["model"]
    fixture = "granite-parity.json" if model.startswith("granite") else "e5-parity.json"
    evidence = read(ROOT / "experiments" / "results" / fixture)
    rows = []
    for case in evidence["cases"]:
        outcome = host.api("POST", "diagnostics/embedding",
                           {"query": case["text"], "mode": "bm25" if case["role"] == "query" else "vector"})
        vector = case.get("vector") or case.get("embedding")
        actual = outcome["vectors"][0]
        rows.append({"role": case["role"], "text": case["text"], "token_ids_match": case["token_ids"] == outcome["tokenIds"],
                     "python_ids": case["token_ids"], "dotnet_ids": outcome["tokenIds"],
                     "cosine": cosine(vector, actual), "max_abs_error": max(abs(x-y) for x,y in zip(vector, actual, strict=True))})
    assert all(row["token_ids_match"] and row["cosine"] >= .99999 for row in rows), rows
    return rows


def run(args):
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    rows = []

    def test(name, action):
        try:
            value = action()
            result = dict(test=name, status="pass", detail=value)
        except Exception as error:
            result = dict(test=name, status="fail", detail=repr(error))
        rows.append(result)
        print(f"{result['status']:4} {name}", flush=True)
        write(out / "acceptance.json", rows)
        return result.get("detail")

    release = args.release.resolve()
    data = out / "Essai français 長 atelier"
    shutil.copytree(release / "demo", data)
    source_dir = out / "source moved · équipement"
    source_dir.mkdir()
    path = source_dir / "Manuel révisé équipement AX-001.txt"
    path.write_text("Commissioning\nAX-001 reference gate: élévation nominale 42 kPa, eau à 20 °C.", encoding="utf-8")
    bad = source_dir / "Rapport illisible.pdf"
    bad.write_bytes(b"%PDF-1.7\ninvalid fixture")
    port = args.port
    extra = ["--diagnostics", "true"]
    if port:
        extra.extend(["--port", str(port)])
    with Host(release, data, out / "backend.log", *extra) as host:
        test("loopback host baseline", lambda: host.api("GET", "health"))
        test("unauthorized token rejected", lambda: check_unauthorized(host))

        def owner_and_port():
            port = int(host.url.rsplit(":", 1)[1])
            checks = {}
            for scenario, kb, options in [
                ("occupied-port", out/"second-process", ["--port",str(port)]),
                ("second-owner", data, []),
            ]:
                try:
                    with Host(release,kb,out/(scenario+".log"),*options):
                        checks[scenario] = False
                except RuntimeError:
                    checks[scenario] = True
            assert all(checks.values()),checks
            return checks
        test("occupied port and second writer are rejected", owner_and_port)

        def demo():
            french = search(host, "Quelle est la pression de service nominale de M-4501 ?", language="fr", sourceLanguage="fr")
            english = search(host, "What is the nominal service pressure of M-4501?", sourceLanguage="en")
            assert "5,4 bar" in french["answer"]["text"] and "5.4 bar" in english["answer"]["text"]
            assert all(source["hit"]["language"] == "fr" for source in french["sources"])
            assert not french["answer"]["abstained"]
            return {"en": english, "fr": french}
        test("portable bilingual pre-indexed demo and language filters", demo)

        def import_files():
            status = wait_import(host, [path, bad], {"collection": "Acceptance", "language": "fr", "equipment": "AX-001", "revision": "R1"})
            assert len(status["files"]) == 2
            assert status["files"][0]["chunks"] > 0 and status["files"][1]["chunks"] == 0
            item = search(host, "AX-001 élévation 42", answer="extractive", collection="Acceptance")
            assert item["sources"] and "42" in item["answer"]["text"]
            anchor = item["sources"][0]["hit"]["anchorId"]
            source = host.api("GET", "source/" + anchor)
            download = host.api("GET", f"source/{anchor}/file")
            assert download == path.read_bytes() and source["filename"] == path.name
            return status
        test("accented spaced-path import, corrupt PDF isolation, cited answer and original", import_files)

        def scan_evidence():
            fixtures = ROOT / "corpus" / "synthetic"
            evidence = {
                "booster R2 fr.png": ("fr", "E056", "clapet antiretour"),
                "booster R2 en.pdf": ("en", "E056", "check valve seat"),
            }
            job = wait_import(host, [fixtures / name for name in evidence], {"collection": "Scans"})
            assert all(item["status"] == "ocr-indexed" for item in job["files"]), job
            details = {}
            for filename, (language, alarm, component) in evidence.items():
                response = search(host, f"{alarm} {component}", answer="sources",
                                  collection="Scans", sourceLanguage=language)
                anchor = next(row["hit"]["anchorId"] for row in response["sources"]
                              if alarm in row["hit"]["text"] and component in row["hit"]["text"])
                source = host.api("GET", "source/" + anchor)
                assert source["filename"] == filename and source["page"] == 1 and source["boundsJson"], source
                image = host.api("GET", f"source/{anchor}/preview")
                assert image.startswith(b"\x89PNG\r\n\x1a\n")
                details[filename] = dict(anchor=anchor, text=source["text"], bounds=source["boundsJson"])
            return details
        test("packaged OCR recovers wrapped evidence and highlighted regions in English PDF and French image", scan_evidence)

        def preview():
            response = search(host, "vibration courbe intake", answer="sources", documentType="pdf")
            for source in response["sources"]:
                anchor = source["hit"]["anchorId"]
                try:
                    image = host.api("GET", f"source/{anchor}/preview")
                    if image.startswith(b"\x89PNG\r\n\x1a\n"):
                        (out / "preview.png").write_bytes(image)
                        return {"anchor": anchor, "png_bytes": len(image), "hit": source["hit"]}
                except urllib.error.HTTPError:
                    continue
            raise AssertionError("No PDF preview returned")
        test("PDF page preview", preview)

        def notes():
            created = host.api("POST", "notes", {"title": "Compresseur NX-009", "body": "Vérifier l’embrayage à froid. Repère inédit.",
                               "author": "Windows QA", "language": "fr", "equipment": "NX-009", "tags": ["maintenance", "froid"]})
            assert search(host, "NX-009 inédit", answer="sources")["sources"]
            host.api("POST", "notes", {"id": created["id"], "title": created["title"], "body": "Nouveau tracé cobalt.",
                     "expectedVersion": created["version"], "language": "fr", "equipment": "NX-009", "tags": ["cobalt"]})
            revisions = host.api("GET", f"notes/{created['id']}/history")
            assert len(revisions) >= 2 and revisions[0]["version"] != revisions[1]["version"]
            assert search(host, "tracé cobalt", answer="sources")["sources"]
            host.api("DELETE", f"notes/{created['id']}")
            assert not search(host, "cobalt", answer="sources")["sources"]
            return {"versions": [row["version"] for row in revisions], "tag": created["tags"]}
        test("immediately searchable notes, revision history, editing, tags and deletion", notes)

        def snapshots():
            pub = out / "published sample"
            res = host.api("POST", "snapshot/create", {"path": str(pub)})
            backup = out / "restorable.sqlite"
            host.api("POST", "backup", {"path": str(backup)})
            assert backup.exists() and res["files"]
            with Host(release, out / "consumer path", out / "consumer.log") as destination:
                created = destination.api("POST", "notes", {"title":"Overlay QA","body":"Entry unique-glacier."})
                activated = destination.api("POST", "snapshot/activate", {"path": str(pub)})
                assert search(destination, "glacier", answer="sources")["sources"]
                result = search(destination, "nominal service pressure M-4501")
                assert not result["answer"]["abstained"]
                assert destination.api("POST", "snapshot/rollback")["rolledBack"]
                assert search(destination, "glacier", answer="sources")["sources"]
                destination.api("DELETE", f"notes/{created['id']}")
                destination.api("POST", "snapshot/activate", {"path": str(pub)})
                assert not search(destination, "glacier", answer="sources")["sources"]
            host.api("POST", "restore", {"path": str(backup)})
            return {"file_count": len(res["files"]), "index_version": activated["indexVersion"]}
        test("online backup/restore, stage/activate, relocated citations, rollback and local overlay", snapshots)

        has_embedding = host.api("GET", "health")["embeddings"]["installed"]
        if has_embedding:
            test("native C# vs Python encoder token IDs and same-artifact inference", lambda: parity(host))

            def vector():
                output = {}
                for mode in ("vector", "hybrid"):
                    result = search(host, "What is the pump workshop pressure at 20 Celsius?", mode, "summary")
                    assert result["effectiveMode"] == mode and result["sources"]
                    output[mode] = {"first": result["sources"][0]["hit"]["title"], "timing": result["timing"]}
                return output
            test("vector and hybrid production retrieval", vector)
        else:
            def fallback():
                result = search(host, "M-4501", "hybrid", "extractive")
                assert result["effectiveMode"] == "bm25" and result["sources"]
                return result["warning"]
            test("absent neural model falls back to BM25", fallback)

        def concurrency():
            data = {}
            for count in [1,2,4]:
                with concurrent.futures.ThreadPoolExecutor(count) as pool:
                    jobs = [pool.submit(search, host, "M-4501 pression bar", "hybrid", "summary") for _ in range(count * 8)]
                    timings = sorted(job.result()["timing"]["totalMs"] for job in jobs)
                    data[str(count)] = {"count":len(timings),"ms":timings}
            return data
        test("1/2/4 independent clients and warm search samples", concurrency)

        def generation():
            values = host.api("GET", "models")
            runs = []
            for model in values:
                ident = model["definition"]["id"]
                if model["definition"]["role"] != "generation" or model["status"] != "installed":
                    continue
                payload = {"query":"For M-4501, give the nominal service pressure and its water temperature.",
                           "mode":"bm25","answer":"generate","sourceLanguage":"en","generator":ident}
                raw = host.api("POST", "generate", payload)
                import json
                events = [json.loads(line) for line in raw.decode().splitlines()]
                assert any(event["type"] == "delta" for event in events), (ident,events)
                assert events[-1]["type"] == "complete"
                runs.append({"model":ident,"deltas":sum(event["type"]=="delta" for event in events),"terminal":events[-1]})
            assert len(runs) >= 3, runs
            return runs
        if host.api("GET", "health")["generation"]:
            test("three or more provisioned CPU generators stream through release API", generation)
        else:
            rows.append({"test":"generation on model-free app archive","status":"not run","detail":"See acceptance with model archive."})
    write(out / "acceptance.json", rows)
    return any(row["status"] == "fail" for row in rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--release", type=Path, default=ROOT / "artifacts" / "Technical Knowledge Base")
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--port", type=int, default=0)
    raise SystemExit(run(cli.parse_args()))
