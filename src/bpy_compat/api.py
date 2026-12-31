"""Read-only access to the bundled Blender API index.

Availability is a bitmask: bit N is set when something exists in versions[N].
"""
import gzip
import json
from functools import lru_cache
from pathlib import Path

from . import external

INDEX = Path(__file__).with_name("api_index.json.gz")


class Api:
    def __init__(self, data):
        self.versions = [tuple(map(int, v.split("."))) for v in data["versions"]]
        self.names = data["versions"]
        self.icons = data["icons"]          # only those missing somewhere
        self.known_icons = frozenset(data["known_icons"])       # all that ever existed
        self.sockets = data["sockets"]      # likewise
        self.nodes = data["nodes"]          # what nodes.new() accepts
        self.all = (1 << len(self.names)) - 1
        self.symbols = {**data["symbols"], **external.symbols(self)}
        self.types = {**data["types"], **external.types(self)}
        self._subclasses = {}
        for name, entry in self.types.items():
            for base in entry["b"]:
                self._subclasses.setdefault(base, set()).add(name)

    @classmethod
    @lru_cache(maxsize=None)
    def load(cls):
        with gzip.open(INDEX, "rt", encoding="utf-8") as file:
            return cls(json.load(file))

    def select(self, minimum=None, maximum=None, exclusive_max=None):
        """Mask of known versions inside the given (major, minor) limits."""
        mask = 0
        for i, version in enumerate(self.versions):
            if minimum and version < minimum[:2]:
                continue
            if maximum and version > maximum[:2]:
                continue
            if exclusive_max and version + (0,) >= tuple(exclusive_max):
                continue
            mask |= 1 << i
        return mask

    def label(self, mask):
        """Human readable form of a mask, for example "4.1-4.3, 5.0"."""
        parts, start = [], None
        for i in range(len(self.names) + 1):
            present = mask >> i & 1
            if present and start is None:
                start = i
            elif not present and start is not None:
                first, last = self.names[start], self.names[i - 1]
                parts.append(first if first == last else f"{first}-{last}")
                start = None
        return ", ".join(parts)

    @lru_cache(maxsize=None)
    def _lineage(self, type_name):
        """{class: mask} for the type and everything it inherits from."""
        result, queue = {}, [(type_name, self.all)]
        while queue:
            name, mask = queue.pop()
            entry = self.types.get(name)
            if entry is None:
                continue
            mask &= entry["m"]
            if mask & ~result.get(name, 0):
                result[name] = result.get(name, 0) | mask
                queue += [(base, mask & m) for base, m in entry["b"].items()]
        return result

    @lru_cache(maxsize=None)
    def member(self, type_name, attr):
        """[(mask, entry)] for every definition of `attr` reachable from the type."""
        found = []
        for name, mask in self._lineage(type_name).items():
            entry = self.types[name]["a"].get(attr)
            if entry and entry["m"] & mask:
                found.append((entry["m"] & mask, entry))
        return found

    @lru_cache(maxsize=None)
    def subclass_mask(self, type_name, attr):
        """Versions in which a subclass defines `attr`: the value may be one of those."""
        mask, seen, queue = 0, set(), [type_name]
        while queue:
            for sub in self._subclasses.get(queue.pop(), ()):
                if sub not in seen:
                    seen.add(sub)
                    queue.append(sub)
                    entry = self.types[sub]["a"].get(attr)
                    mask |= entry["m"] & self.types[sub]["m"] if entry else 0
        return mask

    @lru_cache(maxsize=None)
    def attribute_mask(self, attr):
        """Versions in which any type has an attribute with this name."""
        mask = 0
        for info in self.types.values():
            if attr in info["a"]:
                mask |= info["a"][attr]["m"] & info["m"]
        return mask

    @lru_cache(maxsize=None)
    def item_types(self, type_name):
        """{element type: mask} for a collection type."""
        result = {}
        for name, mask in self._lineage(type_name).items():
            for ref, m in self.types[name].get("i", {}).items():
                if m & mask:
                    result[ref] = result.get(ref, 0) | m & mask
        return result
