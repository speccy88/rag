"""Exercise HTTPS collection isolation with distinct tokens on one Windows host."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import ssl
import subprocess
import urllib.error
import urllib.request

from release import Host, ROOT, write


def tcp_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, default=ROOT / "artifacts" / "TechnicalKnowledgeBase-win-x64")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True)
    source = args.release.resolve()
    shutil.copytree(source / "demo", output / "lan-data")
    password = secrets.token_hex(24)
    port = tcp_port()
    tokens = [secrets.token_hex(32) for _ in range(3)]
    names = ["Workshop demo", "Atelier de démonstration"]
    subprocess.run(["pwsh", "-NoProfile", "-File", str(ROOT / "scripts" / "Test-Certificate.ps1"),
                    "-Output", str(output), "-Password", password], check=True)
    profile = output / "profile.json"
    write(profile, {"port":port, "certificatePath":str(output/"localhost.pfx"),
                    "identities":[{"name":f"test-{index}", "tokenSha256":hashlib.sha256(token.encode()).hexdigest(),
                                   "collections":[names[index]] if index < 2 else []} for index, token in enumerate(tokens)]})
    os.environ["TKB_CERTIFICATE_PASSWORD"] = password
    ctx = ssl.create_default_context(cafile=str(output/"localhost.pem"))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
    result = []

    def call(token, endpoint, expected, body=None):
        content = json.dumps(body).encode() if body is not None else None
        query = urllib.request.Request(f"https://localhost:{port}/{endpoint}", data=content,
                                       headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            with opener.open(query, timeout=30) as response:
                code, data = response.status, response.read()
        except urllib.error.HTTPError as response:
            code, data = response.code, response.read()
        assert code == expected, (endpoint, code, expected, data[:300])
        result.append({"endpoint":endpoint, "status":code})
        return json.loads(data) if data else None

    def identity(index):
        mine, other = tokens[index], tokens[1-index]
        collections = call(mine, "collections", 200)
        assert collections == [names[index]], (index,collections)
        query = {"query":"pression nominale M-4501", "answer":"facts", "mode":"bm25", "limit":10}
        sources = call(mine, "search", 200, query)["sources"]
        assert sources and all(row["hit"]["collection"] == names[index] for row in sources)
        anchor = sources[0]["hit"]["anchorId"]
        assert call(mine, f"source/{anchor}", 200)["path"] == ""
        for suffix in ("","/file","/preview"):
            call(other, f"source/{anchor}{suffix}", 404)
            call(tokens[2], f"source/{anchor}{suffix}", 404)
        call(mine, "models", 403)
        call(mine, "notes", 403)
        call(mine, "import", 403, {"paths":["C:/unavailable.txt"]})

    try:
        with Host(source, output/"lan-data", output/"backend.log", "--lan-profile", str(profile)) as host:
            call("unauthorized", "health", 401)
            assert call(tokens[2],"collections",200) == []
            with concurrent.futures.ThreadPoolExecutor(2) as pool:
                list(pool.map(identity, [0,1]))
            host.url = None
            write(output/"results.json", {"scope":"TLS localhost, two different allowed collections and one deny-all identity",
                                          "trusted_certificate":"fixture installed in Python client context only", "requests":result})
            print(f"{len(result)} contract assertions passed.")
    finally:
        os.environ.pop("TKB_CERTIFICATE_PASSWORD", None)
        (output/"localhost.pfx").unlink(missing_ok=True)
        profile.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
