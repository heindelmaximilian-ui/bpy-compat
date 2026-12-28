"""Write everything build_index.py needs to know about the running Blender to a JSON file.

blender --background --factory-startup --python tools/dump_blender.py -- OUTPUT.json.gz
"""
import gzip
import importlib
import json
import pkgutil
import re
import sys
from pathlib import Path

import bpy

INDEX = Path(__file__).resolve().parents[1] / "src" / "bpy_compat" / "api_index.json.gz"

MODULES = ["aud", "bgl", "blf", "bl_math", "bmesh", "bmesh.ops", "bmesh.types", "bmesh.utils", "bpy.app",
           "bpy.app.handlers", "bpy.app.icons", "bpy.app.timers", "bpy.app.translations", "bpy.msgbus", "bpy.path",
           "bpy.props", "bpy.utils", "bpy.utils.previews", "bpy.utils.units", "bpy_extras", "gpu",
           "gpu.capabilities", "gpu.compute", "gpu.matrix", "gpu.platform", "gpu.select", "gpu.shader", "gpu.state",
           "gpu.texture", "gpu.types", "gpu_extras", "idprop", "idprop.types", "imbuf", "imbuf.types", "mathutils",
           "mathutils.bvhtree", "mathutils.geometry", "mathutils.interpolate", "mathutils.kdtree", "mathutils.noise",
           "nodeitems_utils", "rna_prop_ui"]
TREES = ["ShaderNodeTree", "GeometryNodeTree", "CompositorNodeTree", "TextureNodeTree"]


def public(names):
    return sorted(n for n in names if not n.startswith("_"))


def find_module(name):
    try:
        return importlib.import_module(name)
    except Exception:
        owner = sys.modules.get(name.split(".")[0])
        for part in name.split(".")[1:]:
            owner = getattr(owner, part, None)
        return owner


def modules():
    result = {}
    for name in MODULES:
        module = find_module(name)
        if module is None:
            continue
        result[name] = public(dir(module))
        for info in pkgutil.iter_modules(getattr(module, "__path__", None) or []):
            sub = find_module(name + "." + info.name)
            if sub is not None and not info.name.startswith("_"):
                result[name + "." + info.name] = public(dir(sub))
                result[name] = sorted(set(result[name]) | {info.name})
    return result


def enum_items(prop):
    """Identifiers of an enum whose items do not depend on context, else None."""
    if prop.type != "ENUM":
        return None
    items = getattr(prop, "enum_items_static", None)
    return [item.identifier for item in items] if items else None


def describe(props):
    """{name: enum identifiers or None}"""
    return {p.identifier: enum_items(p) for p in props if p.identifier != "rna_type"}


def reference(prop):
    fixed = getattr(prop, "fixed_type", None)
    if prop.type == "POINTER":
        return fixed.identifier if fixed else None
    if prop.type == "COLLECTION":
        return ("*" + fixed.identifier) if fixed else None
    return None


def types():
    result = {}
    for name in dir(bpy.types):
        cls = getattr(bpy.types, name, None)
        rna = getattr(cls, "bl_rna", None)
        if rna is None:
            continue
        functions = {}
        for func in rna.functions:
            functions[func.identifier] = describe(p for p in func.parameters if not p.is_output)
        result[name] = {
            "bases": [base.__name__ for base in cls.__mro__[1:]],
            "members": public(dir(cls)),
            "properties": describe(rna.properties),
            "refs": {p.identifier: reference(p) for p in rna.properties if reference(p)},
            "functions": functions,
        }
    return result


def operators():
    result = {}
    for group in dir(bpy.ops):
        if group.startswith("_"):
            continue
        for name in dir(getattr(bpy.ops, group)):
            try:
                rna = getattr(getattr(bpy.ops, group), name).get_rna_type()
            except Exception:
                continue
            result[f"{group}.{name}"] = describe(rna.properties)
    return result


def old_names():
    """(node types, {node type: {direction: socket names}}) from the current index.

    Blender still accepts some old names, so listing the new ones is not enough.
    """
    if not INDEX.is_file():
        return set(), {}
    with gzip.open(INDEX, "rt", encoding="utf-8") as file:
        index = json.load(file)
    names = {n for n in index["types"] if re.match("(Shader|Geometry|Compositor|Texture|Function)Node", n)}
    return names, index.get("sockets", {})


def socket_names(sockets, candidates):
    names = [socket.name for socket in sockets]
    for name in candidates:
        if name not in names:
            try:
                sockets[name]
            except KeyError:
                continue
            names.append(name)
    return names


def nodes():
    result = {}
    names, old_sockets = old_names()
    names |= set(dir(bpy.types))
    for tree_type in TREES:
        scene = bpy.context.scene
        if tree_type == "CompositorNodeTree" and hasattr(scene, "node_tree"):
            scene.use_nodes = True          # before 5.0 some nodes only worked in the scene's own tree
            tree = scene.node_tree
        else:
            tree = bpy.data.node_groups.new("dump", tree_type)
        for name in sorted(names):
            try:
                node = tree.nodes.new(name)
            except Exception:
                continue
            old = old_sockets.get(name, {})
            result.setdefault(name, {side: socket_names(getattr(node, side), old.get(side, ()))
                                     for side in ("inputs", "outputs")})
            tree.nodes.remove(node)
    return result


def main():
    parameters = bpy.types.UILayout.bl_rna.functions["prop"].parameters
    data = {
        "version": "{}.{}.{}".format(*bpy.app.version),
        "names": public(dir(bpy.types)),
        "modules": modules(),
        "types": types(),
        "operators": operators(),
        "nodes": nodes(),
        "icons": sorted(item.identifier for item in parameters["icon"].enum_items),
    }
    output = sys.argv[sys.argv.index("--") + 1]
    with gzip.open(output, "wt", encoding="utf-8") as file:
        json.dump(data, file, sort_keys=True)
    print("DUMPED", data["version"], {k: len(v) for k, v in data.items() if k != "version"})


main()
