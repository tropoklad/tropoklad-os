"""Recover the exact captured JSONs from the indexed archives; never interpret their content."""
import hashlib
import json
import sys
import zipfile
from pathlib import Path


def main():
    source = Path(__file__).resolve().parent
    target = Path(sys.argv[1])
    target.mkdir(parents=True, exist_ok=True)
    index = json.loads((source / "index.json").read_text())
    seen = set()
    for entry in index["archives"]:
        archive = source / entry["archive"]
        if hashlib.sha256(archive.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError(f"archive hash mismatch: {archive.name}")
        with zipfile.ZipFile(archive) as z:
            if sorted(z.namelist()) != sorted(entry["files"]):
                raise ValueError(f"unexpected archive contents: {archive.name}")
            for name, digest in entry["files"].items():
                if Path(name).name != name or name in seen or not name.endswith(".json"):
                    raise ValueError(f"invalid or duplicate name: {name}")
                data = z.read(name)
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError(f"file hash mismatch: {name}")
                json.loads(data)
                path = target / name
                if path.exists() and path.read_bytes() != data:
                    raise ValueError(f"destination contains another result: {name}")
                path.write_bytes(data)
                seen.add(name)
    print(f"Verified and unpacked {len(seen)} JSONs")


if __name__ == "__main__":
    main()
