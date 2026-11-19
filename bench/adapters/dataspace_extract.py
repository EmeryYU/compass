"""Extract the inputs of DataSpace's 60 public-reference tasks (and metadata/) from the release zip.

  python3 -I bench/adapters/dataspace_extract.py third_party/dataspace_data.nosync

Gold answers (output/) and configs (evaluation/) stay inside the zip; the scorer reads them from it.
Every member path is checked against traversal; the extracted files are verified against the
release's checksums.sha256.
"""
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

KEEP = ("manifest.json", "LICENSE", "README.md", "checksums.sha256")


def main(data: Path) -> int:
    z = zipfile.ZipFile(data / "DataSpace-Benchmark.zip")
    pub = set(json.loads(z.read("DataSpace-Benchmark/metadata/public_reference_tasks.json"))["task_ids"])
    root = data.resolve()
    n = 0
    for info in z.infolist():
        name = info.filename
        if name.startswith("/") or ".." in Path(name).parts:
            raise SystemExit(f"unsafe member path: {name!r}")
        rel = name.removeprefix("DataSpace-Benchmark/")
        m = re.match(r"input/(task_\d+)/", rel)
        if not ((m and m.group(1) in pub) or rel.startswith("metadata/") or rel in KEEP):
            continue
        dest = (root / rel).resolve()
        if not str(dest).startswith(str(root)):
            raise SystemExit(f"member escapes the data folder: {name!r}")
        if info.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        with z.open(info) as src, open(dest, "wb") as out:
            while chunk := src.read(1 << 20):
                out.write(chunk)
        n += 1
    ok = bad = 0
    for line in (root / "checksums.sha256").read_text().splitlines():
        h, _, path = line.strip().partition("  ")
        p = root / path.removeprefix("./")
        if p.is_file():
            ok, bad = (ok + 1, bad) if hashlib.sha256(p.read_bytes()).hexdigest() == h else (ok, bad + 1)
    print(f"extracted {n} files; checksums: {ok} match, {bad} differ")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
