from __future__ import annotations
import argparse
import json
from time import perf_counter_ns
import re
import traceback

import onnxruntime_genai as genai
import psutil

from benchmark_generation import SYSTEM
from provision import ROOT, sha256
from provision_encoders import GENAI, repository_path

def run_case(fixture, model, tokenizer, template, cap):
    messages = [
        {"role":"system", "content":SYSTEM},
        {"role":"user", "content":f"Language: {fixture['language']}\nQuestion: {fixture['question']}\n\n<EVIDENCE>\n{fixture['evidence']}\n</EVIDENCE>"},
    ]
    begin = perf_counter_ns()
    prompt = tokenizer.apply_chat_template(json.dumps(messages, ensure_ascii=False), template_str=template, add_generation_prompt=True)
    tokens = tokenizer.encode(prompt)
    args = genai.GeneratorParams(model)
    args.set_search_options(do_sample=False, random_seed=874, max_length=len(tokens) + cap)
    generator = genai.Generator(model, args)
    stream = tokenizer.create_stream()
    encoded = perf_counter_ns()
    generator.append_tokens(tokens)
    prefill = perf_counter_ns()
    result = []
    first = None
    count = 0
    while not generator.is_done() and count < cap:
        generator.generate_next_token()
        count += 1
        decoded = stream.decode(generator.get_next_tokens()[0])
        if first is None and decoded:
            first = perf_counter_ns()
        result.append(decoded)
    end = perf_counter_ns()
    answer = "".join(result).strip()
    citations = sorted(set(re.findall(r"\[(S\d+)\]", answer)))
    required = [bool(re.search(probe, answer, re.IGNORECASE)) for probe in fixture["required_patterns"]]
    forbidden = [probe for probe in fixture["forbidden_patterns"] if re.search(probe, answer, re.IGNORECASE)]
    return {"probe":fixture["id"], "group":fixture["group"], "answer":answer, "language":fixture["language"],
            "answerable":fixture["answerable"], "fixture_pass":all(required) and not forbidden and citations == sorted(fixture["citations"]),
            "citation_ids":citations, "required_assertion_checks":required, "forbidden_matches":forbidden,
            "prompt_tokens":len(tokens), "predicted_tokens":count, "prompt_ms":(prefill-encoded)/1e6,
            "first_token_ms":(first-begin)/1e6 if first else None, "predicted_ms":(end-prefill)/1e6,
            "total_ms":(end-begin)/1e6}


def run(args):
    folder = repository_path(GENAI)
    output = ROOT / "results" / (args.run + ".jsonl")
    probes = json.loads((ROOT / "generation-fixtures.json").read_text(encoding="utf-8"))
    with output.open("x", encoding="utf-8") as writer:
        def log(**record):
            writer.write(json.dumps(record, ensure_ascii=False) + "\n")
            writer.flush()
        log(event="config", model=GENAI, runtime=genai.__version__, threads=args.threads, cap=128, prompt=SYSTEM,
            revision="53249cb8b337c03eff5a97d25ae8f000e7042e00")
        try:
            started = perf_counter_ns()
            config = genai.Config(str(folder))
            config.clear_providers()  # GenAI uses its CPU provider when the provider list is empty.
            config.overlay(json.dumps({"model":{"decoder":{"session_options":{
                "intra_op_num_threads":args.threads, "inter_op_num_threads":1,
            }}}}))
            model = genai.Model(config)
            assert model.device_type.upper() == "CPU", model.device_type
            tokenizer = genai.Tokenizer(model)
            template = (folder / "chat_template.jinja").read_text(encoding="utf-8")
            log(event="startup", device=model.device_type, startup_ms=(perf_counter_ns()-started)/1e6,
                graph_sha256=sha256(folder / "model.onnx"), data_sha256=sha256(folder / "model.onnx.data"))
            run_case(probes[0], model, tokenizer, template, 128)
            for repeat in range(args.repeats):
                for probe in probes:
                    row = run_case(probe, model, tokenizer, template, 128)
                    memory = psutil.Process().memory_info()
                    log(event="measured", repeat=repeat, peak_working_set_bytes=memory.peak_wset, private_bytes=memory.private, **row)
        except Exception:
            log(event="failed", traceback=traceback.format_exc())
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--repeats", type=int, default=2)
    run(parser.parse_args())

