"""Verify and optionally extract a release archive into a fresh directory."""
import argparse
import hashlib
from pathlib import Path, PurePosixPath
import shutil
import zipfile

from release import write


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--extract-to", type=Path)
    cli.add_argument("--record", type=Path, required=True)
    args = cli.parse_args()
    if args.extract_to:
        args.extract_to.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(args.archive) as contents:
        expected = {}
        for line in contents.read("SHA256SUMS.txt").decode().splitlines():
            digest, name = line.split("  ",1)
            parts = PurePosixPath(name)
            if not parts.parts or parts.is_absolute() or any(part in (".","..") or ":" in part or "\\" in part for part in parts.parts):
                raise ValueError(f"Unsafe archive path: {name}")
            expected[name] = digest
        if set(contents.namelist()) != set(expected) | {"SHA256SUMS.txt"}:
            raise ValueError("The archive has unlisted entries.")
        total = 0
        for name, digest in expected.items():
            with contents.open(name) as source:
                if args.extract_to:
                    target = args.extract_to.joinpath(*PurePosixPath(name).parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("wb") as output:
                        shutil.copyfileobj(source, output, 1 << 20)
                    with target.open("rb") as output:
                        actual = hashlib.file_digest(output, "sha256").hexdigest()
                else:
                    actual = hashlib.file_digest(source, "sha256").hexdigest()
                if actual != digest:
                    raise ValueError(f"Hash mismatch: {name}")
                total += contents.getinfo(name).file_size
        args.record.parent.mkdir(parents=True, exist_ok=True)
        write(args.record, {"archive":str(args.archive.resolve()),"entries":len(expected),"uncompressed_bytes":total,
                            "verified":True,"fresh_extraction":str(args.extract_to.resolve()) if args.extract_to else None})
        print(f"Verified {len(expected)} files and {total:,} uncompressed bytes.")


if __name__ == "__main__":
    main()
