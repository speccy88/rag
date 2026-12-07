from __future__ import annotations

import argparse
import gc
import hashlib
import inspect
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
from time import perf_counter_ns
import traceback

import numpy as np
import onnx
import onnxruntime as ort
import psutil
import torch
from tokenizers import Tokenizer
from transformers import AutoModel, AutoModelForQuestionAnswering, AutoModelForSequenceClassification, AutoTokenizer

from provision import CACHE, ROOT, sha256
from provision_encoders import E5, RESTRICTED, STATIC, STATIC_ONNX, load_models, local_path, repository_path

FIXTURES = json.loads((ROOT / "generation-fixtures.json").read_text(encoding="utf-8"))
QA_EXTRA = (
    {"id": "qa-fr-null", "question": "Quel est le couple de serrage du relais K-121 ?", "language": "fr", "group": "fr_fr",
     "evidence": "Le relais K-121 doit être inspecté tous les six mois. La limite imposée est de −12,5 °C.",
     "required_patterns": [], "answerable": False},
    {"id": "qa-window", "question": "What setting applies to actuator A-157?", "language": "en", "group": "en_en",
     "evidence": ("The enclosure is inspected monthly and the fluid is checked daily. " * 115) + "Actuator A-157 has a certified current setting of 3.8 A.",
     "required_patterns": [r"3[.,]8\s*A"], "answerable": True},
)
FROZEN_PASSAGES = list(dict.fromkeys([
    snippet.lstrip() for fixture in FIXTURES for snippet in re.split(r"\[S\d+\]", fixture["evidence"]) if snippet.strip()
] + [
    "Pump M-4501 is specified for water near ambient temperature only.",
    "Pompe M-450I, circuit de refroidissement à 39 °C.",
    "Le moteur P-721 est vérifié toutes les semaines.",
    "K-122 relay trips at 15 °C and tolerates 40 °C.",
    "La vanne V-124 est réglée à 20,1 kPa.",
    "Z-13 control wiring was replaced under revision C.",
    "Inspect compressor CX-874 belt wear every three months."
]))
LEADING_OPENVINO = {E5, "cross-encoder/ms-marco-MiniLM-L2-v2", "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"}


def log(write, **entry):
    write.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")
    write.flush()
    if entry["event"] in {"failed", "startup", "parity", "corpus_summary"}:
        print({key: value for key, value in entry.items() if key != "traceback"}, flush=True)


def elapsed(start):
    return (perf_counter_ns() - start) / 1e6


def mem():
    value = psutil.Process().memory_info()
    return {"rss_bytes": value.rss, "peak_working_set_bytes": value.peak_wset, "private_bytes": value.private}


def norm(matrix):
    return matrix / np.maximum(np.linalg.norm(matrix, axis=1)[:, None], 1e-12)


def contract(repo, role, folder, tokenizer):
    if repo in {STATIC, STATIC_ONNX}:
        return {"limit": 512, "pooling": "static", "prefixes": False}
    sb_config = folder / "sentence_bert_config.json"
    pool_config = folder / "1_Pooling" / "config.json"
    maximum = min(int(tokenizer.model_max_length), 512)
    if sb_config.exists():
        maximum = min(maximum, json.loads(sb_config.read_text())["max_seq_length"])
    pooling = None
    if role == "embedding":
        pool = json.loads(pool_config.read_text())
        pooling = "cls" if pool.get("pooling_mode_cls_token") else "mean"
        assert pooling == "cls" or pool.get("pooling_mode_mean_tokens")
    return {"limit": maximum, "pooling": pooling, "prefixes": repo.startswith("intfloat/multilingual-e5")}


class TransformerBackend:
    def __init__(self, repo, role, folder, kind, threads, tokenizer):
        self.repo = repo
        self.kind = kind
        self.role = role
        self.folder = folder
        self.options = None
        self.torch_model = None
        self.artifact = folder / "model.safetensors"
        self.provider = "PyTorch CPU FP32"
        self.export = {}
        if kind == "pytorch-fp32":
            model_type = {"embedding": AutoModel, "qa": AutoModelForQuestionAnswering,
                          "reranking": AutoModelForSequenceClassification}[role]
            self.torch_model = model_type.from_pretrained(
                str(folder), local_files_only=True, trust_remote_code=False, dtype=torch.float32,
                attn_implementation="eager",
            ).cpu().eval()
            supported = inspect.signature(self.torch_model.forward).parameters
            self.names = [name for name in ("input_ids", "attention_mask", "token_type_ids") if name in supported and name in tokenizer.model_input_names]
            self.opsets = []
            return
        self.artifact = local_path(repo, "onnx/model.onnx")
        if not self.artifact.exists():
            raise FileNotFoundError(f"Missing ONNX artifact {self.artifact}")
        if kind == "onnx-int8":
            released = local_path(repo, "onnx/model_quint8_avx2.onnx")
            if released.exists():
                self.artifact = released
                self.export["quantization"] = "Published U8U8 AVX2"
            else:
                from onnxruntime.quantization import QuantType, quantize_dynamic
                target = folder / "onnx" / "u8u8-matmul.onnx"
                target.parent.mkdir(parents=True, exist_ok=True)
                self.export["quantization"] = "Dynamic per-tensor U8U8, MatMul/Gemm constant weights"
                if not target.exists():
                    temporary = target.with_name("u8u8-matmul.partial.onnx")
                    quantize_dynamic(str(self.artifact), str(temporary), weight_type=QuantType.QUInt8,
                                     per_channel=False, reduce_range=False, op_types_to_quantize=["MatMul", "Gemm"])
                    temporary.replace(target)
                self.artifact = target
        proto = onnx.load(str(self.artifact), load_external_data=False)
        self.opsets = [{"domain": opset.domain, "version": opset.version} for opset in proto.opset_import]
        if kind == "onnx-int8":
            self.export["qops"] = sum(node.op_type in {"MatMulInteger", "QLinearMatMul", "DynamicQuantizeLinear"} for node in proto.graph.node)
            if self.export["qops"] == 0:
                raise RuntimeError("INT8 artifact contains no recognized quantized matrix operations")
        del proto
        if kind == "openvino-fp32":
            import openvino as ov
            compiled = ov.Core().compile_model(str(self.artifact), "CPU", {
                "INFERENCE_NUM_THREADS": str(threads), "NUM_STREAMS": "1", "INFERENCE_PRECISION_HINT": "f32",
            })
            self.options = compiled
            self.names = [item.get_any_name() for item in compiled.inputs]
            self.provider = f"OpenVINO {ov.__version__} {compiled.get_property('EXECUTION_DEVICES')}"
        else:
            options = ort.SessionOptions()
            options.intra_op_num_threads = threads
            options.inter_op_num_threads = 1
            self.options = ort.InferenceSession(str(self.artifact), options, providers=["CPUExecutionProvider"])
            self.names = [item.name for item in self.options.get_inputs()]
            self.provider = self.options.get_providers()
    
    def __call__(self, encoding):
        inputs = {key: np.asarray(encoding[key], dtype=np.int64) for key in self.names if key in encoding}
        if "token_type_ids" in self.names and "token_type_ids" not in inputs:
            inputs["token_type_ids"] = np.zeros_like(inputs["input_ids"])
        if self.torch_model:
            if self.torch_model.training:
                raise RuntimeError("PyTorch reference must stay in evaluation mode")
            with torch.inference_mode():
                result = self.torch_model(**{key: torch.from_numpy(value) for key, value in inputs.items()}, return_dict=True)
            if self.role == "qa":
                return np.stack((result.start_logits.numpy(), result.end_logits.numpy()))
            value = result.last_hidden_state if self.role == "embedding" else result.logits
            return value.numpy()
        if self.kind.startswith("onnx-"):
            outputs = self.options.run(None, inputs)
        else:
            outputs = list(self.options(inputs).values())
        return np.stack(outputs) if self.role == "qa" else outputs[0]


def export_onnx(reference, tokenizer):
    target = local_path(reference.repo, "onnx/model.onnx")
    if target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    names = reference.names
    role = reference.role

    class Wrapper(torch.nn.Module):
        def __init__(self, model):
            super().__init__()
            self.model = model

        def forward(self, *arguments):
            output = self.model(**dict(zip(names, arguments)), return_dict=True)
            if role == "qa":
                return output.start_logits, output.end_logits
            return output.last_hidden_state if role == "embedding" else output.logits

    outputs = {"embedding": ["last_hidden_state"], "reranking": ["logits"], "qa": ["start_logits", "end_logits"]}[role]
    probe = tokenizer(["Test ACS880; essai à 25 °C"], return_tensors="pt")
    axes = {name: {0: "batch", 1: "sequence"} for name in names}
    axes.update({name: ({0: "batch"} if role == "reranking" else {0: "batch", 1: "sequence"}) for name in outputs})
    temporary = target.with_name("model.partial.onnx")
    wrapper = Wrapper(reference.torch_model).eval()
    torch.onnx.export(wrapper, tuple(probe[name] for name in names), str(temporary),
                      input_names=names, output_names=outputs, dynamic_axes=axes, opset_version=17,
                      dynamo=False)
    temporary.replace(target)


class Embedding:
    def __init__(self, repo, method, tokenizer, backend, spec):
        self.tokenizer = tokenizer
        self.backend = backend
        self.spec = spec
        self.repo = repo
        self.method = method

    def prepare(self, text, role):
        return f"{role}: {text}" if self.spec["prefixes"] else text

    def windows(self, text, role):
        prepared = self.prepare(text, role)
        full = self.tokenizer(prepared, add_special_tokens=True, return_offsets_mapping=True, verbose=False)
        if len(full["input_ids"]) <= self.spec["limit"]:
            return [prepared]
        prefix = len(prepared) - len(text)
        offsets = [(max(0, low - prefix), high - prefix) for low, high in full["offset_mapping"] if high > prefix]
        usable = max(16, self.spec["limit"] - 12)
        result = []
        cursor = 0
        while cursor < len(offsets):
            end = min(cursor + usable, len(offsets))
            candidate = self.prepare(text[offsets[cursor][0]:offsets[end - 1][1]], role)
            while len(self.tokenizer(candidate, verbose=False)["input_ids"]) > self.spec["limit"] and end > cursor + 1:
                end -= 1
                candidate = self.prepare(text[offsets[cursor][0]:offsets[end - 1][1]], role)
            result.append(candidate)
            if end == len(offsets):
                break
            cursor = max(cursor + 1, end - 24)
        return result

    def run(self, texts):
        begin = perf_counter_ns()
        encoded = self.tokenizer(texts, padding=True, return_tensors="np", verbose=False)
        if encoded["input_ids"].shape[1] > self.spec["limit"]:
            raise ValueError("Unwindowed text exceeds model contract")
        tokenizer_ms = elapsed(begin)
        begin = perf_counter_ns()
        output = self.backend(encoded)
        if self.spec["pooling"] == "cls":
            output = output[:, 0, :]
        elif self.spec["pooling"] == "mean":
            attention = encoded["attention_mask"]
            output = (output * attention[:, :, None]).sum(axis=1) / attention.sum(axis=1)[:, None]
        return norm(output).astype(np.float32), tokenizer_ms, elapsed(begin), encoded


class StaticOnnxTokenizer:
    """Loads the published Rust tokenizer JSON without its Transformers 5 wrapper."""

    def __init__(self, location):
        self.tokenizer = Tokenizer.from_file(str(location / "tokenizer.json"))

    def __call__(self, values, padding=False, add_special_tokens=True, return_offsets_mapping=False, **kwargs):
        self.tokenizer.no_padding()
        if isinstance(values, str):
            encoding = self.tokenizer.encode(values, add_special_tokens=add_special_tokens)
            return {"input_ids":encoding.ids, "offset_mapping":encoding.offsets}
        if padding:
            self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("[PAD]"), pad_token="[PAD]")
        result = self.tokenizer.encode_batch(values, add_special_tokens=add_special_tokens)
        return {
            "input_ids":np.asarray([item.ids for item in result], dtype=np.int64),
            "attention_mask":np.asarray([item.attention_mask for item in result], dtype=np.int64),
        }


def make_static(model, backend, args):
    repo = model["repo"]
    location = repository_path(repo)
    if repo == STATIC:
        from model2vec import StaticModel
        static = StaticModel.from_pretrained(str(location))
        tokenizer = AutoTokenizer.from_pretrained(str(location), local_files_only=True, trust_remote_code=False)
        def encode(tokens):
            # Native tokenizer equivalence is checked by comparing complete outputs to the official export.
            raise RuntimeError("Static backend consumes text directly")
        adapter = Embedding(repo, backend, tokenizer, encode, contract(repo, model["role"], location, tokenizer))
        original_run = adapter.run
        def run(texts):
            start = perf_counter_ns()
            result = np.asarray(static.encode(texts, max_length=None, use_multiprocessing=False))
            latency = elapsed(start)
            encoded = tokenizer(texts, padding=True, return_tensors="np")
            return norm(result).astype(np.float32), None, latency, encoded
        adapter.run = run
        return adapter, location / "model.safetensors", "Model2Vec native CPU", []
    tokenizer = StaticOnnxTokenizer(location)
    options = ort.SessionOptions()
    options.intra_op_num_threads = args.threads
    options.inter_op_num_threads = 1
    artifact = location / "model.onnx"
    session = ort.InferenceSession(str(artifact), options, providers=["CPUExecutionProvider"])
    names = [item.name for item in session.get_inputs()]
    def encode(tokens):
        return session.run(None, {name: tokens[name].astype(np.int64) for name in names})[0]
    proto = onnx.load(str(artifact), load_external_data=False)
    opsets = [{"domain": item.domain, "version": item.version} for item in proto.opset_import]
    return Embedding(repo, backend, tokenizer, encode, contract(repo, model["role"], location, tokenizer)), artifact, session.get_providers(), opsets


def qa_span(backend, tokenizer, fixture, maximum):
    evidence_text = fixture["evidence"]
    start = perf_counter_ns()
    enc = tokenizer(fixture["question"], evidence_text, padding=True, truncation="only_second",
                    max_length=maximum, stride=96, return_overflowing_tokens=True,
                    return_offsets_mapping=True, return_tensors="np")
    token_ms = elapsed(start)
    start = perf_counter_ns()
    starts, ends = backend(enc)
    model_ms = elapsed(start)
    spans = {}
    nulls = []
    for window in range(len(starts)):
        ids = list(enc["input_ids"][window])
        null = ids.index(tokenizer.cls_token_id)
        nulls.append(float(starts[window][null] + ends[window][null]))
        positions = [i for i, kind in enumerate(enc.sequence_ids(window))
                     if kind == 1 and enc["offset_mapping"][window][i][1] > enc["offset_mapping"][window][i][0]]
        for i in positions:
            for j in range(i, min(i + 20, positions[-1] + 1)):
                begin, end = enc["offset_mapping"][window][[i, j]][[0, 1], [0, 1]]
                score = float(starts[window][i] + ends[window][j])
                span = (int(begin), int(end))
                spans[span] = max(score, spans.get(span, -1e12))
    best = max(spans, key=spans.get)
    value = evidence_text[slice(*best)]
    return {"span":value, "offset":best, "window_count":len(starts), "null_margin":max(spans.values()) - min(nulls),
            "tokenizer_ms":token_ms, "model_ms":model_ms, "answerable":fixture["answerable"],
            "token_ids":enc["input_ids"].tolist(), "attention_masks":enc["attention_mask"].tolist(),
            "required_assertions": [bool(re.search(pattern, value, re.IGNORECASE)) for pattern in fixture["required_patterns"]]}


def rerank(backend, tokenizer, fixture, limit):
    start = perf_counter_ns()
    encoded = tokenizer([fixture["question"]] * len(FROZEN_PASSAGES), FROZEN_PASSAGES, padding=True,
                        truncation="only_second", max_length=limit, return_tensors="np")
    token_ms = elapsed(start)
    start = perf_counter_ns()
    scores = backend(encoded).reshape(-1)
    model_ms = elapsed(start)
    truth = [i for i, text in enumerate(FROZEN_PASSAGES) if text.strip() in fixture["evidence"]]
    ranking = np.argsort(-scores, kind="stable").tolist()
    return {"tokenizer_ms":token_ms, "model_ms":model_ms, "scores":scores.tolist(), "ranking":ranking,
            "truth_context":truth, "baseline_order":list(range(len(scores))),
            "token_ids":encoded["input_ids"][0].tolist(), "attention_mask":encoded["attention_mask"][0].tolist()}


def corpus_experiment(write, adapter, args, base):
    if not args.passages or not args.labels or not args.passages.is_file():
        return
    passages = [json.loads(row) for row in args.passages.read_text(encoding="utf-8-sig").splitlines() if row.strip()]
    labels = [json.loads(row) for row in args.labels.read_text(encoding="utf-8-sig").splitlines() if row.strip()]
    labels = [label for label in labels if (args.split == "all" or label["split"] == args.split) and
              (args.origin == "all" or label["origin"] == args.origin)]
    if args.origin == "synthetic":
        public_names = {item.name.casefold() for item in (args.labels.parent / "public").glob("*.pdf")}
        passages = [item for item in passages if item["path"].casefold() not in public_names]
    start = perf_counter_ns()
    index_metadata = {
        "implementation": "fixed-overlap-source-offsets-v1",
        "extraction_sha256": sha256(args.passages),
        "tokenizer_sha256": sha256(repository_path(adapter.repo) / "tokenizer.json"),
        "artifact_sha256": base["artifact_sha256"],
        "preprocessing": adapter.spec, "origin": args.origin,
        "passage_id_list": [item["id"] for item in passages],
    }
    fingerprint = hashlib.sha256(json.dumps(index_metadata, sort_keys=True).encode("utf-8")).hexdigest()
    index_file = CACHE / "embedding-indexes" / f"{fingerprint}.npz"
    reused = args.reuse_index and index_file.is_file()
    if reused:
        with np.load(index_file, allow_pickle=False) as snapshot:
            dense, numpy_indexes = snapshot["values"], snapshot["anchors"]
    else:
        windows = [(idx, window) for idx, item in enumerate(passages) for window in adapter.windows(item["text"], "passage")]
        windows.sort(key=lambda item: len(item[1]))
        numpy_chunks = []
        for offset in range(0, len(windows), 12):
            numpy_chunks.append(adapter.run([text for _, text in windows[offset:offset + 12]])[0])
            if offset and offset % 1200 == 0:
                log(write, event="corpus_index_progress", completed=offset, windows=len(windows), elapsed_ms=elapsed(start), **base)
        dense = np.concatenate(numpy_chunks)
        numpy_indexes = np.asarray([idx for idx, _ in windows])
        if args.reuse_index:
            index_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = index_file.with_name(f"{fingerprint}-{os.getpid()}.partial.npz")
            np.savez(temporary, values=dense, anchors=numpy_indexes)
            temporary.replace(index_file)
    log(write, event="corpus_index", windows=len(numpy_indexes), passages=len(passages), elapsed_ms=elapsed(start),
        fingerprint=fingerprint, reused_index=reused,
        origin_scope=args.origin, **base, **mem())
    with sqlite3.connect(":memory:") as db:
        db.execute("create virtual table passages using fts5(title, text, tokenize='unicode61 remove_diacritics 2')")
        db.executemany("insert into passages(rowid,title,text) values(?,?,?)", [
            (idx+1,item["path"]+" "+(item.get("section") or ""),item["text"]) for idx,item in enumerate(passages)
        ])
        for label in labels:
            truth = label["required_evidence"]
            expected_available = [any(evidence_match(item, gold) for item in passages) for gold in truth]
            query = adapter.windows(label["question"], "query")
            if len(query) != 1:
                raise ValueError("Unexpected multi-window query in labelled corpus")
            vector, token_ms, model_ms, _ = adapter.run(query)
            started = perf_counter_ns()
            result = np.full(len(passages), -np.inf, dtype=np.float32)
            np.maximum.at(result, numpy_indexes, np.einsum("ij,j->i", dense, vector[0]))
            exact_ms = elapsed(started)
            started = perf_counter_ns()
            words = list(dict.fromkeys(re.findall(r"[^\W_]+", label["question"].casefold(), flags=re.UNICODE)))
            fts_query = " OR ".join(f'"{word}"' for word in words)
            lexical_hits = db.execute("select rowid - 1 from passages where passages match ? order by bm25(passages,1.8,1.0)", (fts_query,)).fetchall() if fts_query else []
            lexical_ms = elapsed(started)
            for scope in ("all", "label_filters"):
                eligible = np.asarray([is_eligible(item, label, scope) for item in passages])
                vector_order = [int(idx) for idx in np.argsort(-result, kind="stable") if eligible[idx]][:60]
                lexical_order = [idx for idx, in lexical_hits if eligible[idx]][:60]
                started = perf_counter_ns()
                fusion = {}
                for order in (vector_order, lexical_order):
                    for rank, idx in enumerate(order, 1):
                        fusion[idx] = fusion.get(idx, 0.0) + 1.0 / (60 + rank)
                hybrid_order = sorted(fusion, key=lambda idx: (-fusion[idx], idx))
                fusion_ms = elapsed(started)
                for method, ordered in [("vector",vector_order),("bm25",lexical_order),("hybrid",hybrid_order)]:
                    matches = []
                    for rank, idx in enumerate(ordered[:10], 1):
                        item = passages[idx]
                        for gold_idx, expected in enumerate(truth):
                            if evidence_match(item, expected):
                                matches.append((rank, gold_idx))
                    found = {gold for _, gold in matches}
                    first = min((rank for rank, _ in matches), default=0)
                    log(write, event="corpus_query", id=label["id"], group=label["group"], split=label["split"], origin=label["origin"],
                        answerable=label["answerable"], method=method, scope=scope, expected=len(truth),
                        expected_available=sum(expected_available),
                        candidate_anchors=[passages[idx]["id"] for idx in ordered[:20]],
                        first=first, found5=len({gold for rank,gold in matches if rank <= 5}), found10=len(found),
                        tokenizer_ms=token_ms, model_ms=model_ms, exact_search_ms=exact_ms, bm25_ms=lexical_ms, fusion_ms=fusion_ms, **base)
    log(write, event="corpus_summary", label_count=len(labels), windows=len(numpy_indexes), origin_scope=args.origin, **base)


def is_eligible(item, label, scope):
    if scope == "all":
        return True
    requested = label.get("scope") or {}
    if requested.get("family") and item.get("family", "").casefold() != requested["family"].casefold():
        return False
    if requested.get("language") and requested["language"] != "mixed" and item.get("language") != requested["language"]:
        return False
    if not requested.get("include_superseded", False) and item.get("superseded"):
        return False
    return True


def canonical(text):
    return re.sub(r"\s+", " ", (text or "").strip()).casefold()


def evidence_match(item, expected):
    if item["path"].replace("\\", "/").casefold() != expected["path"].replace("\\", "/").casefold():
        return False
    if expected.get("sha256") and item.get("sha256") != expected["sha256"]:
        return False
    if expected.get("revision") and item.get("revision") != expected["revision"]:
        return False
    if expected.get("page") and item.get("page") != expected["page"]:
        return False
    if expected.get("cell") and item.get("cell") != expected["cell"]:
        return False
    if expected.get("section") and item.get("section") != expected["section"] and item.get("page") is None and not item.get("cell"):
        return False
    markers = expected.get("match_markers") or []
    return all(canonical(marker) in canonical(item["text"]) for marker in markers) if markers else True

def run_model(write, model, args):
    repo = model["repo"]
    role = model["role"]
    folder = repository_path(repo)
    is_static = repo in {STATIC, STATIC_ONNX}
    if is_static:
        backend_names = ["static-native" if repo == STATIC else "static-onnx"]
        tokenizer = None
    else:
        tokenizer = AutoTokenizer.from_pretrained(str(folder), local_files_only=True, trust_remote_code=False, use_fast=True)
        backend_names = ["pytorch-fp32", "onnx-fp32", "onnx-int8"]
        if repo in LEADING_OPENVINO:
            backend_names.append("openvino-fp32")
    spec = contract(repo, role, folder, tokenizer)
    if role == "embedding" and args.max_window_tokens:
        spec["limit"] = min(spec["limit"], args.max_window_tokens)
    reference_results = {}
    for backend_name in backend_names:
        if args.backends and backend_name not in args.backends:
            continue
        base = {"model":repo, "revision":model["revision"], "backend":backend_name, "role":role}
        begin = perf_counter_ns()
        backend = None
        adapter = None
        try:
            if is_static:
                adapter, artifact, provider, opsets = make_static(model, backend_name, args)
                adapter.spec = spec
                variant = {}
            else:
                backend = TransformerBackend(repo, role, folder, backend_name, args.threads, tokenizer)
                artifact, provider, opsets, variant = backend.artifact, backend.provider, backend.opsets, backend.export
                if role == "embedding":
                    adapter = Embedding(repo, backend_name, tokenizer, backend, spec)
            startup_ms = elapsed(begin)
            artifact_sha = sha256(artifact)
            log(write, event="startup", startup_ms=startup_ms, provider=provider, opsets=opsets, variant=variant,
                artifact_sha256=artifact_sha, artifact_bytes=artifact.stat().st_size, contract=spec, **base, **mem())
            if backend_name == "pytorch-fp32":
                try:
                    export_onnx(backend, tokenizer)
                except Exception:
                    log(write, event="failed", step="export", traceback=traceback.format_exc(), **base)
            if role == "embedding":
                rows = [adapter.windows(fixture["question"], "query")[0] for fixture in FIXTURES if fixture["answerable"]]
                adapter.run(rows[:1])
                doc_vectors, _, _, _ = adapter.run([adapter.windows(text, "passage")[0] for text in FROZEN_PASSAGES])
                for repetition in range(args.repeats):
                    for query, fixture in zip(rows, (x for x in FIXTURES if x["answerable"])):
                        vector, token_ms, model_ms, encoding = adapter.run([query])
                        score = doc_vectors @ vector[0]
                        key = fixture["id"]
                        compare = None
                        if backend_name == "pytorch-fp32":
                            reference_results[key] = vector[0]
                        elif key in reference_results:
                            compare = float(reference_results[key] @ vector[0])
                        log(write, event="measured", fixture=key, group=fixture["group"], repeat=repetition,
                            tokenizer_ms=token_ms, model_ms=model_ms, dimensions=len(vector[0]), l2=float(np.linalg.norm(vector[0])),
                            token_ids=encoding["input_ids"][0].tolist(), attention_mask=encoding["attention_mask"][0].tolist(),
                            cosine_to_pytorch=compare, scores=score.tolist(), vector=vector[0].tolist(), **base)
                if (not args.corpus_backend or backend_name in args.corpus_backend):
                    corpus_experiment(write, adapter, args, {**base, "artifact_sha256":artifact_sha})
            elif role == "reranking":
                rerank(backend, tokenizer, FIXTURES[0], spec["limit"])
                for fixture in FIXTURES:
                    result = rerank(backend, tokenizer, fixture, spec["limit"])
                    key = fixture["id"]
                    if backend_name == "pytorch-fp32":
                        reference_results[key] = result["scores"]
                    elif key in reference_results:
                        result["max_abs_score_delta_to_pytorch"] = float(np.max(np.abs(np.asarray(reference_results[key]) - result["scores"])))
                    log(write, event="measured", fixture=key, group=fixture["group"], **result, **base)
            else:
                qa_span(backend, tokenizer, FIXTURES[0], spec["limit"])
                for fixture in [*FIXTURES, *QA_EXTRA]:
                    result = qa_span(backend, tokenizer, fixture, spec["limit"])
                    key = fixture["id"]
                    if backend_name == "pytorch-fp32":
                        reference_results[key] = result["offset"]
                    elif key in reference_results:
                        result["span_matches_pytorch"] = reference_results[key] == result["offset"]
                    log(write, event="measured", fixture=key, group=fixture["group"], **result, **base)
        except Exception as exc:
            log(write, event="failed", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc(), **base)
        finally:
            del adapter, backend
            gc.collect()


def main(args):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    target = ROOT / "results" / (args.run + ".jsonl")
    with target.open("x", encoding="utf-8") as write:
        log(write, event="config", host=platform.platform(), cpu=platform.processor(), threads=args.threads, torch=torch.__version__,
            onnxruntime=ort.__version__, fixtures_sha256=sha256(ROOT / "generation-fixtures.json"),
            repetitions=args.repeats, onnx=onnx.__version__)
        for model in load_models():
            if model["repo"] in RESTRICTED or model["role"] == "genai" or (args.models and model["repo"] not in args.models):
                continue
            try:
                run_model(write, model, args)
            except Exception as exc:
                log(write, event="failed", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc(),
                    model=model["repo"], backend="preflight", role=model["role"], revision=model["revision"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    parser.add_argument("--threads", type=int, default=2, choices=(1, 2, 4, 6))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--models", nargs="*")
    parser.add_argument("--backends", nargs="*")
    parser.add_argument("--corpus-backend", nargs="*")
    parser.add_argument("--passages", type=Path)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--split", choices=("dev", "test", "all"), default="dev")
    parser.add_argument("--origin", choices=("all", "synthetic"), default="all")
    parser.add_argument("--max-window-tokens", type=int, choices=(128, 256, 512))
    parser.add_argument("--reuse-index", action="store_true", help="Persist and reuse fingerprinted exact benchmark vectors.")
    main(parser.parse_args())



