from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import subprocess
from urllib.parse import quote

from provision import CACHE, ROOT, download

STATIC = "minishlab/potion-multilingual-128M"
STATIC_ONNX = "minishlab/potion-multilingual-128m-onnx"
GENAI = "gianlucamazza/SmolLM2-360M-Instruct-ort-genai-int4-cpu"
RESTRICTED = {"cmarkea/distilcamembert-base-qa", "LiquidAI/LFM2.5-1.2B-Instruct"}
E5 = "intfloat/multilingual-e5-small"


def repository_path(repo):
    if repo == E5:
        return CACHE / "models" / "multilingual-e5-small"
    return CACHE / "encoders" / repo.replace("/", "--")


def local_path(repo, name):
    if repo == E5 and name == "onnx/model.onnx":
        return repository_path(repo) / "model.onnx"
    return repository_path(repo) / name


def load_models():
    return json.loads((ROOT / "encoder-artifacts.json").read_text(encoding="utf-8"))


def required_files(model):
    name = model["repo"]
    common = {"config.json", "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json"}
    match model["role"]:
        case "genai":
            return common | {"genai_config.json", "model.onnx", "model.onnx.data", "chat_template.jinja"}
        case _ if name == STATIC_ONNX:
            return common | {"model.onnx"}
        case _ if name == STATIC:
            return common | {"model.safetensors"}
        case _:
            return common | {
                "model.safetensors", "vocab.txt", "vocab.json", "merges.txt", "sentencepiece.bpe.model",
                "sentence_bert_config.json", "1_Pooling/config.json", "onnx/model.onnx", "onnx/model_quint8_avx2.onnx",
            }


def git_blob_id(path: Path):
    digest = hashlib.sha1()
    digest.update(f"blob {path.stat().st_size}\0".encode("ascii"))
    with path.open("rb") as stream:
        while chunk := stream.read(1048576):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(model, item):
    url = f"https://huggingface.co/{model['repo']}/resolve/{model['revision']}/{quote(item['name'])}"
    destination = local_path(model["repo"], item["name"])
    if item["sha256"]:
        result = download(url, destination, item["sha256"], item["bytes"])
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.is_file():
            temporary = destination.with_suffix(destination.suffix + ".partial")
            subprocess.run(["curl.exe", "-fsSL", "--retry", "2", "--max-time", "80", "--output", str(temporary), url], check=True, timeout=160)
            if temporary.stat().st_size != item["bytes"] or git_blob_id(temporary) != item["blobId"]:
                raise ValueError(f"Git blob verification failed: {temporary}")
            temporary.replace(destination)
        if destination.stat().st_size != item["bytes"] or git_blob_id(destination) != item["blobId"]:
            raise ValueError(f"Git blob verification failed: {destination}")
        result = destination
    return str(result.relative_to(ROOT))


def main(args):
    models = [model for model in load_models() if model["repo"] not in RESTRICTED and (not args.models or model["repo"] in args.models)]
    jobs = [
        (model, item) for model in models for item in model["files"]
        if item["name"] in required_files(model)
    ]
    jobs.sort(key=lambda pair: (pair[1]["bytes"] > 5_000_000, pair[0]["role"] != "genai",
                                pair[0]["repo"] != E5, pair[1]["bytes"]))
    failures = 0
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(fetch, model, item): (model, item) for model, item in jobs}
        for future in as_completed(futures):
            model, item = futures[future]
            row = {"model":model["repo"], "revision":model["revision"], "file":item["name"]}
            try:
                row["path"] = future.result()
                row["event"] = "verified"
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {exc}"
                row["event"] = "failed"
                failures += 1
            print(json.dumps(row), flush=True)
    return bool(failures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="*")
    parser.add_argument("--workers", type=int, choices=(2, 3, 4, 5, 6), default=4)
    raise SystemExit(main(parser.parse_args()))
