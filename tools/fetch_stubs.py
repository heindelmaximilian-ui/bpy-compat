#!/usr/bin/env python3
"""Download and unpack the fake-bpy-module wheels that build_index.py reads.

usage: fetch_stubs.py OUTPUT_DIR
"""
import hashlib
import io
import json
import sys
import urllib.request
import zipfile
from pathlib import Path

VERSIONS = ("2.83 2.90 2.91 2.92 2.93 3.0 3.1 3.2 3.3 3.4 3.5 3.6 "
            "4.0 4.1 4.2 4.3 4.4 4.5 5.0 5.1 5.2 5.3").split()
# Releases without a package of their own yet: use the development stubs and
# compare the result against that Blender release (tools/dump_blender.py).
FROM_LATEST = {"5.3"}


def main():
    output = Path(sys.argv[1])
    for version in VERSIONS:
        name = "latest" if version in FROM_LATEST else version
        with urllib.request.urlopen(f"https://pypi.org/pypi/fake-bpy-module-{name}/json") as response:
            info = json.load(response)
        wheel = next(u for u in info["urls"] if u["filename"].endswith(".whl"))
        with urllib.request.urlopen(wheel["url"]) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
            raise SystemExit(f"checksum mismatch: {wheel['filename']}")
        zipfile.ZipFile(io.BytesIO(data)).extractall(output / version)
        print(version, wheel["filename"])


if __name__ == "__main__":
    main()
