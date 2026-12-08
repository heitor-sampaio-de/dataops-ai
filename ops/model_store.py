"""Build or verify a self-contained Ollama store without starting Ollama."""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path
from typing import BinaryIO

MANIFEST = Path("manifests/registry.ollama.ai/library/qwen2.5/3b")
BUDGET = 3 * 1024**3
INTERNAL_FLOOR = 30 * 1024**3


def contained(root: Path, relative: Path) -> Path:
    if root.resolve(strict=True) != root:
        raise ValueError("Model-store root must be canonical")
    path = root / relative
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Model-store files must be regular and independent")
    return path


def stream_blob(source: Path, size: int, digest: str, output: BinaryIO | None) -> None:
    with source.open("rb") as stream:
        hasher = hashlib.sha256()
        actual = 0
        for chunk in iter(lambda: stream.read(4 * 1024**2), b""):
            actual += len(chunk)
            if actual > size:
                raise ValueError("Model blob exceeds declared size")
            hasher.update(chunk)
            if output is not None:
                output.write(chunk)
        if actual != size or hasher.hexdigest() != digest:
            raise ValueError("Model blob verification failed")


def build(source: Path, destination: Path | None = None) -> int:
    data = contained(source, MANIFEST).read_bytes()
    if len(data) > 65536:
        raise ValueError("Manifest exceeds format limit")
    manifest = json.loads(data)
    entries: dict[str, int] = {
        entry["digest"]: entry["size"]
        for entry in [manifest["config"], *manifest["layers"]]
    }
    if any(
        not re.fullmatch(r"sha256:[0-9a-f]{64}", key)
        or type(size) is not int
        or size < 0
        for key, size in entries.items()
    ):
        raise ValueError("Invalid model manifest")
    size = sum(entries.values()) + len(data)
    if size > BUDGET:
        raise ValueError("Model exceeds storage budget")
    if destination is None:
        for key, expected in entries.items():
            stream_blob(
                contained(source, Path("blobs") / key.replace(":", "-")),
                expected,
                key[7:],
                None,
            )
        return size
    parent = destination.parent
    if (
        destination.exists()
        or destination.is_symlink()
        or parent.resolve(strict=True) != parent
        or parent.stat().st_dev != Path.home().stat().st_dev
        or shutil.disk_usage(parent).free < INTERNAL_FLOOR + size
    ):
        raise ValueError("Destination must be new, internal and within capacity limits")
    with tempfile.TemporaryDirectory(dir=parent) as pending:
        staging = Path(pending) / "model"
        (staging / MANIFEST.parent).mkdir(parents=True, mode=0o700)
        (staging / "blobs").mkdir(mode=0o700)
        for key, expected in entries.items():
            rel = Path("blobs") / key.replace(":", "-")
            with (staging / rel).open("xb") as output:
                stream_blob(contained(source, rel), expected, key[7:], output)
        (staging / MANIFEST).write_bytes(data)
        build(staging)
        staging.rename(destination)
    return size


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        size = build(args.source, args.destination)
    except (OSError, ValueError, KeyError, TypeError):
        print("Model store could not be verified.")
        return 1
    print(f"Verified qwen2.5:3b model store ({size} bytes).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
