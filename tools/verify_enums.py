"""Compare every enum value in the index with the running Blender.

blender --background --factory-startup --python tools/verify_enums.py

Prints the values whose availability differs. Lists that Blender computes while it runs are empty here and are skipped.
"""
import gzip
import json
from pathlib import Path

import bpy

INDEX = Path(__file__).resolve().parent.parent / "src" / "bpy_compat" / "api_index.json.gz"
with gzip.open(INDEX, "rt", encoding="utf-8") as file:
    index = json.load(file)
version = "{}.{}".format(*bpy.app.version)
bit = 1 << index["versions"].index(version)
compared, wrong = 0, []


def compare(name, prop, values):
    global compared
    items = {item.identifier for item in prop.enum_items} if prop is not None and prop.type == "ENUM" else ()
    for value, mask in values.items() if items else ():
        compared += 1
        if bool(mask & bit) != (value in items):
            wrong.append(f"{name} = '{value}' is {'missing' if mask & bit else 'present'} in Blender {version}")


for type_name, info in index["types"].items():
    rna = getattr(getattr(bpy.types, type_name, None), "bl_rna", None)
    for attr, entry in info["a"].items() if rna else ():
        if "e" in entry and entry["m"] & bit:
            compare(f"{type_name}.{attr}", rna.properties.get(attr), entry["e"])
        function = rna.functions.get(attr)
        for parameter, values in entry.get("pe", {}).items() if function else ():
            compare(f"{type_name}.{attr}({parameter})", function.parameters.get(parameter), values)
for symbol, entry in index["symbols"].items():
    if symbol.startswith("bpy.ops.") and "pe" in entry and entry["m"] & bit:
        group, name = symbol.split(".")[2:]
        try:
            properties = getattr(getattr(bpy.ops, group), name).get_rna_type().properties
        except KeyError:
            continue                    # belongs to an add-on that is not enabled
        for parameter, values in entry["pe"].items():
            compare(f"{symbol}({parameter})", properties.get(parameter), values)

print(f"ENUMS {version}: {compared} values compared, {len(wrong)} differ")
print("\n".join(wrong))
