"""Build demo, stage verified runtime assets, and write portable archives."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
STAMP = time.strftime("%Y%m%d-%H%M%S")
SERVER = "TechnicalKnowledgeBase.Server.exe"
DEFAULT_GENERATORS = ("qwen3-06b-q4", "qwen3-17b-q4", "qwen25-15b-q4", "smollm2-360m-q4")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def request(url, token, method, endpoint, payload=None, timeout=120):
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    req = urllib.request.Request(f"{url}/{endpoint}", body, method=method, headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json"
    })
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as response:
        data = response.read()
        return json.loads(data) if data and response.headers.get_content_type() == "application/json" else data


class Host:
    def __init__(self, release, kb, output, *arguments):
        self.release, self.kb, self.output, self.arguments = release.resolve(), kb.resolve(), output.resolve(), arguments
        self.token = secrets.token_hex()
        self.url = None

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tkb-host-")
        ready = Path(self.temp.name) / "endpoint"
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.log = self.output.open("wb")
        env = os.environ.copy()
        env["TKB_LOCAL_TOKEN"] = self.token
        env["PATH"] = str(Path(os.environ["SYSTEMROOT"]) / "System32")
        for name in ("DOTNET_ROOT", "PYTHONHOME", "PYTHONPATH", "TESSDATA_PREFIX"):
            env.pop(name, None)
        self.process = subprocess.Popen([
            str(self.release / "backend" / SERVER), "--root", str(self.kb),
            "--app-root", str(self.release), "--ready", str(ready),
            "--Logging:LogLevel:Default", "Warning", *self.arguments
        ], cwd=self.temp.name, env=env, stdout=self.log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW)
        deadline = time.monotonic() + 35
        while not ready.exists() and self.process.poll() is None and time.monotonic() < deadline:
            time.sleep(.05)
        if not ready.exists():
            self.__exit__()
            raise RuntimeError(f"Backend did not become ready. See {self.output}")
        self.url = ready.read_text().strip()
        return self

    def api(self, method, endpoint, payload=None, timeout=120):
        return request(self.url, self.token, method, endpoint, payload, timeout)

    def __exit__(self, *_):
        if self.process.poll() is None and self.url:
            try:
                self.api("POST", "shutdown", timeout=2)
                self.process.wait(timeout=7)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=7)
        self.log.close()
        self.temp.cleanup()


def make_catalog():
    data = read(ROOT / "experiments" / "generation-artifacts.json")
    e5 = data["production_embedding"]
    catalog = [{
        "id": e5["id"], "name": "Multilingual E5 small (ORT FP32)",
        "role": e5["role"], "languages": e5["language"], "license": e5["license"],
        "revision": e5["revision"], "architecture": "xlm-roberta",
        "files": [{"file": item["file"], "sha256": item["sha256"], "bytes": item["bytes"],
                   "url": f"https://huggingface.co/{e5['repo']}/resolve/{e5['revision']}/{item['remote']}"}
                  for item in e5["files"] if item["file"] in {"tokenizer.json", "model.onnx"}],
    }]
    for model in data["models"]:
        architecture = "qwen3" if model["id"].startswith("qwen3") else "chat"
        catalog.append({
            "id": model["id"], "name": f"{model['source'].split('/')[-1]} {model['quantization']}",
            "role": model["role"], "languages": model["language"], "license": model["license"],
            "revision": model["revision"], "architecture": architecture,
            "files": [{"file": model["file"], "sha256": model["sha256"], "bytes": model["bytes"],
                       "url": f"https://huggingface.co/{model['repo']}/resolve/{model['revision']}/{model['file']}"}],
        })
    granite = read(ROOT / "experiments" / "granite-production.json")
    catalog.insert(0, {
        "id": granite["id"], "name": "Granite 107M multilingual (ORT FP32)",
        "role": granite["role"], "languages": granite["language"], "license": granite["license"],
        "revision": granite["revision"], "architecture": "xlm-roberta-cls",
        "files": [{"file": item["file"], "sha256": item["sha256"], "bytes": item["bytes"],
                   "url": (f"https://huggingface.co/{granite['repo']}/resolve/{granite['revision']}/{item['remote']}"
                           if item["remote"] else None)}
                  for item in granite["files"] if item["file"] in {"tokenizer.json", "model.onnx"}],
    })
    return catalog


def install_models(catalog, release):
    cache = ROOT / "experiments" / "cache" / "models"
    granite_files = {item["file"]: ROOT / "experiments" / item["cache_path"]
                     for item in read(ROOT / "experiments" / "granite-production.json")["files"]}
    for model in catalog:
        if model["id"] not in (*DEFAULT_GENERATORS, "multilingual-e5-small", "granite-embedding-107m-multilingual"):
            continue
        target = release / "models" / model["id"]
        target.mkdir(parents=True, exist_ok=True)
        for item in model["files"]:
            path = target / item["file"]
            candidate = (granite_files[item["file"]] if model["architecture"] == "xlm-roberta-cls" else
                         cache / ("generation" if model["role"] == "generation" else model["id"]) / item["file"])
            if path.is_file() and path.stat().st_size == item["bytes"] and sha(path) == item["sha256"]:
                continue
            if not candidate.is_file() or candidate.stat().st_size != item["bytes"] or sha(candidate) != item["sha256"]:
                raise RuntimeError(f"Provision and verify {candidate} before building.")
            shutil.copy2(candidate, path)


def stage_runtime(release, ocr_path, vc_crt):
    shell = Path(os.environ["SYSTEMROOT"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    subprocess.run([str(shell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    str(ROOT / "scripts" / "Build-Desktop.ps1"), "-Destination",
                    str(release / "TechnicalKnowledgeBase.exe")], check=True)
    for path in (ROOT / "desktop").iterdir():
        if path.is_file() and path.name != "DesktopHost.cs":
            if path.suffix == ".ps1":
                (release / path.name).write_text(path.read_text(encoding="utf-8-sig"), encoding="utf-8-sig")
            else:
                shutil.copy2(path, release / path.name)
    llama_source = ROOT / "experiments" / "cache" / "llama"
    llama = release / "llama"
    llama.mkdir(exist_ok=True)
    for path in llama_source.iterdir():
        if path.name in {"llama-server.exe", "llama-server-impl.dll", "llama-common.dll", "llama.dll",
                          "mtmd.dll", "libomp.dll", "ggml.dll", "ggml-base.dll", "LICENSE-LLVM-OpenMP"} or path.name.startswith("ggml-cpu-"):
            shutil.copy2(path, llama / path.name)
    if vc_crt:
        for path in vc_crt.glob("*.dll"):
            for target in (llama, release / "backend"):
                shutil.copy2(path, target / path.name)
    if ocr_path:
        ocr = release / "ocr"
        data = ocr / "tessdata"
        data.mkdir(parents=True, exist_ok=True)
        for path in [*ocr_path.glob("*.dll"), ocr_path / "tesseract.exe"]:
            shutil.copy2(path, ocr / path.name)
        for language in ("eng", "fra", "osd"):
            shutil.copy2(ocr_path / "tessdata" / f"{language}.traineddata", data / f"{language}.traineddata")
        shutil.copy2(ocr_path / "doc" / "LICENSE", ocr / "LICENSE")
    stage_support_files(release)


def stage_support_files(release):
    for name in ("research.md", "quickstart.en.md", "quickstart.fr.md", "architecture.md", "third-party.md",
                 "acceptance.md", "storage.md", "storage-vector.md", "model-selection.md", "model-benchmarks.md", "corpus.md",
                 "recall-quality.md", "recall-protocol.md"):
        path = ROOT / "docs" / name
        if path.is_file():
            (release / "docs").mkdir(exist_ok=True)
            shutil.copy2(path, release / "docs" / name)
    report = ROOT / "artifacts" / "report.html"
    if report.is_file():
        shutil.copy2(report, release / "report.html")
    comparison = ROOT / "docs" / "model-comparison.html"
    if comparison.is_file():
        shutil.copy2(comparison, release / "model-comparison.html")
    recall = ROOT / "recall-eval"
    if (recall / "results" / "fresh-vs-old-default.json").is_file():
        evidence = release / "recall-eval"
        shutil.copytree(recall / "results", evidence / "results", dirs_exist_ok=True)
        shutil.copy2(recall / "profile.json", evidence / "profile.json")
        (evidence / "fresh").mkdir(exist_ok=True)
        for name in ("README.md", "sources.json", "labels.jsonl", "freeze.json"):
            shutil.copy2(recall / "fresh" / name, evidence / "fresh" / name)
        rankings = Path("experiments/results/recall-ranking-dev.json")
        (release / rankings.parent).mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rankings, release / rankings)
    (release / "config").mkdir(exist_ok=True)
    shutil.copy2(ROOT / "config" / "lan.example.json", release / "config" / "lan.example.json")
    for path in [*(ROOT / "docs" / "licenses").glob("*"), *(ROOT / "docs" / "model-licenses").glob("*")]:
        if not path.is_file():
            continue
        (release / "licenses").mkdir(exist_ok=True)
        shutil.copy2(path, release / "licenses" / path.name)


def demo(release):
    inventory = read(ROOT / "corpus" / "demo-manifest.json")
    sources = ROOT / "corpus" / "synthetic"
    for item in inventory["sources"]:
        if sha(sources / item["path"]) != item["sha256"]:
            raise RuntimeError(f"Demo source mismatch: {item['path']}")
    with tempfile.TemporaryDirectory(prefix="TKB-demo-") as temporary:
        work = Path(temporary)
        output = ROOT / "artifacts" / "logs" / f"demo-{STAMP}.log"
        seed = work / "seed"
        with Host(release, seed, output) as host:
            job = host.api("POST", "import", {"paths": [str(sources / item["path"]) for item in inventory["sources"]]})
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                job = host.api("GET", f"jobs/{job['id']}")
                if job["status"] in {"completed", "failed", "cancelled"}:
                    break
                time.sleep(.2)
            if job["status"] != "completed" or len(job["files"]) != len(inventory["sources"]):
                raise RuntimeError(f"Demo import failed: {job}")
            health = host.api("GET", "health")
            if health["embeddings"]["installed"]:
                while time.monotonic() < deadline:
                    health = host.api("GET", "health")
                    info = health["embeddings"]
                    if (not info.get("pending") and info["required"] > 0 and info["indexed"] == info["required"]) or info["error"]:
                        break
                    time.sleep(.3)
                info = health["embeddings"]
                if info["error"] or info.get("pending") or info["required"] == 0 or info["indexed"] != info["required"]:
                    raise RuntimeError(f"Demo vector indexing did not finish: {info}")
            result = host.api("POST", "search", {"query": "nominal service pressure M-4501", "mode": "bm25", "answer": "facts"})
            if not result["sources"] or result["answer"]["abstained"]:
                raise RuntimeError(f"Demo answer did not resolve: {result}")
            if health["ocr"]:
                scan = host.api("POST", "search", {"query": "E056 check valve seat", "mode": "bm25", "answer": "sources"})
                if not any("check valve seat" in row["hit"]["text"] and row["hit"]["page"] == 1 for row in scan["sources"]):
                    raise RuntimeError("The packaged demo lost its scanned troubleshooting passage.")
            staged_demo = work / "portable-demo"
            staged_demo.mkdir()
            host.api("POST", "backup", {"path": str(staged_demo / "knowledge.sqlite")})
            write(ROOT / "artifacts" / "logs" / f"demo-{STAMP}.json", {"import": job, "health": health, "result": result})
        shutil.copytree(seed / "objects", staged_demo / "objects")
        current = release / "demo"
        if current.resolve().parent != release.resolve() or current.is_symlink() or current.is_junction():
            raise ValueError("The generated demo must be a directory inside the release.")
        if current.exists():
            shutil.rmtree(current)
        shutil.copytree(staged_demo, current)


def package(release, prefix, models_only=False):
    destination = ROOT / "artifacts" / f"{prefix}.zip"
    entries = []
    for path in sorted(release.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(release)
        model = relative.parts[0] == "models"
        if model != models_only and not (models_only and relative.parts[0] in {"model-catalog.json", "licenses"}):
            continue
        entries.append((path, relative))
    temporary = destination.with_suffix(".part")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for path, relative in entries:
            archive.write(path, relative.as_posix())
        archive.writestr("SHA256SUMS.txt", "".join(f"{sha(path)}  {relative.as_posix()}\n" for path, relative in entries))
    temporary.replace(destination)
    print(f"{destination}  {sha(destination)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, default=ROOT / "artifacts" / "Technical Knowledge Base")
    parser.add_argument("--ocr", type=Path)
    parser.add_argument("--vc-crt", type=Path)
    parser.add_argument("--provisioned", action="store_true")
    parser.add_argument("--archive", action="store_true")
    parser.add_argument("--model-archive", action="store_true")
    parser.add_argument("--archive-only", action="store_true", help="Archive an existing staged and tested release.")
    parser.add_argument("--reuse-demo", action="store_true")
    args = parser.parse_args()
    release = args.release.resolve()
    if not (release / "backend" / SERVER).is_file():
        parser.error("Publish the self-contained backend before staging.")
    if not args.archive_only:
        stage_runtime(release, args.ocr, args.vc_crt)
        catalog = make_catalog()
        write(release / "model-catalog.json", catalog)
        if args.provisioned:
            install_models(catalog, release)
        if not args.reuse_demo:
            demo(release)
    if args.archive:
        package(release, "TechnicalKnowledgeBase-win-x64")
    if args.model_archive:
        package(release, "TechnicalKnowledgeBase-models-win-x64", models_only=True)


if __name__ == "__main__":
    main()
