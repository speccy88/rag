"""Exercise cross-equipment answer isolation with independent synthetic notes on Windows."""
import argparse
from pathlib import Path
import tempfile

from acceptance import search
from release import Host, ROOT, write


def capture(release, database, log, seed):
    samples = {}
    with Host(release, database, log, "--background-indexing", "false") as host:
        if seed:
            for asset, fault, action in (("XR-3910", "E327", "return filter"), ("YP-2468", "E839", "valve spindle")):
                host.api("POST", "notes", {
                    "title": f"Startup inspection {asset}", "equipment": asset,
                    "body": f"When {asset} raises {fault} at startup, first inspect the {action}.",
                })
        for mode in ("sources", "extractive", "summary"):
            result = search(host, "When XR-3910 raises E327 at startup, which component should I inspect first?",
                            mode="bm25", answer=mode)
            samples[mode] = {
                "anchors": [entry["hit"]["anchorId"] for entry in result["sources"]],
                "answer": result["answer"]["text"], "citations": result["answer"]["citations"],
            }
        compare = search(host, "Compare XR-3910 and YP-2468. What should I inspect first at startup?",
                         mode="bm25", answer="summary")
        samples["comparison"] = compare["answer"]["text"]
    return samples


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--release", type=Path, default=ROOT / "artifacts" / "Technical Knowledge Base")
    cli.add_argument("--baseline", type=Path, help="Optionally replay the pre-fix executable against the same notes.")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tkb-excerpt-") as temp:
        database = Path(temp) / "kb"
        old = capture(args.baseline, database, out / "before.log", True) if args.baseline else None
        new = capture(args.release, database, out / "after.log", old is None)
    checks = {"retrieved both sources": len(new["sources"]["anchors"]) == 2}
    for mode in ("extractive", "summary"):
        result = new[mode]
        checks[f"{mode} cited correct instruction"] = "return filter" in result["answer"] and bool(result["citations"])
        checks[f"{mode} excluded other instruction"] = all(x not in result["answer"] for x in ("YP-2468", "E839", "valve spindle"))
        checks[f"{mode} preserved source order"] = result["anchors"] == new["sources"]["anchors"]
        if old:
            checks[f"{mode} matched baseline source order"] = result["anchors"] == old[mode]["anchors"]
    checks["intentional comparison retained both instructions"] = all(
        phrase in new["comparison"] for phrase in ("return filter", "valve spindle")
    )
    write(out / "result.json", {"before": old, "after": new, "checks": checks})
    print(f"{sum(checks.values())}/{len(checks)} passed")
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
