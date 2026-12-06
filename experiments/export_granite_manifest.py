import json
from datetime import datetime, timezone
from provision import ROOT, sha256
from provision_encoders import repository_path, local_path
repo="ibm-granite/granite-embedding-107m-multilingual"
p=repository_path(repo)
files=[]
for remote in ('onnx/model.onnx','tokenizer.json','sentencepiece.bpe.model','config.json','1_Pooling/config.json','sentence_bert_config.json'):
 path=local_path(repo,remote)
 files.append({"remote":None if remote=="onnx/model.onnx" else remote,"file":"model.onnx" if remote.startswith('onnx/') else remote,"cache_path":path.relative_to(ROOT).as_posix(),"sha256":sha256(path),"bytes":path.stat().st_size})
spec={
    "id":"granite-embedding-107m-multilingual","repo":repo,"revision":"d6cffd338414d6a1c1f5decfad5fec62eebc90d5","role":"embedding",
    "language":"en,fr","license":"Apache-2.0","files":files,"pooling":"cls","dimensions":384,"max_tokens":512,"l2_normalize":True,
    "query_prefix":"","passage_prefix":"","onnx":{"source":"local PyTorch FP32 export", "opset":17, "transformers":"4.57.3","pytorch":"2.9.1+cpu",
    "source_safetensors_sha256":sha256(p/'model.safetensors'),"entry_point":"experiments/benchmark_encoders.py export_onnx"}
}
(ROOT/'granite-production.json').write_text(json.dumps(spec,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps(spec))
