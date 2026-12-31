import re
import unittest

from bpy_compat.api import Api
from bpy_compat.hints import HINTS, REMOVED_IN_2_80, SOCKET_HINTS
from bpy_compat.lookup import lookup

NAME = re.compile(r"\b(?:bpy\.ops\.\w+\.\w+|[A-Z][A-Za-z]+\.\w+)|'([A-Z]+_[A-Z_]+)'")


class Hints(unittest.TestCase):
    def test_old_names_are_gone_and_new_names_exist(self):
        api = Api.load()
        newest = 1 << len(api.names) - 1

        def mask(name):
            found = lookup(api, name)
            self.assertEqual(len(found), 1, name)
            return found[0][1]

        for old, hint in HINTS.items():
            gone = mask(re.sub(r"icon '(\w+)'", r"\1", old))
            if old != "numpy.bool":         # came back with another meaning
                self.assertFalse(gone & newest, f"{old} still exists")
            for match in NAME.finditer(hint):
                new = match[1] or match[0]
                self.assertTrue(mask(new) & newest, f"{new}, suggested for {old}")

    def test_names_removed_in_2_80(self):
        api = Api.load()
        newest = 1 << len(api.names) - 1
        for old, hint in REMOVED_IN_2_80.items():
            with self.subTest(old):
                self.assertFalse(lookup(api, old))
                for new in re.findall(r"bpy\.(?:ops|types|utils)\.\w+(?:\.\w+)?|\b[A-Z]\w+\.\w+", hint):
                    self.assertTrue(lookup(api, new) and lookup(api, new)[0][1] & newest, new)

    def test_sockets(self):
        api = Api.load()
        newest = 1 << len(api.names) - 1
        for (node, old), hint in SOCKET_HINTS.items():
            sockets = api.sockets[node]["inputs"]
            self.assertFalse(sockets[old] & newest, old)
            new = re.search(r"'(.+)'", hint)[1]
            self.assertTrue(sockets.get(new, newest) & newest, new)


if __name__ == "__main__":
    unittest.main()
