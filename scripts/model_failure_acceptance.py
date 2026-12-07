"""Verify fallback after a corrupt model and integrity rejection of a resumed transfer."""
import argparse
from pathlib import Path
import shutil
import urllib.error

from acceptance import search
from release import Host, ROOT, read, write


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--release", type=Path, default=ROOT/"artifacts"/"Technical Knowledge Base")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    release, output = args.release.resolve(), args.output.resolve()
    output.mkdir(parents=True)
    shutil.copytree(release/"demo",output/"kb")
    model_data = output/"fixture-models"
    catalog = {model["id"]:model for model in read(release/"model-catalog.json")}
    granite = "granite-embedding-107m-multilingual"
    e5 = "multilingual-e5-small"
    for model_id, partial in ((granite,False),(e5,True)):
        directory = model_data/model_id
        directory.mkdir(parents=True)
        model = next(file for file in catalog[model_id]["files"] if file["file"]=="model.onnx")
        if not partial:
            shutil.copy2(release/"models"/model_id/"tokenizer.json",directory/"tokenizer.json")
        with (directory/("model.onnx.part" if partial else "model.onnx")).open("wb") as output_file:
            output_file.truncate(model["bytes"])
    with Host(release,output/"kb",output/"backend.log","--models",str(model_data),"--background-indexing","false") as host:
        error = search(host,"nominal service pressure M-4501","hybrid","facts")
        assert error["effectiveMode"]=="bm25" and not error["answer"]["abstained"],error
        assert error["warning"],error
        try:
            host.api("POST",f"models/{e5}/download")
            raise AssertionError("Corrupt partial model was accepted")
        except urllib.error.HTTPError as response:
            assert response.code==409 and b"SHA-256" in response.read()
        assert not (model_data/e5/"model.onnx.part").exists()
        assert not (model_data/e5/"model.onnx").exists()
    write(output/"results.json",[
        {"test":"corrupt installed bytes use BM25","status":"pass","warning":error["warning"]},
        {"test":"corrupt completed resume file rejected and removed before activation","status":"pass","external_transfer":False}
    ])
    shutil.rmtree(model_data)
    print("2 model integrity and fallback cases passed.")


if __name__ == "__main__":
    main()
