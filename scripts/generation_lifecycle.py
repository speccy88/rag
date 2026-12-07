"""Check isolated Windows generation cancellation, worker restart and clean exit."""
import argparse
import concurrent.futures
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import shutil
import signal
import time
import urllib.error
import urllib.request
import os

from acceptance import search
from release import Host, ROOT, write


class ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("uses", wintypes.DWORD), ("pid", wintypes.DWORD),
        ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
        ("parent", wintypes.DWORD), ("priority", ctypes.c_long), ("flags", wintypes.DWORD),
        ("name", wintypes.WCHAR*260)
    ]


def process_list():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    api.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    api.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
    api.Process32NextW.argtypes = api.Process32FirstW.argtypes
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    snap = api.CreateToolhelp32Snapshot(2, 0)
    if snap == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    entry = ProcessEntry()
    entry.size = ctypes.sizeof(entry)
    try:
        found = api.Process32FirstW(snap, ctypes.byref(entry))
        while found:
            yield entry.pid, entry.parent, entry.name
            found = api.Process32NextW(snap, ctypes.byref(entry))
    finally:
        api.CloseHandle(snap)


def worker(parent, timeout=5):
    return until(lambda: next((pid for pid, owner, name in process_list()
                               if owner == parent and name.casefold() == "llama-server.exe"), None), timeout)


def until(predicate, timeout=8):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        if value := predicate():
            return value
        time.sleep(.1)
    return None


def generate_open(host, payload):
    request = urllib.request.Request(host.url+"/generate", json.dumps(payload).encode(),
                                     headers={"Authorization":"Bearer "+host.token,"Content-Type":"application/json"})
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=120)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--release", type=Path, default=ROOT/"artifacts"/"Technical Knowledge Base")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True)
    release = args.release.resolve()
    shutil.copytree(release/"demo",out/"kb")
    results = []
    query = {"query":"For M-4501 give service pressure, temperature and shutdown threshold, with citations.",
             "mode":"bm25","generator":"qwen3-06b-q4","sourceLanguage":"en"}
    with Host(release,out/"kb",out/"backend.log") as host:
        with generate_open(host,query) as stream:
            assert json.loads(stream.readline())["type"] == "sources"
            start = time.perf_counter()
            try:
                with generate_open(host,query):
                    raise AssertionError("Second generation started")
            except urllib.error.HTTPError as error:
                assert error.code == 429
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                searches = list(pool.map(lambda _: search(host,"M-4501", "hybrid","extractive"),range(4)))
            assert all(result["sources"] for result in searches)
            results.append({"case":"second slot rejected and four clients searched concurrently","status":"pass",
                            "elapsed_ms":(time.perf_counter()-start)*1000,
                            "search_ms":[result["timing"]["totalMs"] for result in searches]})
            pid = worker(host.process.pid)
            assert pid
        assert until(lambda: all(observed != pid for observed,_,_ in process_list()), 10)
        results.append({"case":"HTTP cancellation stopped owned llama worker","status":"pass"})
        raw = host.api("POST","generate",query)
        events = [json.loads(line) for line in raw.decode().splitlines()]
        assert events[-1]["type"] == "complete" and any(event["type"]=="delta" for event in events)
        pid = worker(host.process.pid)
        assert pid
        os.kill(pid, signal.SIGTERM)
        assert until(lambda: all(observed != pid for observed,_,_ in process_list()), 10)
        raw = host.api("POST","generate",query)
        events = [json.loads(line) for line in raw.decode().splitlines()]
        assert events[-1]["type"] == "complete" and any(event["type"]=="delta" for event in events)
        final_pid = worker(host.process.pid)
        assert final_pid and final_pid != pid
        results.append({"case":"backend restarted a terminated worker on demand","status":"pass",
                        "first_token_ms_after_restart":events[-1]["firstTokenMs"]})
    assert until(lambda: all(observed != final_pid for observed,_,_ in process_list()), 10)
    results.append({"case":"graceful backend stop removed the llama worker","status":"pass"})
    write(out/"results.json",results)
    print(f"{len(results)} lifecycle cases passed.")


if __name__ == "__main__":
    main()
