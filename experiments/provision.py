from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess
import time
import zipfile

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "cache"


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download(url: str, target: Path, expected_hash: str, expected_size: int) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.stat().st_size == expected_size and sha256(target) == expected_hash:
            return target
        raise ValueError(f"Existing file failed integrity verification: {target}")
    partial = target.with_suffix(target.suffix + ".partial")
    if partial.exists() and partial.stat().st_size > expected_size:
        raise ValueError(f"Partial file exceeds expected size: {partial}")
    # Renew the CDN signature from the pinned resolve URL when resuming.
    if not partial.exists() or partial.stat().st_size != expected_size:
        command = [
            "curl.exe", "--fail", "--silent", "--show-error", "--location",
            "--retry", "2", "--connect-timeout", "15", "--max-time", "240",
            "--continue-at", "-", "--output", str(partial), url,
        ]
        print(json.dumps({"event": "download", "command": command}), flush=True)
        subprocess.run(command, check=True, timeout=320)
    if partial.stat().st_size != expected_size or sha256(partial) != expected_hash:
        raise ValueError(f"Partial file failed integrity verification: {partial}")
    partial.replace(target)
    return target


def provision(args: argparse.Namespace) -> int:
    manifest = json.loads((ROOT / "generation-artifacts.json").read_text(encoding="utf-8"))
    jobs = []
    if args.target in {"all", "core", "llama"}:
        llama = manifest["llama"]
        jobs.append(("llama", llama["url"], CACHE / llama["file"], llama))
    if args.target in {"all", "core", "embedding"}:
        embedding = manifest["production_embedding"]
        for item in embedding["files"]:
            url = f"https://huggingface.co/{embedding['repo']}/resolve/{embedding['revision']}/{item['remote']}"
            jobs.append((embedding["id"], url, CACHE / "models" / embedding["id"] / item["file"], item))
    if args.target in {"all", "core", "generation", "q8"}:
        for model in manifest["models"]:
            if args.target == "q8" and model["quantization"] != "Q8_0":
                continue
            if args.target in {"core", "generation"} and model["quantization"] != "Q4_K_M":
                continue
            url = f"https://huggingface.co/{model['repo']}/resolve/{model['revision']}/{model['file']}"
            jobs.append((model["id"], url, CACHE / "models" / "generation" / model["file"], model))
    failures = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        submitted = {
            pool.submit(download, url, path, item["sha256"], item["bytes"]): name
            for name, url, path, item in jobs
        }
        for future in concurrent.futures.as_completed(submitted):
            name = submitted[future]
            try:
                path = future.result()
                if name == "llama":
                    with zipfile.ZipFile(path) as archive:
                        archive.extractall(CACHE / "llama")
                print(json.dumps({"event": "verified", "id": name, "path": str(path)}), flush=True)
            except Exception as exc:
                failures += 1
                print(json.dumps({"event": "failure", "id": name, "error": str(exc)}), flush=True)
    return failures > 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=("all", "core", "llama", "embedding", "generation", "q8"))
    parser.add_argument("--workers", type=int, default=3, choices=(1, 2, 3, 4))
    raise SystemExit(provision(parser.parse_args()))
