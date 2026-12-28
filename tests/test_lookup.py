import unittest

from bpy_compat.api import Api
from bpy_compat.lookup import lookup, similar
from test_cli import run


class Lookup(unittest.TestCase):
    def label(self, name):
        api = Api.load()
        return {found: api.label(mask) for found, mask, _ in lookup(api, name)}

    def test_full_names(self):
        for name, versions in {
            "bgl": "2.83-4.5",
            "Scene.node_tree": "2.83-4.5",
            "bpy.ops.export_mesh.stl": "2.83-4.1",
            "blf.size(dpi)": "2.83-3.6",
            "Object": "2.83-5.3",
            "ShaderNodeTree.inputs": "2.83-3.6",         # inherited
        }.items():
            self.assertEqual(self.label(name), {name: versions})
        self.assertEqual(self.label("bpy.types.Scene.node_tree"), {"Scene.node_tree": "2.83-4.5"})
        self.assertEqual(self.label("bpy.ops.mesh.primitive_cube_add()"), {"bpy.ops.mesh.primitive_cube_add": "2.83-5.3"})

    def test_last_part_only(self):
        self.assertEqual(self.label("use_auto_smooth"), {"Mesh.use_auto_smooth": "2.83-4.0"})
        self.assertEqual(self.label("Specular"), {"ShaderNodeBsdfPrincipled input 'Specular'": "2.83-3.6"})
        self.assertGreater(len(self.label("name")), 40)

    def test_unknown(self):
        for name in ("", ".", "()", "Scene.node_tre", "nothing.at.all", "blf.size(nothing)", "a(b)(c)"):
            self.assertEqual(self.label(name), {})
        self.assertIn("Scene.node_tree", similar(Api.load(), "Scene.node_tre"))

    def test_command_line(self):
        code, out, _ = run("--lookup", "Scene.node_tree")
        self.assertEqual((code, out), (0, "Scene.node_tree: 2.83-4.5; since 5.0 use Scene.compositing_node_group\n"))
        code, out, err = run("--lookup", "Scene.node_tre")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("similar: Scene.node_tree", err)
        self.assertIn("more; use a longer name", run("--lookup", "name")[1])


if __name__ == "__main__":
    unittest.main()
