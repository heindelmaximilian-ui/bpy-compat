"""Correct the index with facts from a real Blender. Run inside Blender:

blender --background --factory-startup --python tools/compare_with_blender.py -- INDEX CORRECTIONS

Development stubs contain additions and removals of the *next* release. A fact
is corrected when the running Blender disagrees with the index and agrees with
the release before it. Other differences are documentation quirks (for example
context members that only exist in some editors) and are only counted.
"""
import contextlib
import gzip
import importlib
import json
import operator
import sys

import bpy


def real_type(name):
    cls = getattr(bpy.types, name, None)
    return cls if hasattr(cls, "bl_rna") else None


def exists(module, attr):
    with contextlib.suppress(ImportError):
        importlib.import_module(module)
    owner = None
    for i, part in enumerate(module.split(".")):
        owner = sys.modules.get(part) if i == 0 else getattr(owner, part, None)
    return hasattr(owner, attr) if owner else None


def facts(data):
    """Yield (path in the index, mask, is it there in the running Blender?)."""
    for symbol, entry in data["symbols"].items():
        module, _, attr = symbol.rpartition(".")
        if symbol.startswith("bpy.ops."):
            if symbol.count(".") != 3:
                continue
            try:
                properties = operator.attrgetter(symbol[len("bpy."):])(bpy).get_rna_type().properties.keys()
            except (KeyError, AttributeError):
                properties = None
            yield ["symbols", symbol, "m"], entry["m"], properties is not None
            for param, mask in entry.get("p", {}).items():
                if properties is not None and param not in ("execution_context", "undo"):
                    yield ["symbols", symbol, "p", param], mask, param in properties
        elif module and not attr.startswith("_"):
            found = exists(module, attr)
            if found is not None:
                yield ["symbols", symbol, "m"], entry["m"], found
    for name, entry in data["types"].items():
        cls = real_type(name)
        if cls is None:
            continue
        members = set(cls.bl_rna.properties.keys()) | set(cls.bl_rna.functions.keys()) | set(dir(cls))
        for attr, member in entry["a"].items():
            if not attr.startswith("_"):
                yield ["types", name, "a", attr, "m"], member["m"], attr in members
            if attr in cls.bl_rna.functions:
                params = cls.bl_rna.functions[attr].parameters.keys()
                for param, mask in member.get("p", {}).items():
                    yield ["types", name, "a", attr, "p", param], mask, param in params


def main():
    index, output = sys.argv[sys.argv.index("--") + 1:]
    with gzip.open(index, "rt", encoding="utf-8") as file:
        data = json.load(file)
    version = "{}.{}".format(*bpy.app.version)
    bit = data["versions"].index(version)
    present, absent, quirks, total = [], [], 0, 0
    for path, mask, real in facts(data):
        total += 1
        if bool(mask >> bit & 1) != real:
            if bool(mask >> (bit - 1) & 1) == real:
                (present if real else absent).append(path)
            else:
                quirks += 1
    with open(output, "w", encoding="utf-8") as file:
        json.dump({"version": version, "present": present, "absent": absent}, file, indent=0)
        file.write("\n")
    print(f"Blender {version}: {total} facts compared, {len(present)} to add, {len(absent)} to remove, "
          f"{quirks} documentation quirks")


main()
