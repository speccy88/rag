from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import perf_counter_ns

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from provision import ROOT, sha256
from provision_encoders import E5, local_path, repository_path

GRANITE = "ibm-granite/granite-embedding-107m-multilingual"

PROBES = (
    ("query", "Quel est le réglage à froid de l’ACS880 ?"),
    ("passage", "Équipement M-4501 : l’huile s’épaissit à −12,5 °C ; 6,4 kPa."),
    ("passage", "Unit F0001, 1 234,50 µm, 2 × 40 N·m, M-450I, M-4501."),
    ("query", "a\u0301 déjà température 0/O 1/I"),
    ("passage", "  pression\tmaximale\nM-4501, 95 °C\r\n"),
)


def one(tokenizer, session, kind, text, repo):
    start = perf_counter_ns()
    encoding = tokenizer.encode(f"{kind}: {text}" if repo == E5 else text)
    after_tokenizer = perf_counter_ns()
    attention = np.array([encoding.attention_mask], dtype=np.int64)
    inputs = {
        "input_ids": np.array([encoding.ids], dtype=np.int64),
        "attention_mask": attention,
        "token_type_ids": np.array([encoding.type_ids], dtype=np.int64),
    }
    token_embeddings = session.run(None, {item.name: inputs[item.name] for item in session.get_inputs()})[0]
    after_inference = perf_counter_ns()
    pooled = ((token_embeddings * attention[:, :, None]).sum(axis=1) / attention.sum(axis=1)[:, None]
              if repo == E5 else token_embeddings[:, 0, :])
    normalized = (pooled / np.linalg.norm(pooled, axis=1)[:, None])[0]
    return {
        "role": kind, "text": text, "token_ids": encoding.ids, "attention_mask": encoding.attention_mask,
        "tokenizer_ms": (after_tokenizer - start) / 1e6,
        "model_ms": (after_inference - after_tokenizer) / 1e6, "embedding": normalized.tolist(),
    }


def main(args):
    path = repository_path(args.repo)
    tokenizer_file = path / "tokenizer.json"
    onnx_file = local_path(args.repo, "onnx/model.onnx")
    tokenizer = Tokenizer.from_file(str(tokenizer_file))
    options = ort.SessionOptions()
    options.intra_op_num_threads = args.threads
    options.inter_op_num_threads = 1
    start = perf_counter_ns()
    session = ort.InferenceSession(str(onnx_file), sess_options=options, providers=["CPUExecutionProvider"])
    load_ms = (perf_counter_ns() - start) / 1e6
    one(tokenizer, session, *PROBES[0], args.repo)
    result = {
        "model_sha256": sha256(onnx_file), "tokenizer_sha256": sha256(tokenizer_file),
        "load_ms": load_ms, "threads": args.threads, "provider": session.get_providers(),
        "inputs": [{"name": value.name, "type": value.type, "shape": value.shape} for value in session.get_inputs()],
        "outputs": [{"name": value.name, "type": value.type, "shape": value.shape} for value in session.get_outputs()],
        "cases": [one(tokenizer, session, kind, text, args.repo) for kind, text in PROBES],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--repo", choices=(E5, GRANITE), default=E5)
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "e5-parity.json")
    main(parser.parse_args())

