"""Pinned upstream source, workload order and isolated transport import adapter.

No experiment driver is imported here. Authors' prompts/parser/tools stay unchanged.
"""

import argparse
import hashlib
import importlib
import json
import os
import random
import sys
import types
from contextlib import contextmanager
from pathlib import Path

from .artifacts import write_json

# The pinned runner iterates range(1, n_steps_to_run), with an exclusive bound of 8.
HOTPOT_MAX_STEPS = 7
REVISION = "dc938b9ef7474caf07fe4ad16549c1fa8c7d268c"
REPOSITORY = "https://github.com/naimengye/speculative-action"
# Git blob IDs from the tree at REVISION. Preparing fixtures only needs raw file downloads.
FILE_BLOBS = {
    "LICENSE": "261eeb9e9f8b2b4b0d119366dda99c6fd7d35c64",
    "hotpotqa/README.md": "a73ebe952d204086fc8c38e7903db72f7b4bbe1e",
    "hotpotqa/src/__init__.py": "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
    "hotpotqa/src/constants.py": "b540bb2bf47ebbd43e426e91a4e6cee38b46036a",
    "hotpotqa/src/environment.py": "e9b9f1afc13e469752d07e8383054e83867f935a",
    "hotpotqa/src/llm_client.py": "617b5a469f76f90cfc43627cb1760e9041861f04",
    "hotpotqa/src/metrics.py": "179d83e935727fb07b108263f932639a0b167d30",
    "hotpotqa/src/prompts.py": "b869255d75845dcd5c8f91486e3c048d5efeff6f",
    "hotpotqa/src/runner.py": "dbeb6f44b4222d414da8258a70210b5e35c9aa92",
    "hotpotqa/src/utils.py": "249966da3ebf5c2265dc955030a9909e66102a1c",
    "hotpotqa/src/wrappers.py": "605193bcbed1abbc88071c4ae4e1cd9283f8ac3b",
    "hotpotqa/prompts/prompts_naive.json": "df9097412ed4f55da903cbb847d9e21c956c9bf0",
    "hotpotqa/data/hotpot_dev_v1_simplified.json": "91c0a8bd7ac80a479d5d6dee6f24f40ab010adfe",
}
FILES = tuple(FILE_BLOBS)


def paper_indices(count=20):
    if type(count) is not int or not 1 <= count <= 20:
        raise ValueError("Use 1..20 tasks from the upstream seeded task order")
    indices = list(range(7405))
    random.Random(248).shuffle(indices)
    return indices[:count]


def workload_indices(count=20, offset=0):
    """Extend the same seeded order without changing the 20-task reference API."""
    if (
        type(count) is not int
        or type(offset) is not int
        or count < 1
        or offset < 0
        or offset + count > 7405
    ):
        raise ValueError("Use a nonempty slice of the 7405-question seeded workload")
    indices = list(range(7405))
    random.Random(248).shuffle(indices)
    return indices[offset : offset + count]


def prepare(root):
    """Fetch immutable upstream files and verify their Git blob hashes."""
    import httpx

    root = root.resolve()
    manifest_path = root / "upstream.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        if manifest["revision"] != REVISION or set(manifest["files"]) != set(FILES):
            raise ValueError("Upstream manifest identity mismatch")
        for path, identity in manifest["files"].items():
            if (
                identity["git_blob"] != FILE_BLOBS[path]
                or hashlib.sha256((root / path).read_bytes()).hexdigest() != identity["sha256"]
            ):
                raise ValueError(f"Upstream source/data changed: {path}")
        return root
    manifest = {"repository": REPOSITORY, "revision": REVISION, "files": {}}
    with httpx.Client(timeout=60) as client:
        for path, expected_blob in FILE_BLOBS.items():
            response = client.get(
                f"https://raw.githubusercontent.com/naimengye/speculative-action/{REVISION}/{path}"
            )
            response.raise_for_status()
            data = response.content
            blob = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
            if blob != expected_blob:
                raise ValueError(f"Git blob mismatch: {path}")
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            manifest["files"][path] = {"git_blob": blob, "sha256": hashlib.sha256(data).hexdigest()}
    write_json(manifest_path, manifest)
    return root


@contextmanager
def working_directory(path):
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def load_upstream(root, client_class):
    """Use original source unchanged; replace only its LLM transport module."""
    name = "quota_spec_paper_upstream"
    for key in list(sys.modules):
        if key == name or key.startswith(name + "."):
            del sys.modules[key]
    package = types.ModuleType(name)
    package.__path__ = [str(root / "hotpotqa/src")]
    sys.modules[name] = package
    transport = types.ModuleType(name + ".llm_client")
    transport.LLMClient = client_class
    sys.modules[transport.__name__] = transport
    return importlib.import_module(name + ".runner")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, default=Path("data/raw/speculative-action") / REVISION
    )
    args = parser.parse_args()
    print(json.dumps({"source": str(prepare(args.source)), "revision": REVISION}))


if __name__ == "__main__":
    main()
