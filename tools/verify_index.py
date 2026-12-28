"""Compare the whole index with the running Blender.

blender --background --factory-startup --python tools/verify_index.py

Prints everything the index calls missing although this Blender has it, because that causes false reports. Names that
the index has and this Blender does not show are only counted: many exist in some editors only. Lists that Blender
computes while it runs are empty here and are skipped.
"""
import contextlib
import gzip
import importlib
import json
from pathlib import Path

import bpy

INDEX = Path(__file__).resolve().parent.parent / "src" / "bpy_compat" / "api_index.json.gz"
with gzip.open(INDEX, "rt", encoding="utf-8") as file:
    index = json.load(file)
version = "{}.{}".format(*bpy.app.version)
bit = 1 << index["versions"].index(version)
compared, unseen, wrong = 0, 0, []


def compare(name, mask, exists):
    global compared, unseen
    compared += 1
    if exists and not mask & bit:
        wrong.append(name)
    unseen += bool(mask & bit and not exists)


def compare_enum(name, prop, values):
    items = {item.identifier for item in prop.enum_items} if prop is not None and prop.type == "ENUM" else ()
    for value, mask in values.items() if items else ():
        compare(f"{name} = '{value}'", mask, value in items)


type_names = set(dir(bpy.types))
for type_name, info in index["types"].items():
    compare(f"bpy.types.{type_name}", info["m"], type_name in type_names)
    cls = getattr(bpy.types, type_name, None)
    rna = getattr(cls, "bl_rna", None)
    for attr, entry in info["a"].items() if rna else ():
        function = rna.functions.get(attr)
        compare(f"{type_name}.{attr}", entry["m"], function or attr in rna.properties or hasattr(cls, attr))
        if "e" in entry and entry["m"] & bit:
            compare_enum(f"{type_name}.{attr}", rna.properties.get(attr), entry["e"])
        for parameter, values in entry.get("pe", {}).items() if function else ():
            compare_enum(f"{type_name}.{attr}({parameter})", function.parameters.get(parameter), values)

for symbol, entry in index["symbols"].items():
    module, _, name = symbol.rpartition(".")
    if module.startswith("bpy.ops."):
        try:
            properties = getattr(getattr(bpy.ops, module[len("bpy.ops."):]), name).get_rna_type().properties
        except KeyError:
            compare(symbol, entry["m"], False)
            continue
        compare(symbol, entry["m"], True)
        for parameter, mask in entry.get("p", {}).items():
            compare(f"{symbol}({parameter})", mask, parameter in properties)
        for parameter, values in entry.get("pe", {}).items():
            compare_enum(f"{symbol}({parameter})", properties.get(parameter), values)
    elif module and module not in ("bpy.ops", "bpy.types") and not name.startswith("_"):
        with contextlib.suppress(ImportError):
            compare(symbol, entry["m"], hasattr(importlib.import_module(module), name))

print(f"INDEX {version}: {compared} facts compared, {len(wrong)} wrong, {unseen} not visible here")
print("\n".join(wrong))
