from __future__ import annotations
import argparse
import json
import os
import time

import numpy as np
import onnxruntime as ort
import psutil
from tokenizers import Tokenizer

from e5_parity import PROBES, GRANITE, one
from provision import ROOT, sha256
from provision_encoders import E5, local_path, repository_path


def main(args):
    os.environ["TOKENIZERS_PARALLELISM"]="false"
    tokenizer_file=repository_path(args.repo)/"tokenizer.json"
    model=local_path(args.repo,"onnx/model.onnx")
    base={"model":args.repo,"artifact_sha256":sha256(model),"tokenizer_sha256":sha256(tokenizer_file),
          "onnxruntime":ort.__version__}
    target=ROOT/"results"/(args.run+".jsonl")
    with target.open("x",encoding="utf8") as writer:
        def log(**value):
            writer.write(json.dumps({**base,**value},ensure_ascii=False)+"\n")
            writer.flush()
        for threads in (1,2,4,6):
            options=ort.SessionOptions()
            options.intra_op_num_threads=threads
            options.inter_op_num_threads=1
            begin=time.perf_counter_ns()
            tokenizer=Tokenizer.from_file(str(tokenizer_file))
            session=ort.InferenceSession(str(model),options,providers=["CPUExecutionProvider"])
            load_ms=(time.perf_counter_ns()-begin)/1e6
            log(event="thread_startup",threads=threads,load_ms=load_ms,provider=session.get_providers())
            for kind,text in PROBES:
                one(tokenizer,session,kind,text,args.repo)
            process=psutil.Process()
            cpu_start=process.cpu_times()
            sample_start=time.perf_counter_ns()
            for repeat in range(args.repeats):
                for case,(kind,text) in enumerate(PROBES):
                    output=one(tokenizer,session,kind,text,args.repo)
                    log(event="thread_single",threads=threads,probe=case,repeat=repeat,model_ms=output["model_ms"],
                        tokenizer_ms=output["tokenizer_ms"],rss_bytes=process.memory_info().rss)
            cpu_end=process.cpu_times()
            log(event="thread_single_summary",threads=threads,n=args.repeats*len(PROBES),
                elapsed_ms=(time.perf_counter_ns()-sample_start)/1e6,
                process_cpu_ms=(cpu_end.user-cpu_start.user+cpu_end.system-cpu_start.system)*1000)
            batch_texts=[f"Cabinet {index}: vitesse maximale 50 rad/s. Équipement M-4501. " * 6 for index in range(12)]
            if args.repo==E5:
                batch_texts=[f"passage: {text}" for text in batch_texts]
            raw=tokenizer.encode_batch(batch_texts)
            width=max(len(encoding.ids) for encoding in raw)
            ids=np.full((len(raw),width),tokenizer.token_to_id("<pad>"),dtype=np.int64)
            mask=np.zeros_like(ids)
            for idx,encoded in enumerate(raw):
                ids[idx,:len(encoded.ids)]=encoded.ids
                mask[idx,:len(encoded.ids)]=1
            values={"input_ids":ids,"attention_mask":mask,"token_type_ids":np.zeros_like(ids)}
            inputs={item.name:values[item.name] for item in session.get_inputs()}
            session.run(None,inputs)
            for repeat in range(6):
                begin=time.perf_counter_ns()
                output=session.run(None,inputs)[0]
                log(event="thread_batch",threads=threads,repeat=repeat,records=len(raw),tokens=int(mask.sum()),
                    model_ms=(time.perf_counter_ns()-begin)/1e6,rss_bytes=process.memory_info().rss)
            del session


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--repo",choices=(E5,GRANITE),default=GRANITE)
    parser.add_argument("--run",required=True)
    parser.add_argument("--repeats",type=int,default=6)
    main(parser.parse_args())
