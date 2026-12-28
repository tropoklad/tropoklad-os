"""Convert official Arch bootstrap tar to a container rootfs tar, streaming."""
import sys
import tarfile
from pathlib import PurePosixPath


def strip(name):
    parts = PurePosixPath(name).parts
    if not parts or parts[0] != "root.x86_64" or ".." in parts:
        raise ValueError(f"Unexpected bootstrap archive path: {name}")
    return "/".join(parts[1:])


def main():
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as source:
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|", format=tarfile.PAX_FORMAT) as dest:
            for entry in source:
                # The bootstrap contains metadata files next to root.x86_64 (e.g.
                # pkglist.x86_64.txt and version). Only import the root filesystem.
                parts = PurePosixPath(entry.name).parts
                if entry.isfile() and len(parts) == 1 and parts[0] not in {"root.x86_64", "..", "/"}:
                    print(f"Skipping bootstrap metadata: {entry.name}", file=sys.stderr)
                    continue
                name = strip(entry.name)
                if not name:
                    continue
                entry.name = name
                entry.pax_headers.pop("path", None)
                if entry.islnk():
                    entry.linkname = strip(entry.linkname)
                    entry.pax_headers.pop("linkpath", None)
                dest.addfile(entry, source.extractfile(entry) if entry.isfile() else None)


if __name__ == "__main__":
    main()
