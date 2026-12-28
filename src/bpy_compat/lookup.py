"""Answers "in which Blender versions does this name exist?"."""
import difflib
import re

from .hints import HINTS, SOCKET_HINTS

LIMIT = 40


def lookup(api, name):
    """[(full name, mask, replacement hint or "")] for everything called `name`.

    `name` is a full name (bpy.ops.mesh.primitive_cube_add, Scene.node_tree, bpy.types.Scene.node_tree), a name with
    a parameter (blf.size(dpi)) or just the last part (use_auto_smooth, Specular).
    """
    name = name.strip()
    call = re.fullmatch(r"([\w.]+)\((\w*)\)", name)
    if call and call[2]:
        mask = _parameter(api, *call.groups())
        return [(name, mask, HINTS.get(name, ""))] if mask else []
    name = (call[1] if call else name).strip(".")
    if not name:
        return []
    if name in api.symbols:
        return [(name, api.symbols[name]["m"], HINTS.get(name, ""))]
    short = name[len("bpy.types."):] if name.startswith("bpy.types.") else name
    if short in api.types:
        return [(short, api.types[short]["m"], HINTS.get(short, ""))]
    if "." in short:
        owner, attr = short.rsplit(".", 1)
        mask = 0
        for m, _ in api.member(owner, attr):
            mask |= m
        return [(short, mask, _member_hint(api, owner, attr))] if mask else []
    return sorted(_anywhere(api, short))


def similar(api, name):
    """Known full names that look like `name`."""
    name = name.strip().replace("bpy.types.", "")
    owner, _, attr = name.rpartition(".")
    if owner in api.types:
        known = {a for base in api._lineage(owner) for a in api.types[base]["a"]}
        return [f"{owner}.{a}" for a in difflib.get_close_matches(attr, sorted(known), 5)]
    return difflib.get_close_matches(name, [*api.symbols, *api.types], 5)


def _parameter(api, function, parameter):
    entry = api.symbols.get(function)
    if entry is None:
        owner, _, attr = function.replace("bpy.types.", "").rpartition(".")
        entries = [entry for _, entry in api.member(owner, attr)]
    else:
        entries = [entry]
    mask = 0
    for entry in entries:
        mask |= entry.get("p", {}).get(parameter, 0)
    return mask


def _member_hint(api, owner, attr):
    return next((HINTS[f"{base}.{attr}"] for base in api._lineage(owner) if f"{base}.{attr}" in HINTS), "")


def _anywhere(api, name):
    for type_name, info in api.types.items():
        if name in info["a"]:
            mask = info["a"][name]["m"] & info["m"]
            if mask:
                yield f"{type_name}.{name}", mask, HINTS.get(f"{type_name}.{name}", "")
    for symbol, info in api.symbols.items():
        if symbol.endswith("." + name):
            yield symbol, info["m"], HINTS.get(symbol, "")
    for node, sides in api.sockets.items():
        for side, sockets in sides.items():
            if name in sockets:
                yield f"{node} {side[:-1]} '{name}'", sockets[name], SOCKET_HINTS.get((node, name), "")
    if name in api.icons:
        yield f"icon '{name}'", api.icons[name], HINTS.get(f"icon '{name}'", "")
