#!/usr/bin/env python3
"""Build src/bpy_compat/api_index.json.gz.

usage: build_index.py STUB_DIR DUMP_DIR OUTPUT

STUB_DIR: one directory per Blender version with the unpacked fake-bpy-module
wheel (fetch_stubs.py). The stubs provide types and signatures.
DUMP_DIR: one X.Y.json.gz per version, written by dump_blender.py inside that
Blender. The dumps settle what really exists and add enum values, icons and
node sockets.

Every fact is stored as a bitmask: bit N is set when the fact is true in
versions[N]. Facts nobody could check count as true, so that a gap in the data
never turns into a false report.
"""
import ast
import gzip
import json
import re
import sys
from pathlib import Path

from fetch_stubs import FROM_LATEST

PACKAGES = (
    "aud bgl blf bmesh bpy bpy_extras gpu gpu_extras idprop imbuf mathutils "
    "nodeitems_utils rna_prop_ui"
).split()
COLLECTIONS = {"bpy_prop_collection", "bpy_prop_collection_idprop"}
SEQUENCES = {"list", "Sequence", "Iterable", "Iterator", "set", "KeysView", "ValuesView"}
# Context members that really are new; the others were only documented late.
NEW_IN_CONTEXT = {"temp_override", "strips", "selected_strips", "selected_editable_strips", "active_strip", "strip",
                  "strip_modifier", "sequencer_scene", "asset", "asset_library_reference", "selected_assets"}
# Nodes whose sockets depend on the scene, not only on the Blender version.
SCENE_DEPENDENT = {"CompositorNodeRLayers"}
# Lists like bake_items let scripts add sockets with any name.
OWN_SOCKETS = re.compile(r"_(items|slots)$")
# PEP 695 syntax (`class A[T](B)`, `type X = ...`) only parses on Python 3.12+.
GENERIC = re.compile(r"^(\s*(?:class|def)\s+\w+)\[[^\]\n]*\]", re.M)
TYPE_ALIAS = re.compile(r"^type (?=\w+ =)", re.M)
def fill_gaps(mask):
    """A name documented before and after a version was merely undocumented in it."""
    if not mask:
        return mask
    low = (mask & -mask).bit_length() - 1
    return (1 << mask.bit_length()) - (1 << low)


def clean(node, operator=False):
    """Fill gaps in the "m" (exists) and "p" (parameter) masks, recursively."""
    if "m" in node:
        node["m"] = fill_gaps(node["m"])
    if "p" in node:
        documented = 0
        for mask in node["p"].values():
            documented |= mask
        # A function without any documented parameter usually just lacks documentation.
        unknown = 0 if operator else node["m"] & ~documented
        node["p"] = {name: fill_gaps(mask | unknown) for name, mask in node["p"].items()}
    for attr in node.get("a", {}).values():
        clean(attr)


def parse(path):
    text = path.read_text(encoding="utf-8")
    return ast.parse(TYPE_ALIAS.sub("", GENERIC.sub(r"\1", text)))


def type_refs(node):
    """Class names an annotation can refer to; "*X" means "collection of X"."""
    if node is None or isinstance(node, ast.Constant):
        return set()
    if isinstance(node, ast.BinOp):
        return type_refs(node.left) | type_refs(node.right)
    if isinstance(node, ast.Subscript):
        base = node.value.attr if isinstance(node.value, ast.Attribute) else getattr(node.value, "id", "")
        if base == "tuple":
            refs = [type_refs(item) for item in getattr(node.slice, "elts", ())]
            return {"*" + ref for ref in refs[0]} if refs and refs.count(refs[0]) == len(refs) else set()
        if base in COLLECTIONS or base in SEQUENCES:
            return {"*" + ref for ref in type_refs(node.slice) if not ref.startswith("*")}
        return set()
    if isinstance(node, ast.Attribute):
        return {node.attr}
    if isinstance(node, ast.Name):
        return {node.id}
    return set()


class Builder:
    def __init__(self, versions):
        self.versions = versions
        self.symbols = {}
        self.types = {}

    @staticmethod
    def params(entry, func, bit):
        args = func.args
        params = entry.setdefault("p", {})
        for arg in args.posonlyargs + args.args + args.kwonlyargs:
            if arg.arg not in ("self", "cls"):
                params[arg.arg] = params.get(arg.arg, 0) | bit
        if args.kwarg:
            entry["kw"] = entry.get("kw", 0) | bit

    @staticmethod
    def types_of(entry, annotation, bit, known):
        refs = sorted(r for r in type_refs(annotation) if r.lstrip("*") in known or r == "Self")
        if refs:
            key = "|".join(refs)
            table = entry.setdefault("t", {})
            table[key] = table.get(key, 0) | bit

    def add_class(self, node, bit, known):
        entry = self.types.setdefault(node.name, {"m": 0, "b": {}, "a": {}})
        entry["m"] |= bit
        for base in node.bases:
            if isinstance(base, ast.Subscript):
                name = getattr(base.value, "id", None)
                if name in COLLECTIONS:
                    for ref in type_refs(base.slice):
                        if ref in known:
                            items = entry.setdefault("i", {})
                            items[ref] = items.get(ref, 0) | bit
            else:
                name = base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", None)
            if name in known:
                entry["b"][name] = entry["b"].get(name, 0) | bit
        for item in node.body:
            if isinstance(item, ast.FunctionDef):
                attr = entry["a"].setdefault(item.name, {"m": 0})
                attr["m"] |= bit
                decorators = {getattr(d, "id", getattr(d, "attr", "")) for d in item.decorator_list}
                self.types_of(attr, item.returns, bit, known)
                if not decorators & {"property", "setter"}:
                    self.params(attr, item, bit)
            elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                attr = entry["a"].setdefault(item.target.id, {"m": 0})
                attr["m"] |= bit
                self.types_of(attr, item.annotation, bit, known)

    def add_version(self, index, root):
        bit = 1 << index
        modules = []
        for package in PACKAGES:
            base = root / (package + "-stubs")
            for path in sorted(base.rglob("__init__.pyi")) if base.is_dir() else ():
                name = ".".join((package,) + path.parent.relative_to(base).parts)
                if "stub_internal" not in name:
                    modules.append((name, parse(path)))
        known = {n.name for name, tree in modules for n in tree.body
                 if name == "bpy.types" and isinstance(n, ast.ClassDef)}
        for name, tree in modules:
            self.symbols.setdefault(name, {"m": 0})["m"] |= bit
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    label = node.name
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    label = node.target.id
                else:
                    continue
                entry = self.symbols.setdefault(name + "." + label, {"m": 0})
                entry["m"] |= bit
                if isinstance(node, ast.FunctionDef):
                    self.params(entry, node, bit)
                    self.types_of(entry, node.returns, bit, known)
                elif isinstance(node, ast.AnnAssign):
                    self.types_of(entry, node.annotation, bit, known)
                elif name.startswith("bpy.ops."):
                    # Operators are callable classes; __new__ holds their properties.
                    for item in node.body:
                        if isinstance(item, ast.FunctionDef) and item.name == "__new__":
                            self.params(entry, item, bit)
                elif name == "bpy.types":
                    self.add_class(node, bit, known)
        print(self.versions[index], len(modules), "modules", len(known), "types")


class Dumps:
    """Merge what the real Blenders reported into the index."""

    def __init__(self, folder, versions, builder):
        self.symbols, self.types = builder.symbols, builder.types
        self.dumps = {}
        self.node_types = {}                # what nodes.new() accepts, including old names
        for index, version in enumerate(versions):
            path = folder / f"{version}.json.gz"
            if path.is_file():
                with gzip.open(path, "rt", encoding="utf-8") as file:
                    self.dumps[index] = json.load(file)
        self.everything = (1 << len(versions)) - 1
        self.unverified = self.everything
        for index in self.dumps:
            self.unverified &= ~(1 << index)
        self.oldest = 1 << min(self.dumps)

    def older(self, mask):
        """Versions nobody checked: assume what the oldest checked version says."""
        return mask | self.unverified if mask & self.oldest else mask

    def mark(self, table, key, bit, create=True):
        """Record that table[key] exists."""
        if key not in table:
            if not create:
                return None
            table[key] = {"m": 0}
        table[key]["m"] = self.older(table[key]["m"] | bit)
        return table[key]

    def mark_params(self, entry, params, bit):
        known = entry.setdefault("p", {})
        for name in params:
            known[name] = self.older(known.get(name, 0) | bit)

    def merge(self):
        for index, dump in self.dumps.items():
            bit = 1 << index
            for module, names in dump["modules"].items():
                self.mark(self.symbols, module, bit)
                for name in names:
                    self.mark(self.symbols, f"{module}.{name}", bit, create=False)
            nodes = {name for name in dump["names"] if re.match("(Shader|Geometry|Compositor|Texture|Function)Node", name)}
            for name in nodes | set(dump["nodes"]):
                self.node_types[name] = self.older(self.node_types.get(name, 0) | bit)
            for name in dump["names"]:
                self.mark(self.symbols, "bpy.types." + name, bit)
                self.mark(self.types, name, bit, create=False)
            for name, params in dump["operators"].items():
                self.mark(self.symbols, "bpy.ops." + name.split(".")[0], bit)
                self.mark_params(self.mark(self.symbols, "bpy.ops." + name, bit), params, bit)
            for name, info in dump["types"].items():
                self.merge_type(name, info, dump["types"], bit)
        self.enums()

    def merge_type(self, name, info, all_types, bit):
        if name not in self.types:
            self.types[name] = {"m": 0, "b": {}, "a": {}}
        entry = self.types[name]
        entry["m"] = self.older(entry["m"] | bit)
        inherited = set()
        for base in info["bases"]:
            if base in all_types:
                inherited |= set(all_types[base]["properties"]) | set(all_types[base]["functions"])
        parent = next((b for b in info["bases"] if b in all_types), None)
        if parent and parent != name:
            entry["b"][parent] = self.older(entry["b"].get(parent, 0) | bit)
        for attr in info["members"]:
            self.mark(entry["a"], attr, bit, create=False)
        for attr in info["properties"]:
            member = self.mark(entry["a"], attr, bit, create=attr not in inherited)
            ref = info["refs"].get(attr)
            if member and ref and not any(mask & bit for mask in member.get("t", {}).values()):
                table = member.setdefault("t", {})
                table[ref] = table.get(ref, 0) | bit
        for attr, params in info["functions"].items():
            member = self.mark(entry["a"], attr, bit, create=attr not in inherited)
            if member:
                self.mark_params(member, params, bit)

    def varying(self, lists):
        """{value: mask} for the values that some versions lack. `lists` maps index -> values."""
        unknown = self.everything
        for index in lists:
            unknown &= ~(1 << index)
        masks = {}
        for index, values in lists.items():
            for value in values:
                masks[value] = masks.get(value, 0) | 1 << index
        if min(lists) == min(self.dumps):
            unknown &= ~self.unverified         # they follow the oldest checked version
        masks = {value: self.older(fill_gaps(mask)) | unknown for value, mask in sorted(masks.items())}
        return {value: mask for value, mask in masks.items() if mask != self.everything}

    def enums(self):
        collected = {}
        for index, dump in self.dumps.items():
            for name, info in dump["types"].items():
                for attr, items in info["properties"].items():
                    if items and items != ["UNSPECIFIED"]:          # depends on the object: Action.id_root in 4.3
                        collected.setdefault(("types", name, attr, None), {})[index] = items
                for func, params in info["functions"].items():
                    for param, items in params.items():
                        if items:
                            collected.setdefault(("types", name, func, param), {})[index] = items
            for name, params in dump["operators"].items():
                for param, items in params.items():
                    if items:
                        collected.setdefault(("symbols", "bpy.ops." + name, None, param), {})[index] = items
        for (kind, name, attr, param), lists in collected.items():
            values = self.varying(lists)
            if not values:
                continue
            entry = self.symbols[name] if kind == "symbols" else self.types[name]["a"].get(attr)
            if entry is None:
                continue                    # inherited: stored on the class that defines it
            if param is None:
                entry["e"] = values
            elif param != "icon":           # icons have a table of their own
                entry.setdefault("pe", {})[param] = values

    def known_icons(self):
        return sorted({name for dump in self.dumps.values() for name in dump["icons"]})

    def icons(self):
        return self.varying({index: dump["icons"] for index, dump in self.dumps.items()})

    def sockets(self):
        result = {}
        for direction in ("inputs", "outputs"):
            nodes = {}
            for index, dump in self.dumps.items():
                for node, sides in dump["nodes"].items():
                    if node in SCENE_DEPENDENT or any(map(OWN_SOCKETS.search, self.types.get(node, {}).get("a", ()))):
                        continue
                    nodes.setdefault(node, {})[index] = sides[direction]
            for node, lists in nodes.items():
                values = self.varying(lists)
                if values:
                    result.setdefault(node, {})[direction] = values
        return result


def drop_unreleased(builder, dumps, versions):
    """Remove additions of the next release that development stubs already list.

    A name is dropped when neither the real Blender nor the release before it
    has it. Other differences are real names that cannot be seen from a script,
    such as context members that only exist in some editors.
    """
    for index, version in enumerate(versions):
        if version not in FROM_LATEST or index not in dumps.dumps:
            continue
        dump, bit, before = dumps.dumps[index], 1 << index, 1 << (index - 1)
        operators = {"bpy.ops." + name: params for name, params in dump["operators"].items()}
        for symbol, entry in builder.symbols.items():
            if symbol.startswith("bpy.ops.") and symbol.count(".") == 3:
                real = operators.get(symbol)
                if real is None and not entry["m"] & before:
                    entry["m"] &= ~bit
                for param, mask in entry.get("p", {}).items():
                    if real is not None and param not in real and not mask & before:
                        entry["p"][param] = mask & ~bit
            elif symbol.startswith("bpy.types."):
                if symbol[10:] not in dump["names"] and not entry["m"] & before:
                    entry["m"] &= ~bit
        for name, entry in builder.types.items():
            info = dump["types"].get(name)
            for attr, member in entry["a"].items() if info else ():
                known = attr in info["members"] or attr in info["properties"] or attr in info["functions"]
                if not known and not member["m"] & before:
                    member["m"] &= ~bit


def document_late(builder, versions):
    """Names that worked long before the documentation listed them.

    Members of the context cannot be looked up in Blender, because most exist only in some editors.
    """
    for name, entry in builder.types["Context"]["a"].items():
        if name not in NEW_IN_CONTEXT and entry["m"]:
            entry["m"] |= (entry["m"] & -entry["m"]) - 1
    # The base class of all properties is as old as Blender's Python API.
    everything = (1 << len(versions)) - 1
    base = builder.types["bpy_prop"]
    for entry in (base, *base["a"].values()):
        entry["m"] = everything
    for info in builder.types.values():
        if "bpy_prop" in info["b"]:
            info["b"]["bpy_prop"] = info["m"]


def main():
    stubs, dump_dir, output = map(Path, sys.argv[1:4])
    versions = sorted((p.name for p in stubs.iterdir() if re.fullmatch(r"\d+\.\d+", p.name)),
                      key=lambda v: tuple(map(int, v.split("."))))
    builder = Builder(versions)
    for index, version in enumerate(versions):
        builder.add_version(index, stubs / version)
    dumps = Dumps(dump_dir, versions, builder)
    dumps.merge()
    drop_unreleased(builder, dumps, versions)
    document_late(builder, versions)
    # The stubs kept the old name of this type.
    old = (1 << versions.index("5.0")) - 1
    builder.types["Context"]["a"]["annotation_data"]["t"] = {"GreasePencil": old, "Annotation": dumps.everything & ~old}
    for name, entry in (*builder.symbols.items(), *builder.types.items()):
        clean(entry, operator=name.startswith("bpy.ops."))
    data = {"versions": versions, "verified": [versions[i] for i in dumps.dumps], "symbols": builder.symbols,
            "types": builder.types, "icons": dumps.icons(), "known_icons": dumps.known_icons(),
            "sockets": dumps.sockets(),
            "nodes": {name: fill_gaps(mask) for name, mask in dumps.node_types.items()}}
    raw = json.dumps(data, separators=(",", ":")).encode()
    output.write_bytes(gzip.compress(raw, 9, mtime=0))
    print(f"{len(builder.symbols)} symbols, {len(builder.types)} types, {len(data['sockets'])} nodes, "
          f"{output.stat().st_size // 1024} KiB; checked with real Blender: {' '.join(data['verified'])}")


if __name__ == "__main__":
    main()
