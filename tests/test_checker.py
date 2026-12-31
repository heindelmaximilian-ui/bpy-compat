import contextlib
import io
import json
import tempfile
import textwrap
import unittest
from pathlib import Path

from bpy_compat.api import Api
from bpy_compat.checker import UNMISTAKABLE, check_sources
from bpy_compat.cli import main

API = Api.load()


def symbols(code, minimum=(3, 6), maximum=(5, 2), unsure=False, **files):
    sources = {"addon.py": textwrap.dedent(code)}
    sources.update({name + ".py": textwrap.dedent(text) for name, text in files.items()})
    issues, errors = check_sources(API, sources, API.select(minimum, maximum), unsure)
    assert not errors, errors
    return [issue.symbol for issue in issues]


class Detects(unittest.TestCase):
    def check(self, code, *expected, **kwargs):
        self.assertEqual(symbols(code, **kwargs), list(expected))

    def test_icons_that_never_existed(self):
        self.check("""
            def draw(self, context):
                self.layout.label(text="", icon="GAME")
                self.layout.label(text="", icon="CHECKMARK")
                self.layout.label(text="", icon="NOPE" if context.object else "ERROR")
            """, "icon 'GAME'", "icon 'NOPE'")

    def test_python_modules_that_newer_blenders_lack(self):
        code = "import imp\nfrom distutils.util import strtobool\nimport importlib\n"
        self.check(code, "imp", "distutils")
        self.check(code, maximum=(5, 0))
        self.check("import cgi\n", cgi="")                       # the add-on's own module
        self.check("", setup="from distutils.core import setup\n")
        self.check("from . import cgi\nfrom .imp import x\n")
        self.check("try:\n    import imp\nexcept ImportError:\n    imp = None\n")
        self.check("""
            import sys
            if sys.version_info < (3, 12):
                import imp
            if sys.version_info[:2] >= (3, 11) and sys.version_info.minor > 11:
                import imp
            """, "imp")

    def test_names_that_python_and_numpy_removed(self):
        self.check("""
            import collections
            import numpy as np
            from collections import Mapping, OrderedDict
            a = np.zeros(3, dtype=np.float)
            b = np.zeros(3, dtype=np.float64) * np.NaN + np.nan
            if hasattr(np, "float_"):
                c = np.float_(1)
            isinstance(b, collections.Iterable)
            """, "collections.Mapping", "numpy.float", "numpy.NaN", "collections.Iterable", minimum=(3, 0))
        self.check("import numpy\nnumpy.bool(1)\n", minimum=(5, 1))

    def test_uv_selection(self):
        self.check("""
            import bmesh
            def run(mesh):
                bm = bmesh.from_edit_mesh(mesh)
                uv = bm.loops.layers.uv.verify()
                other = bm.loops.layers.uv["UVMap"]
                color = bm.loops.layers.color.active
                for face in bm.faces:
                    face.select = True
                    for loop in face.loops:
                        loop[uv].uv.x = 1
                        loop[uv].select = True
                        data = loop[other]
                        data.select_edge = True
                        loop[color].select = 1
            """, "BMLoopUV.select", "BMLoopUV.select_edge")

    def test_enum_values_in_lower_case(self):
        self.check("""
            import bpy
            bpy.context.scene.render.engine = 'cycles'
            bpy.ops.object.mode_set(mode='sculpt_curves')
            """, "RenderSettings.engine = 'cycles'", "bpy.ops.object.mode_set(mode) = 'sculpt_curves'")

    def test_names_that_never_existed(self):
        code = """
            import bpy
            bpy.types.Scene.mine = bpy.props.IntProperty()
            scene = bpy.context.scene
            scene.mine = scene.make_it_nice
            """
        self.check(code)
        self.check(code, "Scene.make_it_nice", unsure=True)

    def test_both_branches_of_a_choice(self):
        self.check("""
            import bpy
            new = bpy.app.version >= (4, 2, 0)
            render = bpy.context.scene.render
            render.engine = "BLENDER_EEVEE_NEXT" if new else "BLENDER_EEVEE"
            """, "render engine 'BLENDER_EEVEE_NEXT'")

    def test_choice_among_known_values(self):
        self.check("""
            import bpy
            render = bpy.context.scene.render
            known = [item.identifier for item in render.bl_rna.properties["engine"].enum_items]
            render.engine = "BLENDER_EEVEE" if "BLENDER_EEVEE" in known else "BLENDER_EEVEE_NEXT"
            if "FFMPEG" in known:
                render.image_settings.file_format = "FFMPEG"
            if "BLENDER_EEVEE_NEXT" in known:
                render.engine = "BLENDER_EEVEE_NEXT"
            else:
                render.engine = "BLENDER_EEVEE"
            """)

    def test_hasattr_is_always_true_for_operators(self):
        self.check("""
            import bpy
            if hasattr(bpy.ops.wm, "stl_export"):
                bpy.ops.wm.stl_export()
            else:
                bpy.ops.export_mesh.stl()
            """, "bpy.ops.wm.stl_export")
        self.check("""
            import bpy
            if "stl_export" in dir(bpy.ops.wm):
                bpy.ops.wm.stl_export()
            else:
                bpy.ops.export_mesh.stl()
            """)

    def test_conditions_without_a_name(self):
        self.check("""
            import bpy
            def f(*names):
                if not names.count():
                    pass
                if "x" in dir():
                    pass
                if not bpy.context.scene.items():
                    pass
                if hasattr() or not hasattr(bpy.ops):
                    pass
            """)

    def test_question_in_a_function(self):
        self.check("""
            import bpy
            def is_layered(action):
                \"\"\"Blender 4.4+\"\"\"
                return hasattr(action, "slots") and hasattr(action, "layers")
            def is_new(scene):
                return hasattr(scene, "compositing_node_group")
            def tree_of(scene: bpy.types.Scene):
                if is_new(scene):
                    return scene.compositing_node_group
                return scene.node_tree
            def slots_of(action: bpy.types.Action):
                if not is_layered(action):
                    return action.fcurves
                return action.slots
            def wrong(scene: bpy.types.Scene):
                return scene.node_tree
            """, "Scene.node_tree")

    def test_getattr_kept_in_a_dictionary(self):
        self.check("""
            import bpy
            settings = bpy.context.scene.render.image_settings
            saved = {"media": getattr(settings, "media_type", None), "format": settings.file_format}
            if saved["media"] is not None:
                settings.media_type = "VIDEO"
            if saved["format"] is not None:
                settings.media_type = "IMAGE"
            """, "ImageFormatSettings.media_type")

    def test_else_of_unknown_object(self):
        self.check("""
            import bpy
            def setup(scene):
                if hasattr(scene, "compositing_node_group"):
                    tree = scene.compositing_node_group
                else:
                    tree = scene.node_tree
                    tree.nodes.new("CompositorNodeComposite")
            """)

    def test_operators_of_a_bundled_addon(self):
        self.check("import bpy\nbpy.ops.object.paste_transform()")

    def test_hasattr_on_a_class(self):
        self.check("""
            import bpy
            def has_slots():
                return hasattr(bpy.types.Action, "slots")
            def curves(action: bpy.types.Action):
                if has_slots():
                    return action.layers
                return action.fcurves
            """, "Action.fcurves")
        self.check("""
            import bpy
            def curves(action: bpy.types.Action):
                if "slots" in bpy.types.Action.bl_rna.properties:
                    return action.layers
                return action.slots if hasattr(bpy.types.Object, "children_recursive") else None
            """, "Action.slots")

    def test_copied_properties(self):
        self.check("""
            import bpy
            bpy.types.Object.level = bpy.props.IntProperty()
            def update(self, context):
                self["level"] = int(self.level)
            def read(context):
                return context.object.get("level", 0)
            """)

    def test_modifier_inputs(self):
        self.check("""
            import bpy
            def set_input(modifier: bpy.types.Modifier, name, value):
                properties = getattr(modifier, "properties", None)
                if properties is not None and hasattr(properties, "inputs"):
                    getattr(properties.inputs, name).value = value
                else:
                    modifier[name] = value
            def get_input(modifier: bpy.types.NodesModifier, name):
                return modifier[name]
            """, "modifier[...]")

    def test_registered_properties_as_items(self):
        code = """
            import bpy
            bpy.types.Object.size = bpy.props.IntProperty({})
            thing = bpy.context.object
            thing["size"], thing.get("size"), thing["other"], bpy.context.scene["size"]
            """
        self.check(code.format(""), "Object['size']")
        self.check(code.format("get=read"))            # stores the value itself
        self.check("""
            import bpy
            bpy.types.Scene.size = bpy.props.IntProperty()
            if bpy.app.version >= (5, 0, 0):
                del bpy.context.scene["size"]          # left behind by older versions
            """)

    def test_video_output(self):
        code = """
            import bpy
            def setup(settings):
                {}
                bpy.context.scene.render.image_settings.file_format = "FFMPEG"
            """
        self.check(code.format("pass"), "ImageFormatSettings.file_format = 'FFMPEG'")
        self.check(code.format("settings.media_type = 'VIDEO'"))

    def test_init_of_other_classes(self):
        self.check("""
            import bpy
            class Plain:
                def __init__(self):
                    pass
            class Settings(bpy.types.PropertyGroup):
                def __init__(self):
                    pass
            """, "class with __init__(self)")

    def test_node_types_on_unknown_objects(self):
        self.check("""
            import bpy
            def build(tree, shop):
                tree.nodes.new("ShaderNodeTexMusgrave")
                tree.nodes["Principled BSDF"].inputs["Specular"]
                shop.new("Group")
            """, "node type 'ShaderNodeTexMusgrave'", "ShaderNodeBsdfPrincipled input 'Specular'")

    def test_unmistakable_names(self):
        latest = API.select(minimum=(5, 2))
        for name, owner in UNMISTAKABLE.items():
            with self.subTest(name):
                self.assertEqual([t for t, info in API.types.items() if name in info["a"]], [owner])
                self.assertFalse(API.attribute_mask(name) & latest)
        code = """
            import bpy
            def f(thing):
                thing.shadow_method = "HASHED"
                thing.color_space
            """
        self.check(code, "Material.shadow_method")
        self.check(code + "class Own:\n                shadow_method = 1\n")
        self.check("""
            import bpy
            def f(bone, other):
                if hasattr(bone, "custom_shape_scale_xyz"):
                    pass
                else:
                    bone.custom_shape_scale = 1
                if hasattr(other, "custom_shape_scale_xyz"):
                    return
                other.custom_shape_scale = 1
            """, minimum=(2, 93))

    def test_annotated_names(self):
        code = """
            import bpy
            def f(strip: bpy.types.Sequence) -> None:
                other: bpy.types.Sequence = None
            """
        self.check(code, "bpy.types.Sequence")
        self.check("            from __future__ import annotations" + code)

    def test_attributes_of_the_own_class(self):
        self.check("""
            import bpy
            class Base:
                scene = None
                def __init__(self):
                    self.scene = bpy.context.scene
                    self.other = bpy.context.scene
            class Tool(Base):
                target: bpy.props.PointerProperty(type=bpy.types.Material)
                def run(self):
                    self.scene.node_tree
                    self.other.node_tree
                    self.target.shadow_method
            def change(tool):
                tool.other = 1
        """, "Scene.node_tree", "Material.shadow_method")

    def test_type_argument_decides_the_class(self):
        self.check("import bpy\nbpy.data.node_groups.new('g', 'GeometryNodeTree').is_modifier",
                   "GeometryNodeTree.is_modifier")
        self.check("import bpy\nbpy.data.node_groups.new('g', kind).is_modifier")

    def test_names_given_as_text(self):
        for line, *expected in (
            ("layout.prop(scene.eevee, 'use_bloom')", "SceneEEVEE.use_bloom"),
            ("layout.row().prop(data=scene.eevee, property='use_bloom')", "SceneEEVEE.use_bloom"),
            ("layout.prop_search(self, 'x', obj.pose, 'bone_groups')", "Pose.bone_groups"),
            ("layout.operator('export_mesh.stl')", "bpy.ops.export_mesh.stl"),
            ("layout.menu('TIME_MT_editor_menus')", "bpy.types.TIME_MT_editor_menus"),
            ("bpy.ops.wm.call_menu(name='TIME_MT_editor_menus')", "bpy.types.TIME_MT_editor_menus"),
            ("obj.keyframe_insert('cycles_visibility')", "Object.cycles_visibility"),
            ("obj.keyframe_insert('my_property')",),
            ("scene.driver_add('eevee.use_bloom')", "SceneEEVEE.use_bloom"),
            ("getattr(scene.eevee, 'use_bloom')", "SceneEEVEE.use_bloom"),
            ("setattr(scene.eevee, 'use_bloom', True)", "SceneEEVEE.use_bloom"),
            ("getattr(scene.eevee, 'use_bloom', None)",),
            ("op = layout.operator('wm.alembic_export')\n    op.visible_objects_only = True",
             "bpy.ops.wm.alembic_export(visible_objects_only)"),
        ):
            with self.subTest(line):
                self.check("import bpy\ndef draw(self, context):\n    layout = self.layout\n    obj = context.object\n"
                           "    scene = context.scene\n    " + line, *expected)

    def test_versions_nobody_checked_follow_the_oldest_checked_one(self):
        code = "import bpy\nnode = bpy.context.material.node_tree.nodes['Principled BSDF']\nnode.inputs['Coat Weight']"
        issues, _ = check_sources(API, {"x.py": code}, API.all)
        self.assertIn("(available: 4.0-", issues[0].message)

    def test_empty_operator_name(self):
        self.check("import bpy\nclass Base:\n    bl_idname = ''\nbpy.context.scene.node_tree", "Scene.node_tree")

    def test_types_pass_through_own_functions(self):
        self.check("""
            import bpy
            def active():
                return bpy.context.scene
            def bloom(settings):
                settings.use_bloom = True
            bloom(active().eevee)
            for i, scene in enumerate(bpy.data.scenes):
                bloom(scene.eevee)
            """, "SceneEEVEE.use_bloom")
        self.check("""
            import bpy
            def smooth(thing):
                thing.materials.new("x").node_tree.color_space
                thing.loops[0].normal
                thing.has_bevel_weight_edge
            smooth(bpy.data.meshes[0])
            smooth(unknown)
            """)
        self.check("import bpy\nmesh = bpy.data.meshes[0].copy()\nmesh.use_auto_smooth", "Mesh.use_auto_smooth")

    def test_removed_module(self):
        self.check("import bgl", "bgl")
        self.check("import bgl", maximum=(4, 5))

    def test_removed_operator(self):
        self.check("import bpy\nbpy.ops.export_mesh.stl(filepath='x')", "bpy.ops.export_mesh.stl")

    def test_attribute_through_context(self):
        self.check("import bpy\nbpy.context.scene.node_tree", "Scene.node_tree")

    def test_attribute_through_variables_and_loops(self):
        self.check("""
            import bpy
            mats = bpy.data.meshes
            for mesh in mats:
                mesh.use_auto_smooth = True
            """, "Mesh.use_auto_smooth")

    def test_attribute_through_collection_method(self):
        self.check("import bpy\na = bpy.data.actions.new('x')\na.fcurves", "Action.fcurves")
        self.check("import bpy\na = bpy.data.actions['x']\na.fcurves", "Action.fcurves")
        self.check("import bpy\na = bpy.data.actions.get('x')\na.fcurves", "Action.fcurves")

    def test_context_argument_and_annotation(self):
        self.check("def f(self, context):\n    context.scene.node_tree", "Scene.node_tree")
        self.check("import bpy\ndef f(m: bpy.types.Mesh):\n    m.calc_normals_split()", "Mesh.calc_normals_split")

    def test_from_import(self):
        self.check("from bpy.types import ActionFCurves", "bpy.types.ActionFCurves")

    def test_removed_parameter(self):
        self.check("import blf\nblf.size(0, 12, 72)", "blf.size(dpi)")

    def test_context_override(self):
        self.check("import bpy\no = bpy.context.copy()\nbpy.ops.object.delete(o)", "bpy.ops.object.delete(override)")

    def test_shader_and_engine_names(self):
        self.check("import gpu\ngpu.shader.from_builtin('3D_UNIFORM_COLOR')", "built-in shader '3D_UNIFORM_COLOR'")
        self.check("import bpy\nbpy.context.scene.render.engine = 'BLENDER_EEVEE_NEXT'",
                   "render engine 'BLENDER_EEVEE_NEXT'")

    def test_api_newer_than_minimum(self):
        self.check("import bpy\nbpy.app.online_access", "bpy.app.online_access")
        self.check("import bpy\nbpy.app.online_access", minimum=(4, 2))


    def test_narrowing(self):
        self.check("def f(self, context):\n    o = context.object\n    if o.type == 'MESH':\n        o.data.use_auto_smooth",
                   "Mesh.use_auto_smooth")
        self.check("""
            def f(context):
                for o in context.selected_objects:
                    if o is None or o.type != 'MESH':
                        continue
                    o.data.use_auto_smooth = True
            """, "Mesh.use_auto_smooth")
        self.check("import bpy\nx = foo()\nif isinstance(x, bpy.types.Action):\n    x.fcurves", "Action.fcurves")
        self.check("import bpy\n[o.data.use_auto_smooth for o in bpy.data.objects if o.type == 'MESH']",
                   "Mesh.use_auto_smooth")

    def test_annotations(self):
        self.check("import bpy\ndef get() -> 'bpy.types.Action | None': ...\nget().fcurves", "Action.fcurves")
        self.check("from typing import Optional\nfrom bpy.types import Mesh\n"
                   "def f(m: Optional[Mesh], ms: list[Mesh]):\n    m.use_auto_smooth\n    ms[0].calc_normals_split()",
                   "Mesh.use_auto_smooth", "Mesh.calc_normals_split")

    def test_attribute_paths(self):
        self.check("import bpy\nclass A:\n    def f(self):\n        self.s = bpy.context.scene\n        self.s.node_tree",
                   "Scene.node_tree")

    def test_node_sockets(self):
        for find in ("nodes.new('ShaderNodeBsdfPrincipled')", "nodes['Principled BSDF']", "nodes.get('Principled BSDF')",
                     "next((n for n in nodes if n.type == 'BSDF_PRINCIPLED'), None)"):
            with self.subTest(find):
                self.check(f"import bpy\nnodes = bpy.data.materials['x'].node_tree.nodes\nn = {find}\nn.inputs['Specular']",
                           "ShaderNodeBsdfPrincipled input 'Specular'")

    def test_enum_values(self):
        self.check("import bpy\nbpy.context.object.modifiers.new('x', 'GREASE_PENCIL_NOISE')",
                   "ObjectModifiers.new(type='GREASE_PENCIL_NOISE')")
        self.check("import bpy\nbpy.context.scene.render.image_settings.file_format = 'AVI_JPEG'",
                   "ImageFormatSettings.file_format = 'AVI_JPEG'")


class StaysQuiet(unittest.TestCase):
    def check(self, code, **files):
        self.assertEqual(symbols(code, **files), [])

    def test_version_guard(self):
        self.check("""
            import bpy
            def f(mesh: bpy.types.Mesh):
                if bpy.app.version < (4, 1, 0):
                    mesh.use_auto_smooth = True
                else:
                    mesh.set_sharp_from_angle(angle=1)
            """)

    def test_early_return(self):
        self.check("""
            import bpy
            def f(mesh: bpy.types.Mesh):
                if bpy.app.version >= (4, 1):
                    return
                mesh.use_auto_smooth = True
            """)

    def test_guard_forms(self):
        for guard in ("bpy.app.version[0] < 5", "bpy.app.version[:2] <= (4, 5)", "(5, 0, 0) > bpy.app.version",
                      "not bpy.app.version >= (5, 0, 0)", "x and bpy.app.version < (5, 0, 0)"):
            with self.subTest(guard):
                self.check(f"import bpy\nif {guard}:\n    bpy.context.scene.node_tree")
        self.check("import bpy\nx = bpy.context.scene.node_tree if bpy.app.version < (5, 0, 0) else None")

    def test_helper_functions(self):
        self.check("""
            import bpy
            def is_blender_5():
                "Newer than 5.0?"
                return bpy.app.version >= (5, 0, 0)
            def at_least(version):
                return bpy.app.version >= version
            if not is_blender_5():
                import bgl
            if not at_least((5, 0, 0)):
                import bgl
            """)

    def test_helper_with_strings_and_loops(self):
        self.check("""
            import bpy
            def is_version(text):
                wanted = text.split(".")
                for have, want in zip(bpy.app.version, wanted):
                    if have > int(want):
                        return True
                    if have < int(want):
                        return False
                return True
            def B500():
                return is_version("5.0.0")
            if B500():
                pass
            else:
                import bgl
            """)

    def test_cached_helper(self):
        self.check("""
            import bpy
            CACHE = {}
            def newer(version: str, test="GTE"):
                global CACHE
                key = f"{version}-{test}"
                if key in CACHE:
                    return CACHE[key]
                major, minor = version.split(".")
                result = False
                if test == "GTE" and bpy.app.version[0] * 1000 + bpy.app.version[1] >= int(major) * 1000 + int(minor):
                    result = True
                CACHE[key] = result
                return result
            if not newer("5.0"):
                import bgl
            """)

    def test_names_belong_to_their_file(self):
        self.check("import bpy\nOLD = bpy.app.version < (5, 0, 0)\nif OLD:\n    import bgl",
                   other="OLD = 3\nfor OLD in x:\n    pass")

    def test_operators_of_the_add_on(self):
        self.check("""
            import bpy
            class ImportStl(bpy.types.Operator):
                bl_idname = "import_mesh.stl"
            def draw(self, context):
                self.layout.operator("import_mesh.stl")
                bpy.ops.import_mesh.stl()
            """)

    def test_code_that_only_some_versions_reach(self):
        self.check("""
            import bpy
            def old(mesh):
                mesh.use_auto_smooth = True
            if bpy.app.version < (4, 1):
                old(bpy.context.object.data)
            """)
        self.check("import bpy\nif bpy.app.version < (5, 0):\n    from . import legacy", legacy="import bgl")
        self.check("import bpy\nif 'slots' not in bpy.types.Action.bl_rna.properties:\n    import bgl")
        self.check("""
            import re, bpy
            found = re.match(r"^(\\d\\.\\d?\\d)", bpy.app.version_string)
            if float(found.group(0)) < 5:
                import bgl
            """)
        self.check("if False:\n    import bgl")

    def test_hasattr_on_something_unknown(self):
        self.check("""
            import bpy
            def f(scene):
                if not hasattr(scene, "compositing_node_group"):
                    return
                bpy.data.node_groups[0].is_type_mesh
                bpy.context.preferences.themes[0].user_interface.panel_title
            """)

    def test_annotated_version_flag(self):
        self.check("""
            import bpy
            class Version:
                new_names: bool = bpy.app.version >= (4, 4, 0)
            editor = bpy.context.scene.sequence_editor
            strips = editor.strips if Version.new_names else editor.sequences
        """, minimum=(4, 2), maximum=(4, 5))

    def test_function_chosen_by_version(self):
        self.check("""
            import bpy
            NEW = bpy.app.version >= (4, 4, 0)
            def new(context):
                return context.scene.sequence_editor.strips
            def old(context):
                return context.scene.sequence_editor.sequences
            get_strips = new if NEW else old
        """, minimum=(4, 2), maximum=(4, 5))

    def test_helper_that_asks_a_local_name(self):
        self.check("""
            import bpy
            from functools import lru_cache
            @lru_cache(maxsize=1)
            def needs_compositor():
                scene = bpy.context.scene
                return not hasattr(scene, "eevee") or not hasattr(scene.eevee, "use_bloom")
            def enable():
                if needs_compositor():
                    pass
                else:
                    bpy.context.scene.eevee.use_bloom = True
        """)

    def test_result_of_getattr(self):
        for body in ("return s if s is not None else e.sequences",
                     "if s is None:\n        s = e.sequences\n    return s",
                     "if s:\n        return s\n    return e.sequences",
                     "if not s:\n        return e.sequences"):
            self.check("import bpy\ndef f(e: bpy.types.SequenceEditor):\n"
                       "    s = getattr(e, 'strips', None)\n    " + body)
        self.assertEqual(symbols("import bpy\ndef f(e: bpy.types.SequenceEditor):\n"
                                 "    s = getattr(e, 'strips', None)\n    if s:\n        e.sequences"),
                         ["SequenceEditor.sequences"])

    def test_version_flag_as_default(self):
        self.check("""
            import bpy
            OLD = bpy.app.version < (4, 4, 0)
            def f(e: bpy.types.SequenceEditor, old=OLD):
                if old:
                    return e.sequences
                return e.strips
        """, minimum=(4, 2), maximum=(4, 5))

    def test_sockets_added_by_the_script(self):
        self.check("""
            import bpy
            node = bpy.data.node_groups.new("g", "GeometryNodeTree").nodes.new("GeometryNodeBake")
            node.bake_items.new("GEOMETRY", "Geometry")
            node.inputs["Geometry"]
        """, minimum=(4, 2))

    def test_other_ways_to_ask_for_a_name(self):
        self.check("""
            import bpy
            if "select_edge_loop_multi" in dir(bpy.ops.mesh):
                bpy.ops.mesh.select_edge_loop_multi()
            else:
                bpy.ops.mesh.loop_multi_select(ring=False)
        """)
        self.check("""
            import bpy
            scene = bpy.context.scene
            if getattr(scene, "compositing_node_group", "missing") == "missing":
                scene.node_tree
            else:
                scene.compositing_node_group
        """)

    def test_skipped_tests_and_stand_ins(self):
        self.check("""
            import bpy
            class T(TestCase):
                def test_slots(self):
                    data = bpy.context.object.animation_data
                    if not hasattr(data, "action_slot"):
                        self.skipTest("too old")
                    data.action_slot
                def test_engine(self):
                    bpy = make_mock_bpy()
                    bpy.context.scene.render.engine = "BLENDER_EEVEE"
        """)

    def test_get_asks_for_a_socket(self):
        for body in ("if n.inputs.get('Specular'):\n    n.inputs['Specular']",
                     "if n.inputs.get('Specular') is not None:\n    n.inputs['Specular']",
                     "s = n.inputs.get('Specular')\nif s is None:\n    n.inputs['Specular IOR Level']"):
            self.check("import bpy\nn = bpy.data.materials[0].node_tree.nodes['Principled BSDF']\n" + body)

    def test_renamed_version(self):
        self.check("""
            from bpy.app import version as APP
            import bpy
            def f(mesh: bpy.types.Mesh):
                old = APP < (4, 1, 0)
                if old:
                    mesh.use_auto_smooth
        """)

    def test_variable_set_by_version(self):
        self.check("""
            import bpy
            scene = bpy.context.scene
            if bpy.app.version >= (4, 2, 0):
                target = scene.render
            else:
                target = scene.eevee
            if target == scene.eevee:
                scene.eevee.use_bloom = True
            old = False
            if bpy.app.version < (4, 2, 0):
                old = True
            if old:
                scene.eevee.use_bloom = True
        """)
        self.assertEqual(symbols("""
            import bpy
            scene = bpy.context.scene
            old = False
            if scene.frame_current:
                old = True
            if old:
                scene.eevee.use_bloom = True
        """), ["SceneEEVEE.use_bloom"])

    def test_loop_over_optional_names(self):
        self.check("""
            import bpy
            def f(action: bpy.types.Action):
                for curve in list(getattr(action, "fcurves", []) or []):
                    action.fcurves.remove(curve)
                curves = getattr(action, "fcurves", ())
                for curve in curves:
                    action.fcurves.remove(curve)
        """)

    def test_missing_node_is_reported_once(self):
        self.assertEqual(symbols("""
            import bpy
            tree = bpy.data.materials[0].node_tree
            mix = tree.nodes.new("ShaderNodeMix")
            mix.location = 0, 0
            mix.data_type = "RGBA"
            tree.links.new(mix.outputs["Result"], mix.inputs["Factor"])
        """, minimum=(3, 0)), ["node type 'ShaderNodeMix'"])

    def test_more_version_checks(self):
        for code in (
            "assert bpy.app.version < (5, 0, 0)\nscene.node_tree",
            "while bpy.app.version < (5, 0, 0):\n    scene.node_tree\n    break",
            "[s.node_tree for s in bpy.data.scenes if bpy.app.version < (5, 0, 0)]",
            "if Version(bpy.app.version_string.split()[0]) < Version('5.0'):\n    scene.node_tree",
            "class V:\n    @property\n    def old(self): return bpy.app.version < (5, 0, 0)\n"
            "v = V()\nif v.old:\n    scene.node_tree",
        ):
            self.check("import bpy\nscene = bpy.context.scene\n" + code)

    def test_hasattr_on_an_imported_module(self):
        self.check("""
            import bpy
            from bpy_extras import anim_utils
            def curves(data: bpy.types.AnimData):
                if hasattr(anim_utils, "action_get_channelbag_for_slot"):
                    return anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
                return data.action.fcurves
        """, minimum=(4, 2))

    def test_answer_kept_in_a_variable(self):
        for test in ('hasattr(scene, "compositing_node_group")',
                     '"compositing_node_group" in scene.bl_rna.properties',
                     'not hasattr(scene, "node_tree")'):
            self.check(f"""
                import bpy
                class Tool:
                    def __init__(self, scene: bpy.types.Scene):
                        self.new = {test}
                    def run(self):
                        scene = bpy.context.scene
                        if self.new:
                            scene.compositing_node_group
                        else:
                            scene.node_tree
                def f(scene: bpy.types.Scene):
                    new = {test}
                    if new:
                        scene.compositing_node_group
                    else:
                        scene.node_tree
            """)

    def test_documented_late(self):
        self.check("import bpy\nbpy.context.pointcloud\nbpy.context.object.vertex_groups.update()")

    def test_fallback_to_the_old_name(self):
        self.check("import bpy\ngetattr(bpy.types, 'TextStrip', None) or getattr(bpy.types, 'TextSequence')")

    def test_variable_from_a_fallback(self):
        self.check("""
            import bpy
            nodes = bpy.context.material.node_tree.nodes
            try:
                node = nodes.new("ShaderNodeSeparateColor")
            except RuntimeError:
                node = nodes.new("ShaderNodeSeparateRGB")
            node.inputs
            """)

    def test_imported_flag_with_several_definitions(self):
        self.check("import bpy\nfrom .versions import OLD\nif OLD:\n    import bgl",
                   versions="import bpy\nOLD = bpy.app.version < (5, 0, 0)", other="OLD = False")

    def test_hasattr_covers_the_else_branch(self):
        self.check("""
            import bpy
            s = bpy.context.scene
            tree = s.node_tree if not hasattr(s, "compositing_node_group") else s.compositing_node_group
            NEW = hasattr(bpy.types, "ActionSlot")
            if NEW and hasattr(bpy.app, "online_access"):
                bpy.app.online_access
            """)

    def test_version_in_variables(self):
        self.check("from bpy.app import version as v\ndef f():\n    if v >= (5, 0, 0):\n        return\n    import bgl")
        self.check("import bpy\nversion = bpy.app.version\nif version < (5, 0, 0):\n    import bgl")
        self.check("import bpy\nmajor, minor, patch = bpy.app.version\nif major < 5:\n    import bgl")

    def test_constant_flag_is_no_version_check(self):
        self.assertEqual(symbols("DEBUG = False\nif DEBUG:\n    import bgl"), ["bgl"])

    def test_socket_lookup_is_a_guard(self):
        self.check("import bpy\nn = bpy.data.materials['x'].node_tree.nodes['Principled BSDF']\n"
                   "if 'Specular' in n.inputs:\n    n.inputs['Specular']\nn.inputs.get('Specular')")

    def test_flag_from_other_module(self):
        self.check("import bpy\nfrom .compat import OLD\nif OLD:\n    import bgl",
                   compat="import bpy\nOLD = bpy.app.version < (5, 0, 0)")

    def test_wrong_guard_is_still_reported(self):
        self.assertEqual(symbols("import bpy\nif bpy.app.version >= (4, 0, 0):\n    import bgl"), ["bgl"])

    def test_try_and_hasattr(self):
        self.check("try:\n    import bgl\nexcept ImportError:\n    bgl = None")
        self.check("import bpy\ns = bpy.context.scene\nif hasattr(s, 'node_tree'):\n    s.node_tree")
        self.check("import bpy\ns = bpy.context.scene\nif not hasattr(s, 'node_tree'):\n    x = 1\nelse:\n    s.node_tree")

    def test_custom_property(self):
        self.check("import bpy\nbpy.types.Scene.node_tree = 1\nbpy.context.scene.node_tree")

    def test_unknown_things(self):
        self.check("import bpy\nbpy.context.scene.my_addon.node_tree\nfoo.bar\nbpy.ops.my.operator(x=1)")

    def test_undocumented_names(self):
        self.check("import bpy\nbpy.types.NODE_MT_category_shader_output.append(f)\nbpy.props._PropertyDeferred")

    def test_ignore_comment(self):
        self.check("import bgl  # bpy-compat: ignore")

    def test_rebound_name(self):
        self.check("import bpy\ns = bpy.context.scene\ns = other()\ns.node_tree")


class CommandLine(unittest.TestCase):
    def run_cli(self, files, *args):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in files.items():
                Path(folder, name).write_text(text, encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main([folder, *args])
            return code, out.getvalue(), err.getvalue()

    def test_manifest_range(self):
        manifest = 'blender_version_min = "4.2.0"\nblender_version_max = "5.0.0"\n'
        code, out, _ = self.run_cli({"a.py": "import bgl", "blender_manifest.toml": manifest})
        self.assertEqual(code, 0)
        self.assertIn("4.2-4.5", out)

    def test_bl_info_range(self):
        code, out, _ = self.run_cli({"a.py": "bl_info = {'blender': (4, 2, 0)}\nimport bgl"}, "--format", "json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["checked"][0], "4.2")
        self.assertEqual(data["issues"][0]["missing_in"], API.names[API.names.index("5.0"):])

    def test_errors(self):
        self.assertEqual(self.run_cli({"a.py": "def"})[0], 2)
        self.assertEqual(self.run_cli({})[0], 2)
        self.assertEqual(self.run_cli({"a.py": ""}, "--min", "9.0")[0], 2)

    def test_matrix_and_github(self):
        self.assertIn("5.0      1 problem", self.run_cli({"a.py": "import bgl"}, "--matrix")[1])
        self.assertIn("::error file=", self.run_cli({"a.py": "import bgl"}, "--format", "github")[1])


if __name__ == "__main__":
    unittest.main()
