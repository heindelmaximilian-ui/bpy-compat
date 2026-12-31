"""Find Blender API use that does not exist in every targeted version.

The checker only reports what it can prove: a name must exist in at least one
known Blender version and be missing from a targeted one. Everything it cannot
resolve is skipped silently.
"""
import ast
import copy
import re
from collections import namedtuple
from pathlib import PurePath

from .external import MODULES, REMOVED_MODULES
from .flow import Flow
from .guards import File, Guards, dotted, last_name
from .hints import ENUM_HINTS, HINTS, REMOVED_IN_2_80, SOCKET_HINTS
from .lookup import similar

Issue = namedtuple("Issue", "path line col symbol message missing hint")
# Values the checker can follow.
Module = namedtuple("Module", "name")          # a module or namespace, "bpy.ops.mesh"
Typed = namedtuple("Typed", "types")           # {type name: mask}, "*X" is a collection of X
Class = namedtuple("Class", "name")            # the class object bpy.types.X
Bound = namedtuple("Bound", "entries")         # something callable: [(mask, entry)]
Dict = namedtuple("Dict", "node", defaults=[None])            # a plain dict (context overrides)
Properties = namedtuple("Properties", "operator")             # what layout.operator() returns
Sockets = namedtuple("Sockets", "node direction collection")   # node.inputs / node.outputs
Asked = namedtuple("Asked", "name answer")     # kept as "x.?" after x = getattr(owner, "name", None)
# Kept as "x.=" after assignments of simple values to x: ((key of the value, versions in which x has it), ...).
Choices = namedtuple("Choices", "values")



def grouped(issues):
    """[(first issue, [the others])] for issues that say the same."""
    groups = {}
    for issue in issues:
        groups.setdefault((issue.symbol, issue.message, issue.hint), []).append(issue)
    return [(same[0], same[1:]) for same in groups.values()]


TOO_DEEP = "the code is nested too deeply"
ROUNDS = 3      # what a function receives can depend on what the round before found out
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
GUARD_ERRORS = {"AttributeError", "ImportError", "ModuleNotFoundError", "TypeError", "KeyError",
                "RuntimeError", "Exception", "BaseException"}
RELEVANT = re.compile(rf"\b(bpy|bgl|blf|gpu|bmesh|mathutils|context|imbuf|aud|idprop|{'|'.join(sorted(MODULES))})\b")
IGNORE = re.compile(r"#\s*bpy-compat:\s*ignore\b")
DRAW_BASES = re.compile(r"(Panel|Menu|Header|Operator|UIList|AddonPreferences)$")
ELEMENT_METHODS = {"get", "pop", "__getitem__"}
SAME_COLLECTION_METHODS = {"values", "copy"}
FIRST_ELEMENT = {"next", "min", "max"}
# What Object.data is for each Object.type.
OBJECT_DATA = {
    "MESH": "Mesh", "CURVE": "Curve", "SURFACE": "SurfaceCurve", "FONT": "TextCurve", "META": "MetaBall",
    "ARMATURE": "Armature", "LATTICE": "Lattice", "CAMERA": "Camera", "LIGHT": "Light", "CURVES": "Curves",
    "VOLUME": "Volume", "POINTCLOUD": "PointCloud", "SPEAKER": "Speaker", "LIGHT_PROBE": "LightProbe",
}
NODE_TYPES = {"BSDF_PRINCIPLED": "ShaderNodeBsdfPrincipled"}
DEFAULT_NODE_NAMES = {"Principled BSDF": "ShaderNodeBsdfPrincipled"}
TRUE, FALSE = ("bool", True), ("bool", False)       # see value_key()
PASS_THROUGH = {"list", "tuple", "set", "sorted", "reversed"}


def module_name(path):
    parts = path.replace("\\", "/").split("/")
    return parts[-2] if parts[-1] == "__init__.py" and len(parts) > 1 else parts[-1].rpartition(".")[0]


def names_not_from_blender(trees):
    """(names that the add-on defines or mentions as text, names that it imports)."""
    names, imported = set(), set()
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
                if isinstance(node, ast.ClassDef):
                    names.update(getattr(t, "id", None) for item in node.body if isinstance(item, ast.Assign)
                                 for t in item.targets)
            elif isinstance(node, ast.alias):
                imported.add((node.asname or node.name).split(".")[0])
            elif isinstance(node, (ast.keyword, ast.arg)):
                names.add(node.arg)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 300:
                names.update(re.findall(r"\w+", node.value))
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) \
                    and getattr(node.value, "id", "") == "self":
                names.add(node.attr)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names.add(node.target.id)
    return names, imported


def is_question(node):
    """Whether an expression only asks for names: hasattr(x, "a") and not hasattr(x, "b")."""
    if isinstance(node, ast.BoolOp):
        return all(map(is_question, node.values))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return is_question(node.operand)
    return (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "hasattr" and len(node.args) == 2
            and dotted(node.args[0]) is not None and isinstance(node.args[1], ast.Constant))


def inline_questions(tree, definitions, file):
    """Replace is_new(scene) by hasattr(scene, "x") when that is all the function returns."""
    for parent in ast.walk(tree):                   # not recursive: expressions can be nested deeply
        for field, value in ast.iter_fields(parent):
            if isinstance(value, ast.Call):
                setattr(parent, field, question_behind(value, definitions, file) or value)
            elif isinstance(value, list):
                value[:] = [isinstance(item, ast.Call) and question_behind(item, definitions, file) or item for item in value]


def question_behind(call, definitions, file):
    if not isinstance(call.func, ast.Name) or call.keywords or any(dotted(arg) is None for arg in call.args):
        return None
    function = definitions.find("functions", call.func.id, file)[1]
    if function is None or function.decorator_list:
        return None
    body = function.body[1:] if ast.get_docstring(function) is not None else function.body
    names = [arg.arg for arg in function.args.args]
    if len(body) != 1 or not isinstance(body[0], ast.Return) or not is_question(body[0].value) or len(names) != len(call.args):
        return None
    question = copy.deepcopy(body[0].value)
    values = dict(zip(names, call.args))
    for item in ast.walk(question):
        ast.copy_location(item, call)
        for field, value in ast.iter_fields(item):
            if isinstance(value, ast.Name) and value.id in values:
                setattr(item, field, copy.deepcopy(values[value.id]))
    return question


def asks_for_value(test):
    """Whether a condition looks up an enum value: "BLENDER_EEVEE_NEXT" in known_engines."""
    return any(isinstance(item, ast.Compare) and isinstance(item.ops[0], (ast.In, ast.NotIn))
               and isinstance(item.left, ast.Constant) and str(item.left.value).isupper() for item in ast.walk(test))


def short(node):
    text = ast.unparse(node).replace("\n", " ")
    return text if len(text) <= 40 else text[:37] + "..."


def value_key(node):
    """Something comparable for a constant or a dotted name, else None."""
    if isinstance(node, ast.Constant):
        return type(node.value).__name__, node.value
    path = dotted(node)
    return ("name", path) if path else None


def is_empty(node):
    """None, False, "", [] or ()."""
    return isinstance(node, ast.Constant) and not node.value \
        or isinstance(node, (ast.List, ast.Tuple)) and not node.elts


def hasattr_call(owner, name):
    return ast.Call(ast.Name("hasattr", ast.Load()), [owner, name], [])


# Functions whose `type` argument decides which subclass they return.
CREATED_TYPES = {
    "BlendDataNodeTrees.new": {name: name for name in ("ShaderNodeTree", "GeometryNodeTree", "CompositorNodeTree",
                                                       "TextureNodeTree")},
    "BlendDataLights.new": {"POINT": "PointLight", "SUN": "SunLight", "SPOT": "SpotLight", "AREA": "AreaLight"},
}


KNOWN_ARGUMENTS = {"context": "Context", "layout": "UILayout"}
# Parameters of UILayout functions that name a property of another parameter.
NAMED_PROPERTIES = {"property": "data", "search_property": "search_data", "propname": "dataptr",
                    "active_propname": "active_dataptr"}
# Methods of every bpy_struct whose first argument is a property path; an unknown one raises an error.
PATH_METHODS = {"keyframe_insert", "keyframe_delete", "driver_add", "driver_remove", "path_resolve"}
MENU_CALLS = {"bpy.ops.wm.call_menu", "bpy.ops.wm.call_menu_pie", "bpy.ops.wm.call_panel"}
# The properties that hasattr() does find on some class in bpy.types, because Blender defines them in Python.
CLASS_ATTRIBUTES = set("""
    active_addon active_selection_set addon_filter addon_search addon_support addon_tags asset_path_dummy basename bl_rna
    bones_recursive center children children_recursive children_recursive_basename clipboard curves cycles cycles_curves
    cycles_custom cycles_visibility data edge_creases edge_keys extension_repo_filter extension_search
    extension_show_panel_available extension_show_panel_installed extension_tags extension_type extension_use_filter factory
    grease_pencil id_data is_cache is_expanded is_readonly is_registered key links loop_indices mesh mesh_base name node_tree
    parent_recursive pointcloud poselib_previous_action preset_name rna_type selection_sets strokes users_collection
    users_dupli_group users_id users_material users_object_modifier users_scene vector vertex_creases vertex_paint_mask
    volume x_axis y_axis z_axis""".split())

# Built in since 5.0. Before that they belong to an add-on that comes with Blender but is off by default.
COPY_GLOBAL_TRANSFORM = ("object.copy_global_transform", "object.copy_relative_transform", "object.paste_transform",
                         "object.fix_to_camera", "object.delete_fix_to_camera_keys")

# Removed attributes that only one type ever had, with names that nothing else is likely to use.
# They are reported even when the type of the object is unknown.
UNMISTAKABLE = {name: owner for owner, names in {
    "Brush": "curves_sculpt_tool gpencil_sculpt_tool gpencil_tool gpencil_vertex_tool gpencil_weight_tool sculpt_tool "
             "uv_sculpt_tool",
    "Context": "active_gpencil_frame active_gpencil_layer active_sequence_strip asset_file_handle "
               "editable_gpencil_layers editable_gpencil_strokes selected_asset_files selected_editable_sequences "
               "selected_sequences visible_gpencil_layers",
    "GPencilStroke": "end_cap_mode start_cap_mode vertex_color_fill",
    "Material": "shadow_method",
    "Mesh": "auto_smooth_angle calc_normals calc_normals_split create_normals_split free_normals_split "
            "polygon_layers_float polygon_layers_int polygon_layers_string sculpt_vertex_colors use_auto_smooth "
            "use_customdata_edge_bevel use_customdata_edge_crease use_customdata_vertex_bevel "
            "use_customdata_vertex_crease vertex_layers_float vertex_layers_int vertex_layers_string",
    "Object": "generate_gpencil_strokes grease_pencil_modifiers proxy_collection",
    "ParticleSettings": "child_nbr",
    "Pose": "bone_groups",
    "PoseBone": "bone_group_index custom_shape_scale",
    "SceneEEVEE": "bloom_intensity bloom_radius bloom_threshold bokeh_denoise_fac gi_auto_bake gtao_distance "
                  "gtao_factor gtao_quality shadow_cascade_size shadow_cube_size ssr_border_fade ssr_firefly_fac "
                  "ssr_max_roughness ssr_quality ssr_thickness sss_jitter_threshold sss_samples use_bloom use_gtao "
                  "use_gtao_bent_normals use_gtao_bounce use_shadow_high_bitdepth use_soft_shadows use_ssr "
                  "use_ssr_halfres use_ssr_refraction use_volumetric_lights",
    "SequenceEditor": "sequences_all",
}.items() for name in names.split()}
NODE_TYPE = re.compile(r"(Shader|Geometry|Compositor|Texture|Function)Node[A-Z]\w+")
# Add-ons subclass these and give them attributes of their own.
OPEN_TYPES = {"PropertyGroup", "OperatorProperties", "AddonPreferences", "Operator", "Panel", "Menu", "Header", "UIList",
              "Node", "NodeSocket", "NodeTree", "RenderEngine", "Gizmo", "GizmoGroup", "KeyingSetInfo", "bpy_struct",
              "BMLayerCollectionUV", "BMLayerItemUV", "BMLoopUV"}
ENGINES = {"CYCLES", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH"}
NOT_SHOWN = "Blender leaves it out of the panel without an error"


class Project:
    """Facts shared by all files of an add-on."""

    def __init__(self, api, trees, unsure=False):
        self.api = api
        self.unsure = unsure
        self.foreign = names_not_from_blender(trees.values())
        self.files = {path: File(tree, module_name(path)) for path, tree in trees.items()}
        self.guards = Guards(api, list(self.files.values()))
        for path, tree in trees.items():
            inline_questions(tree, self.guards.definitions, self.files[path])
        self.custom = set()         # attributes registered with bpy.types.X.name = ...
        self.copied = set()         # those the add-on also stores as items itself
        self.properties = {}        # {name: {types it was registered on with bpy.props}}
        self.sets_media_type = False
        self.flow = None
        self.asked = {}             # condition -> names it asks for with hasattr()
        self.stored = {}            # loop -> names and attributes it assigns
        self.modules = [file.module for file in self.files.values()]
        self.classes = {}           # name -> definition
        self.registered = set(COPY_GLOBAL_TRANSFORM)    # operators, menus and panels that add-ons define
        for file in self.files.values():
            for node in file.nodes:
                self.find_property(node)
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Attribute) and "types." in (dotted(target.value) or ""):
                            self.custom.add(target.attr)
                        elif getattr(target, "id", "") == "bl_idname" and isinstance(node.value, ast.Constant):
                            self.registered.add(node.value.value)
                elif isinstance(node, ast.ClassDef):
                    self.registered.add(node.name)
                    self.classes[node.name] = node
                elif (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "setattr"
                      and len(node.args) > 1 and isinstance(node.args[1], ast.Constant)
                      and "types." in (dotted(node.args[0]) or "")):
                    self.custom.add(node.args[1].value)
            self.sets_media_type = self.sets_media_type or file.mentions_media_type

    def find_property(self, node):
        """bpy.types.Object.name = IntProperty(). With get or set, the add-on stores the value itself."""
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
            key = getattr(node.targets[0].slice, "value", None)
            if any(isinstance(item, ast.Attribute) and item.attr == key for item in ast.walk(node.value)):
                self.copied.add(key)            # self["level"] = self.level keeps a copy on purpose
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call) \
                or not (last_name(node.value.func) or "").endswith("Property") \
                or any(k.arg in ("get", "set", None) for k in node.value.keywords):
            return
        for target in node.targets:
            owner = dotted(target.value) if isinstance(target, ast.Attribute) else None
            if owner and last_name(target.value) in self.api.types:
                self.properties.setdefault(target.attr, set()).add(last_name(target.value))

    def draws(self, node, depth=0):
        """Whether self.layout is a layout in the methods of this class."""
        if any(isinstance(item, ast.FunctionDef) and item.name in ("draw", "draw_header") for item in node.body):
            return True
        names = [dotted(base) or "" for base in node.bases]
        return any(DRAW_BASES.search(name) for name in names) or depth < 5 and any(
            self.draws(self.classes[name], depth + 1) for name in names if name in self.classes)


class Checker(ast.NodeVisitor):
    def __init__(self, project, path, source, tree, target):
        self.project = project
        self.api = project.api
        self.path = path
        self.file = project.files[path]
        self.in_class = False
        self.current_class = None
        self.current = None         # the function being checked
        self.called = None          # the expression that names the function of a call
        self.hint = None            # used when there is no better one
        self.stored = project.stored
        self.tree = tree
        self.ignored = {i for i, line in enumerate(source.splitlines(), 1) if IGNORE.search(line)}
        self.live = self.target = target        # versions that can reach the current code, versions to check
        self.likely = self.api.all  # the part of `live` left when hasattr() on an unknown object decides as expected
        self.env = {}               # local name -> value
        self.tolerated = set()      # names protected by hasattr()
        self.protected = 0          # depth of try blocks that handle missing API
        self.chosen = 0             # depth of branches that depend on `"VALUE" in known_values`
        self.class_draws = False
        self.issues = {}

    def run(self):
        if self.project.modules.count(self.file.module) == 1:
            self.live = self.project.flow.reached(self.file.module, self.live)
        self.block(self.tree.body)
        return sorted(self.issues.values(), key=lambda i: (i.line, i.col))

    # -- reporting ---------------------------------------------------------

    def report(self, node, symbol, available, message=None, hint=None, elsewhere=0):
        """Report `symbol` unless every live version has it.

        `elsewhere`: versions that lack something the symbol belongs to, which
        is reported at that place already.
        """
        if symbol.rpartition(".")[2].startswith("_") or "_MT_category_" in symbol:
            return    # private names and generated node menus are not documented reliably
        missing = self.live & self.likely & ~available & ~elsewhere
        if not missing or not available or self.protected or node.lineno in self.ignored:
            return
        if getattr(node, "end_lineno", None) in self.ignored:
            return
        key = (node.lineno, symbol)
        if key not in self.issues:
            text = message or f"{symbol} does not exist in Blender {self.api.label(missing)}"
            text += f" (available: {self.api.label(available)})"
            self.issues[key] = Issue(self.path, node.lineno, node.col_offset + 1, symbol, text, missing,
                                     hint or HINTS.get(symbol) or self.hint)

    def report_everywhere(self, node, symbol, reason, hint, versions=None):
        """Report something that fails in all versions the index covers."""
        missing = self.live & (self.api.all if versions is None else versions)
        if missing and not self.protected and node.lineno not in self.ignored:
            self.issues.setdefault((node.lineno, symbol), Issue(
                self.path, node.lineno, node.col_offset + 1, symbol, f"{symbol} {reason}", missing, hint))

    def report_removed_in_2_80(self, node, symbol):
        name = symbol.rpartition(".")[2]
        if symbol in REMOVED_IN_2_80 and name not in self.tolerated and name not in self.project.custom:
            self.report_everywhere(node, symbol, "was removed in Blender 2.80", REMOVED_IN_2_80[symbol])

    def report_unknown(self, node, symbols):
        """A name that was never seen: made up, or added by an add-on. Only a likely problem.

        `symbols`: one per type the object can have. The one that resembles a real name is reported.
        """
        name = symbols[0].rpartition(".")[2]
        if self.project.unsure and not name.startswith("_") and name not in self.tolerated \
                and name not in self.project.custom and name not in self.project.foreign[0]:
            symbol, close = next(((s, c) for s in symbols for c in [similar(self.api, s)] if c), (symbols[0], []))
            self.report_everywhere(node, symbol, "is not known in any Blender version, unless an add-on provides it",
                                   f"similar: {', '.join(close)}" if close else None)

    def constants(self, node):
        """The constants an expression can be. In `"A" if new else "B"`, self.live fits each of them."""
        if self.chosen:
            return
        if not isinstance(node, ast.IfExp):
            if isinstance(node, ast.Constant):
                yield node
            return
        if asks_for_value(node.test):
            return
        live, (true, false) = self.live, self.evaluate(node.test)
        for branch, mask in ((node.body, true), (node.orelse, false)):
            self.live = live & mask
            yield from self.constants(branch)
        self.live = live

    # -- changes in behaviour ----------------------------------------------
    # Nothing is missing here, but the same code fails. Each was tried in the releases before and after the change.

    def check_init(self, node, bases):
        """Since 4.4 a class of Blender has to hand the arguments of __init__ on."""
        if not any(isinstance(base, Class) and "bpy_struct" in self.api._lineage(base.name) for base in bases):
            return
        for function in node.body:
            if not isinstance(function, ast.FunctionDef) or function.name != "__init__" or not function.args.args:
                continue
            this = function.args.args[0].arg
            if not any(isinstance(call, ast.Call) and getattr(call.func, "attr", "") == "__init__"
                       and any(getattr(arg, "id", "") != this for arg in call.args) for call in ast.walk(function)):
                self.report(function, "class with __init__(self)", self.api.select(maximum=(4, 3)),
                            f"__init__ of {node.name} does not pass on its arguments, so it cannot be created in "
                            f"Blender {self.api.label(self.live & self.api.select(minimum=(4, 4)))}",
                            "use def __init__(self, *args, **kwargs): super().__init__(*args, **kwargs)")

    def check_item_access(self, node, owner, key):
        """owner[key], owner.get(key) and the like."""
        if not isinstance(owner, Typed) or not owner.types:
            return
        lineages = [self.api._lineage(name) for name in owner.types]
        if all("Modifier" in lineage for lineage in lineages):
            self.report(node, "modifier[...]", self.api.select(maximum=(5, 1)),
                        "the inputs of a Geometry Nodes modifier cannot be read or set with modifier[...] in "
                        f"Blender {self.api.label(self.live & self.api.select(minimum=(5, 2)))}",
                        "since 5.2 use modifier.properties.inputs.<identifier>.value",
                        elsewhere=self.api.all & ~self.likely)
        registered = self.project.properties.get(key, ()) if isinstance(key, str) else ()
        old = self.api.select(maximum=(4, 5))
        cleans_up = self.target & old and not self.live & old       # code for 5.0 that removes what 4.5 stored
        if key not in self.tolerated and key not in self.project.copied and not cleans_up:
            for name in registered:
                if all(name in lineage for lineage in lineages):
                    self.report(node, f"{name}['{key}']", self.api.select(maximum=(4, 5)),
                                f"['{key}'] does not reach the registered property {name}.{key} in "
                                f"Blender {self.api.label(self.live & self.api.select(minimum=(5, 0)))}",
                                f"use .{key}")

    def check_video(self, node):
        if not self.project.sets_media_type:
            self.report(node, "ImageFormatSettings.file_format = 'FFMPEG'", self.api.select(maximum=(4, 5)),
                        "file_format = 'FFMPEG' fails without media_type = 'VIDEO' in "
                        f"Blender {self.api.label(self.live & self.api.select(minimum=(5, 0)))}",
                        "since 5.0 set image_settings.media_type = 'VIDEO' first")

    # -- conditions --------------------------------------------------------

    def evaluate(self, test):
        return self.project.guards.evaluate(test, self.file, self.existence_test)

    def existence_test(self, node):
        stored = self.stored_test(node)
        if stored:
            negated = isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.Is)
            return stored.answer[::-1] if stored.answer and negated else stored.answer
        return self.chosen_test(node) or self.direct_test(node)

    def chosen_test(self, node):
        """`mode == "new"` or `is_new` when the variable was set differently depending on the version."""
        name, wanted, negated = node, None, False
        if isinstance(node, ast.Compare) and len(node.ops) == 1 \
                and isinstance(node.ops[0], (ast.Eq, ast.NotEq, ast.Is, ast.IsNot)):
            name, wanted = node.left, value_key(node.comparators[0])
            if wanted is None:
                return None
            negated = isinstance(node.ops[0], (ast.NotEq, ast.IsNot))
        choices = self.env.get(f"{name.id}.=") if isinstance(name, ast.Name) else None
        if not choices or len(choices.values) < 2:
            return None
        true = false = 0
        for value, mask in choices.values:
            if wanted is None and value not in (TRUE, FALSE):
                return None
            if value == (wanted or TRUE):
                true |= mask
            else:
                false |= mask
        if not true ^ false:
            return None                 # the version did not decide
        other = self.api.all & ~(true | false)
        answer = true | other, false | other
        return answer[::-1] if negated else answer

    def store_choice(self, target, value):
        key = value_key(value) if isinstance(target, ast.Name) else None
        if key:
            self.env[f"{target.id}.="] = Choices(((key, self.live),))

    @staticmethod
    def merge_choices(one, one_live, other, other_live):
        """What is known about variables after an `if`, from the environments at the end of both branches."""
        merged = {}
        for key in one.keys() & other.keys():
            if key.endswith(".=") and one[key] != other[key]:
                values = {}
                for choices, live in ((one[key], one_live), (other[key], other_live)):
                    for value, mask in choices.values:
                        values[value] = values.get(value, 0) | mask & live
                merged[key] = Choices(tuple(values.items()))
        return merged

    def as_hasattr(self, node):
        """(the equivalent hasattr() call, whether it is negated) for other ways to ask for a name."""
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            left, op, right = node.left, node.ops[0], node.comparators[0]
            if isinstance(op, (ast.In, ast.NotIn)) and isinstance(right, ast.Call) and len(right.args) == 1 \
                    and getattr(right.func, "id", "") == "dir":
                return hasattr_call(right.args[0], left), isinstance(op, ast.NotIn)
            if isinstance(op, (ast.In, ast.NotIn)) and isinstance(right, ast.Attribute) \
                    and right.attr in ("properties", "functions") and getattr(right.value, "attr", "") == "bl_rna":
                return hasattr_call(right.value.value, left), isinstance(op, ast.NotIn)
            if isinstance(op, (ast.Eq, ast.Is, ast.NotEq, ast.IsNot)) and isinstance(left, ast.Call) \
                    and getattr(left.func, "id", "") == "getattr" and len(left.args) == 3 \
                    and ast.dump(left.args[2]) == ast.dump(right):
                return hasattr_call(*left.args[:2]), isinstance(op, (ast.Eq, ast.Is))
            if isinstance(op, (ast.Is, ast.IsNot)) and getattr(right, "value", 0) is None:
                test, negated = self.as_hasattr(left)
                return test, negated != isinstance(op, ast.Is)
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "get" and len(node.args) == 1:
            return ast.Compare(node.args[0], [ast.In()], [node.func.value]), False      # inputs.get("Specular")
        return node, False

    def direct_test(self, node):
        """hasattr(mesh, "x") and "x" in node.inputs are version checks when the type is known."""
        call, negated = self.as_hasattr(node)
        if call is not node:
            owner = self.value(call.args[0]) if isinstance(call, ast.Call) and len(call.args) == 2 else None
            if isinstance(owner, Module) and owner.name.startswith("bpy.ops"):
                # Unlike hasattr(), dir() tells the truth about operators.
                entry = self.api.symbols.get(f"{owner.name}.{getattr(call.args[1], 'value', None)}")
                answer = (entry["m"], self.api.all & ~entry["m"]) if entry else None
            elif isinstance(owner, Class):
                answer = None                   # bpy.types.X.bl_rna.properties tells the truth, see Guards.exists
            else:
                answer = self.direct_test(call)
            return answer[::-1] if answer and negated else answer
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "hasattr" and len(node.args) == 2:
            owner, name = self.value(node.args[0]), getattr(node.args[1], "value", None)
            if name in self.project.custom:
                return None
            if owner is None and isinstance(name, str):
                mask = self.api.attribute_mask(name)        # good enough to know where it can be true
                return (mask, self.api.all) if mask and mask != self.api.all else None
            if isinstance(owner, Module) and owner.name.startswith("bpy.ops"):
                return self.api.all, 0          # also for operators that do not exist
            if isinstance(owner, Module) and not owner.name.startswith("bpy.types"):
                entry = self.api.symbols.get(f"{owner.name}.{name}")
                return (entry["m"], self.api.all & ~entry["m"]) if entry else None
            if isinstance(owner, Class) and owner.name in self.api.types and name not in CLASS_ATTRIBUTES:
                # hasattr(bpy.types.Action, "slots") is False even where actions have slots.
                found = self.api.member(owner.name, name) if isinstance(name, str) else ()
                return (0, self.api.all) if found and not any("p" in entry for _, entry in found) else None
            if not isinstance(owner, Typed):
                return None
            present = maybe = 0
            for type_name, mask in owner.types.items():
                if type_name.startswith("*"):
                    return None
                for m, _ in self.api.member(type_name, name):
                    present |= m & mask
                maybe |= self.api.subclass_mask(type_name, name) & mask
        elif isinstance(node, ast.Compare) and isinstance(node.ops[0], (ast.In, ast.NotIn)) and len(node.ops) == 1:
            sockets, name = self.value(node.comparators[0]), getattr(node.left, "value", None)
            if not isinstance(sockets, Sockets):
                return None
            present = self.api.sockets[sockets.node].get(sockets.direction, {}).get(name, 0)
            maybe = 0
        else:
            return None
        if not present and not maybe:
            return None
        answer = present | maybe, self.api.all & ~present
        return answer[::-1] if isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.NotIn) else answer

    # -- resolving expressions ---------------------------------------------

    def value(self, node):
        """Visit an expression and return what is known about its result."""
        if node is None:
            return None
        method = getattr(self, "value_" + type(node).__name__, None)
        if method:
            return method(node)
        self.generic_visit(node)
        return None

    def generic_visit(self, node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                self.value(child)
            else:
                self.visit(child)

    def value_Name(self, node):
        if node.id not in self.env and node is not self.called:
            self.project.flow.used_as_value(node.id, self.live)
        return self.env.get(node.id)

    def value_Dict(self, node):
        self.generic_visit(node)
        return Dict(node)

    def value_Attribute(self, node):
        path = dotted(node)
        if isinstance(node.value, ast.Name) and node.value.id == "self" and "self" not in self.env:
            if path in self.env:
                return self.env[path]
            if node is not self.called:
                self.project.flow.used_as_value(node.attr, self.live)
            if node.attr == "layout" and self.class_draws:
                return self.typed("UILayout")
            value = self.field(self.current_class, node.attr)
            return None if isinstance(value, Asked) else value
        called = self.called
        owner = self.value(node.value)
        if owner is None and node is not called:
            self.project.flow.used_as_value(node.attr, self.live)
        result = self.attribute(node, owner, node.attr)
        if owner is None and node.attr == "uv" and getattr(node.value, "attr", "") == "layers":
            result = self.typed("BMLayerCollectionUV")          # bm.loops.layers.uv
        if owner is None and path not in self.env and (self.project.unsure or node.attr in UNMISTAKABLE):
            self.guess(node)
        return self.env.get(path, result)

    def field(self, cls, attr, depth=0):
        """What the methods of a class, or of its bases in the add-on, assign to self.attr."""
        if cls is None or depth > 3:
            return None
        value = self.project.flow.field(cls, attr)
        for base in cls.bases:
            value = value or self.field(self.project.classes.get(dotted(base)), attr, depth + 1)
        return value

    def guess(self, node):
        """Report a name that no type has in some version, although the type of its owner is unknown."""
        name, root = node.attr, node
        while isinstance(root, (ast.Attribute, ast.Subscript, ast.Call)):
            root = root.func if isinstance(root, ast.Call) else root.value
            if getattr(root, "attr", getattr(root, "id", "")) == "cycles":
                return                  # settings of an add-on that the index does not cover
        if name == "draw_style":
            return                      # gizmos have properties that the index does not cover
        names, imported = self.project.foreign
        # Short names without an underscore are too common outside Blender.
        if "_" in name and not any(name in known for known in (names, self.project.custom, self.tolerated)) \
                and getattr(root, "id", None) not in imported:
            available = self.api.attribute_mask(name)
            missing = self.live & ~available
            if name in UNMISTAKABLE:
                self.report(node, f"{UNMISTAKABLE[name]}.{name}", available, elsewhere=self.api.all & ~self.likely)
                return
            self.report(node, name, available, f"{name} probably does not exist in Blender {self.api.label(missing)}",
                        hint=f"the type of {short(node.value)} is unknown")

    def own_type(self, result, owner):
        """Replace "Self" in the result of a method by the type it was called on."""
        mask = result.pop("Self", 0)
        for name, m in (owner.types if isinstance(owner, Typed) else {}).items():
            if m & mask:
                result[name] = result.get(name, 0) | m & mask
        return result

    def typed(self, name):
        """A value of this type. It does not exist where the type is missing, which is reported once, at its source."""
        return Typed({name: self.api.types[name]["m"] if name in self.api.types else self.api.all})

    def attribute(self, node, owner, attr):
        if isinstance(owner, Module):
            return self.module_member(node, owner.name, attr)
        if isinstance(owner, Sockets):
            owner = owner.collection
        if isinstance(owner, Properties):
            entry = self.api.symbols[owner.operator]
            if attr in entry.get("p", {}):
                self.report(node, f"{owner.operator}({attr})", entry["p"][attr], elsewhere=self.api.all & ~entry["m"])
            return None
        if isinstance(owner, Typed):
            result = self.type_member(node, owner.types, attr)
            if attr in ("inputs", "outputs") and len(owner.types) == 1 and isinstance(result, Typed):
                name = next(iter(owner.types))
                if name in self.api.sockets:
                    return Sockets(name, attr, result)
            return result
        return None

    def module_member(self, node, module, attr):
        name = f"{module}.{attr}"
        entry = self.api.symbols.get(name)
        if entry is None:
            self.report_removed_in_2_80(node, name)
            if module.startswith("bpy.ops.") and module in self.api.symbols \
                    and name[len("bpy.ops."):] not in self.project.registered:
                self.report_unknown(node, [name])
        if entry is None or module.startswith("bpy.ops.") and name[len("bpy.ops."):] in self.project.registered:
            return None
        if module == "bpy.ops":
            return Module(name)            # the operator itself makes the better report
        if attr not in self.tolerated:
            parent = self.api.all if module.startswith("bpy.ops.") else self.api.symbols[module]["m"]
            # Versions without the parent module were reported there already.
            self.report(node, name, entry["m"], elsewhere=self.api.all & ~parent)
        if module == "bpy.types":
            return Class(attr)
        if entry.get("t"):
            return Typed(self.split_types(entry["t"], self.api.all))
        if "p" in entry:
            return Bound((name, [(entry["m"], entry)]))
        return Module(name)

    @staticmethod
    def split_types(table, mask):
        result = {}
        for key, m in table.items():
            for ref in key.split("|"):
                if m & mask:
                    result[ref] = result.get(ref, 0) | m & mask
        return result

    def type_member(self, node, types, attr):
        available = known = 0
        entries, owner = [], None
        for name, mask in types.items():
            if name.startswith("*"):
                name = "bpy_prop_collection"
            known |= mask
            for m, entry in self.api.member(name, attr):
                if m & mask:
                    available |= m & mask
                    entries.append((m & mask, entry))
                    owner = owner or name
            sub = self.api.subclass_mask(name, attr) & mask
            available |= sub
        if not entries:
            if len(types) == 1 and not available:
                self.report_removed_in_2_80(node, f"{next(iter(types))}.{attr}")
            result = self.collection_method(types, attr)
            if result is None and not available and types and all(
                    name in self.api.types and name not in OPEN_TYPES for name in types):
                self.report_unknown(node, [f"{name}.{attr}" for name in types])
            return result
        if attr not in self.tolerated and attr not in self.project.custom:
            # Versions in which the owner itself is unknown are reported elsewhere.
            self.report(node, f"{owner}.{attr}", available, elsewhere=self.api.all & ~known)
        result = {}
        for mask, entry in entries:
            for ref, m in self.split_types(entry.get("t", {}), mask).items():
                result[ref] = result.get(ref, 0) | m
        self.own_type(result, Typed(types))
        if any("p" in entry for _, entry in entries):
            return self.collection_method(types, attr) or Bound((f"{owner}.{attr}", entries))
        return Typed(result) if result else None

    def collection_method(self, types, attr):
        items = self.elements(types)
        if items and attr in ELEMENT_METHODS:
            return Bound(("", [(m, {"t": {ref: m}}) for ref, m in items.items()]))
        if items and attr in SAME_COLLECTION_METHODS:
            return Bound(("", [(m, {"t": {"*" + ref: m}}) for ref, m in items.items()]))
        return None

    def elements(self, types):
        result = {}
        for name, mask in types.items():
            found = {name[1:]: mask} if name.startswith("*") else self.api.item_types(name)
            for ref, m in found.items():
                if m & mask:
                    result[ref] = result.get(ref, 0) | m & mask
        return result

    def element(self, value):
        if isinstance(value, Sockets):
            value = value.collection
        items = self.elements(value.types) if isinstance(value, Typed) else None
        return Typed(items) if items else None

    def value_Subscript(self, node):
        owner = self.value(node.value)
        index = self.value(node.slice) if isinstance(node.slice, ast.expr) else self.generic_visit(node.slice)
        if owner is None and isinstance(index, Typed) and "BMLayerItemUV" in index.types:
            return self.typed("BMLoopUV")
        if isinstance(node.slice, ast.Slice):
            items = self.element(owner)
            return Typed({"*" + k: m for k, m in items.types.items()}) if items else None
        key = node.slice.value if isinstance(node.slice, ast.Constant) else None
        if isinstance(owner, Sockets) and isinstance(key, str):
            self.check_socket(node, owner, key)
        self.check_item_access(node, owner, key)
        return self.default_node(owner, key, node.value) or self.element(owner)

    def check_socket(self, node, sockets, name):
        available = self.api.sockets[sockets.node].get(sockets.direction, {}).get(name)
        if available is not None and name not in self.tolerated:
            exists = self.api.nodes.get(sockets.node, self.api.all)
            self.report(node, f"{sockets.node} {sockets.direction[:-1]} '{name}'", available,
                        hint=SOCKET_HINTS.get((sockets.node, name)), elsewhere=self.api.all & ~exists)

    def default_node(self, owner, name, node):
        """nodes["Principled BSDF"]: nodes are named after their type unless renamed."""
        if name in DEFAULT_NODE_NAMES and (last_name(node) == "nodes" if owner is None else
                                           isinstance(owner, Typed) and set(owner.types) <= {"Nodes", "*Node"}):
            return self.typed(DEFAULT_NODE_NAMES[name])
        return None

    # -- narrowing ---------------------------------------------------------

    def narrow(self, test, truth):
        """{dotted path: value} learned when `test` turned out to be `truth`."""
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            return self.narrow(test.operand, not truth)
        if isinstance(test, ast.BoolOp):
            result = {}
            if isinstance(test.op, ast.And) == truth:
                for value in test.values:
                    result.update(self.narrow(value, truth))
            return result
        if isinstance(test, ast.Call) and truth and getattr(test.func, "id", "") == "isinstance" \
                and len(test.args) == 2:
            cls, path = self.value(test.args[1]), dotted(test.args[0])
            if isinstance(cls, Class) and cls.name in self.api.types and path:
                return {path: self.typed(cls.name)}
        if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.left, ast.Attribute) \
                and isinstance(test.comparators[0], ast.Constant) \
                and isinstance(test.ops[0], ast.Eq if truth else ast.NotEq):
            path, key = dotted(test.left.value), test.comparators[0].value
            if path and test.left.attr == "type":
                if key in NODE_TYPES:
                    return {path: self.typed(NODE_TYPES[key])}
                owner = self.value(test.left.value)
                if key in OBJECT_DATA and isinstance(owner, Typed) and set(owner.types) == {"Object"}:
                    return {path + ".data": self.typed(OBJECT_DATA[key])}
            if path and test.left.attr == "bl_idname" and key in self.api.types:
                return {path: self.typed(key)}
        return {}

    def value_IfExp(self, node):
        true, false = self.evaluate(node.test)
        self.value(node.test)
        live = self.live
        # A condition that only the version decides needs no further benefit of the doubt.
        names = self.hasattr_names(node.test) if true & false else set()
        added = names - self.tolerated
        self.tolerated |= added
        env = self.env
        likely, (likely_true, likely_false) = self.likely, self.expected(node.test, true, false)
        self.live, self.env = live & true, {**env, **self.narrow(node.test, True)}
        self.likely = likely & likely_true
        a = self.value(node.body)
        self.live, self.env = live & false, {**env, **self.narrow(node.test, False)}
        self.likely = likely & likely_false
        b = self.value(node.orelse)
        self.likely = likely
        self.env = env
        self.live = live
        self.tolerated -= added
        return a if a == b else None

    def value_BoolOp(self, node):
        live, added, results, env, protected = self.live, set(), [], self.env, self.protected
        for value in node.values:
            results.append(self.value(value))
            if isinstance(node.op, ast.Or) and isinstance(value, ast.Call) \
                    and getattr(value.func, "id", "") == "getattr" and len(value.args) == 3:
                self.protected += 1         # getattr(x, "new", None) or getattr(x, "old")
            true, false = self.evaluate(value)
            self.live &= true if isinstance(node.op, ast.And) else false
            self.env = {**self.env, **self.narrow(value, isinstance(node.op, ast.And))}
            new = self.hasattr_names(value) - self.tolerated
            self.tolerated |= new
            added |= new
        self.live, self.env, self.protected = live, env, protected
        self.tolerated -= added
        return results[-1] if isinstance(node.op, ast.And) else (results[0] if results[0] == results[-1] else None)

    def value_Await(self, node):
        return self.value(node.value)

    def value_Lambda(self, node):
        self.function(node)

    def comprehension(self, node):
        saved, live, tolerated = dict(self.env), self.live, set(self.tolerated)
        for gen in node.generators:
            self.assign_items(gen.target, gen.iter, self.value(gen.iter))
            for test in gen.ifs:
                self.live &= self.evaluate(test)[0]
                self.tolerated |= self.hasattr_names(test)
                self.value(test)
                self.env.update(self.narrow(test, True))
        if isinstance(node, ast.DictComp):
            self.value(node.key)
            self.value(node.value)
            result = Dict()
        else:
            item = self.value(node.elt)
            result = Typed({"*" + k: m for k, m in item.types.items() if k[0] != "*"}) \
                if isinstance(item, Typed) else None
        self.env, self.live, self.tolerated = saved, live, tolerated
        return result

    value_ListComp = value_SetComp = value_GeneratorExp = value_DictComp = comprehension

    def value_Call(self, node):
        self.called = node.func
        func = self.value(node.func)
        self.called = None
        args = [self.value(arg.value if isinstance(arg, ast.Starred) else arg) for arg in node.args]
        values = dict(zip(node.args, args))
        for keyword in node.keywords:
            values[keyword.value] = self.value(keyword.value)
        if isinstance(node.func, ast.Name) and node.func.id in PASS_THROUGH and args:
            items = self.element(args[0])
            return Typed({"*" + k: m for k, m in items.types.items()}) if items else None
        if isinstance(node.func, ast.Attribute) and node.func.attr == "copy" \
                and dotted(node.func.value) in ("context", "bpy.context"):
            return Dict()
        if isinstance(node.func, ast.Name) and node.func.id in ("getattr", "setattr") and len(args) > 1:
            name = getattr(node.args[1], "value", None)
            if not isinstance(name, str):
                return None
            if node.func.id == "setattr" and not isinstance(args[0], Typed) and isinstance(node.args[0], ast.Name):
                self.project.custom.add(name)       # maybe a class; the next round knows about it
            default = node.func.id == "getattr" and len(args) == 3
            self.protected += default
            result = self.attribute(node.args[1], args[0], name)
            self.protected -= default
            return result
        if isinstance(node.func, ast.Name) and args and node.func.id in FIRST_ELEMENT:
            return self.element(args[0])
        first = next((a.value for a in node.args if isinstance(a, ast.Constant)), None)
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("get", "keys", "items", "values", "pop"):
            self.check_item_access(node, self.quiet_value(node.func.value), first)
        if not isinstance(func, Bound):
            return self.new_node(node, first) or self.call_own(node, values)
        symbol, entries = func.entries
        self.check_arguments(node, symbol, entries, args)
        result = {}
        for mask, entry in entries:
            for ref, m in self.split_types(entry.get("t", {}), mask).items():
                result[ref] = result.get(ref, 0) | m
        if "Self" in result:
            self.own_type(result, self.value(node.func.value) if isinstance(node.func, ast.Attribute) else None)
        named = self.check_names(node, symbol, entries)
        if named:
            return named
        if symbol in ("Nodes.new", "NodeTreeNodes.new"):
            created = self.new_node(node, first)
            if created:
                return created
        if symbol in CREATED_TYPES:
            kind = next((k.value for k in node.keywords if k.arg == "type"),
                        node.args[1] if len(node.args) > 1 else None)
            created = CREATED_TYPES[symbol].get(getattr(kind, "value", None))
            if created:
                return self.typed(created)
        if isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            return self.default_node(self.value(node.func.value), first, node.func.value) \
                or (Typed(result) if result else None)
        return Typed(result) if result else None

    def new_node(self, node, name):
        """nodes.new("ShaderNodeMix"). The name says enough, even when the type of `nodes` is unknown."""
        if getattr(node.func, "attr", "") == "get" and self.value(node.func.value) is None:
            return self.default_node(None, name, node.func.value)
        if getattr(node.func, "attr", "") != "new":
            return None
        name = next((k.value.value for k in node.keywords
                     if k.arg == "type" and isinstance(k.value, ast.Constant)), name)
        if not isinstance(name, str):
            return None
        if NODE_TYPE.fullmatch(name) and name not in self.api.nodes and name not in self.api.types \
                and name not in self.project.registered and not name.startswith("ShaderNodeOct"):     # Octane
            self.report_everywhere(node, f"node type '{name}'", "does not exist in any Blender version", None)
        if name not in self.api.nodes:
            return None
        if not NODE_TYPE.fullmatch(name) and self.value(node.func.value) is None:
            return None
        self.report(node, f"node type '{name}'", self.api.nodes[name])
        return Typed({name: self.api.nodes[name] & self.typed(name).types[name]})

    def call_own(self, node, values):
        """A call of something that is not Blender API: maybe a function of the add-on."""
        if isinstance(node.func, ast.Name):
            if node.func.id in self.env:
                return None
        elif not isinstance(node.func, ast.Attribute) or self.quiet_value(node.func.value) is not None:
            return None
        function = self.project.flow.call(node, self.file, values, self.live)
        if function is None:
            return None
        return self.annotated(function.returns) or self.project.flow.result(function)

    def quiet_value(self, node):
        """The value of an expression that was visited before."""
        flow, self.project.flow = self.project.flow, Flow(self.project.guards.definitions, self.project.flow.known)
        try:
            return self.value(node)
        finally:
            self.project.flow = flow

    def visit_Return(self, node):
        value = self.value(node.value)
        if self.current is not None:
            self.project.flow.returned(self.current, node.value, value)

    def value_Yield(self, node):
        self.value(node.value)
        if self.current is not None:
            self.project.flow.returned(self.current, node, None)

    def annotated(self, node):
        """The value described by a type annotation."""
        types = self.annotation_types(node) if node is not None else None
        return Typed(types) if types else None

    def annotation_types(self, node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                node = ast.parse(node.value, mode="eval").body
            except SyntaxError:
                return {}
        if isinstance(node, ast.BinOp):
            return {**self.annotation_types(node.left), **self.annotation_types(node.right)}
        if isinstance(node, ast.Subscript):
            name = (dotted(node.value) or "").split(".")[-1]
            inner = node.slice
            if name in ("Optional", "Annotated"):
                return self.annotation_types(inner.elts[0] if isinstance(inner, ast.Tuple) else inner)
            if name in ("list", "List", "Iterable", "Sequence", "Iterator", "set", "Set", "Collection"):
                return {"*" + k: m for k, m in self.annotation_types(inner).items() if k[0] != "*"}
            return {}
        path = dotted(node)
        if not path:
            return {}
        first, _, name = path.rpartition(".")
        if first.endswith("types") or isinstance(self.env.get(path), Class):
            name = name or self.env[path].name
            if isinstance(self.env.get(path), Class):
                name = self.env[path].name
            if name in self.api.types:
                return {name: self.api.types[name]["m"]}
        return {}

    def check_arguments(self, node, symbol, entries, args):
        if symbol.startswith("bpy.ops.") and args and isinstance(args[0], Dict):
            self.report(node, symbol + "(override)", self.api.select(maximum=(3, 6)),
                        f"passing a context override dict to {symbol} fails in "
                        f"Blender {self.api.label(self.live & self.api.select(minimum=(4, 0)))}",
                        "use context.temp_override() (3.2+)")
        exists = 0
        for mask, _ in entries:
            exists |= mask
        for keyword in self.keywords(node):
            if keyword.arg is None:
                continue
            self.report_removed_in_2_80(keyword.value, f"{symbol}({keyword.arg})")
            available = 0
            for mask, entry in entries:
                available |= mask & (entry.get("p", {}).get(keyword.arg, 0) | entry.get("kw", 0))
            if available:
                self.report(keyword.value, f"{symbol}({keyword.arg})", available, elsewhere=self.api.all & ~exists)
            for _, entry in entries:
                self.check_enum(keyword.value, f"{symbol}({keyword.arg})",
                                entry.get("pe", {}).get(keyword.arg), exists)
            icon = keyword.arg == "icon" and available and symbol.startswith("UILayout.")
            for constant in self.constants(keyword.value) if icon else ():
                mask = self.api.icons.get(constant.value)
                if mask:
                    self.report(constant, f"icon '{constant.value}'", mask)
                elif isinstance(constant.value, str) and constant.value not in self.api.known_icons:
                    self.report_everywhere(constant, f"icon '{constant.value}'", "does not exist in any Blender version",
                                           "drawing stops here with an error",
                                           self.api.select(minimum=(2, 93)))        # older versions were not asked
        for mask, entry in entries if not symbol.startswith("bpy.ops.") else ():
            for name, arg in zip(entry.get("p", {}), node.args):
                if entry["p"][name] & mask != mask:
                    break                  # the order of later parameters differs between versions
                self.check_enum(arg, f"{symbol}({name})", entry.get("pe", {}).get(name), exists)
        if symbol == "blf.size" and len(node.args) == 2 and not node.keywords:
            self.report(node, "blf.size() without dpi", self.api.select(minimum=(3, 4)))
        if symbol == "blf.size" and len(node.args) == 3:
            self.report(node, "blf.size(dpi)", self.api.select(maximum=(3, 6)))
        if symbol == "gpu.shader.from_builtin" and node.args and isinstance(node.args[0], ast.Constant):
            name = node.args[0].value
            if isinstance(name, str) and name[:3] in ("2D_", "3D_"):
                self.report(node.args[0], f"built-in shader '{name}'", self.api.select(maximum=(3, 6)),
                            hint=f"use '{name[3:]}' (3.4+)")

    def keywords(self, call):
        """The keyword arguments, including those of f(**options) when nothing changes `options` in between."""
        for keyword in call.keywords:
            yield keyword
            options = keyword.value
            if keyword.arg is None:
                value = Dict(options) if isinstance(options, ast.Dict) else self.env.get(getattr(options, "id", None))
                scope = self.current or self.tree
                if isinstance(value, Dict) and value.node and (value.node is options or sum(
                        isinstance(item, ast.Name) and item.id == options.id for item in ast.walk(scope)) == 2):
                    for key, item in zip(value.node.keys, value.node.values):
                        if isinstance(key, ast.Constant) and isinstance(key.value, str):
                            yield ast.keyword(key.value, item)

    def check_names(self, node, symbol, entries):
        """Check properties, operators and menus given as text, such as layout.prop(mesh, "name")."""
        function = symbol.rpartition(".")[2]
        if function in PATH_METHODS and isinstance(node.func, ast.Attribute):
            path = node.args[0] if node.args else None
            path = getattr(path, "value", None)
            owner = self.value(node.func.value)
            if isinstance(path, str) and all(part.isidentifier() for part in path.split(".")):
                for part in path.split("."):
                    owner = self.attribute(node.args[0], owner, part)
            return None
        if symbol in MENU_CALLS:
            name = next((k.value for k in node.keywords if k.arg == "name"), None)
            self.check_registered(name, "bpy.types.")
            return None
        if not symbol.startswith(("UILayout.", "KeyMapItems.new")):
            return None
        self.hint = NOT_SHOWN if symbol.startswith("UILayout.") else None
        given = dict(zip(entries[0][1].get("p", {}), node.args))
        given.update({k.arg: k.value for k in node.keywords})
        for parameter, data in NAMED_PROPERTIES.items():
            name = getattr(given.get(parameter), "value", None)
            if isinstance(name, str) and data in given:
                self.attribute(given[parameter], self.value(given[data]), name)
        for parameter in ("menu", "panel"):
            self.check_registered(given.get(parameter), "bpy.types.")
        result = self.check_registered(given.get("operator") or given.get("idname"), "bpy.ops.")
        self.hint = None
        return result

    def check_registered(self, node, prefix):
        """An operator, menu or panel looked up by its name."""
        name = getattr(node, "value", None)
        entry = self.api.symbols.get(f"{prefix}{name}") if isinstance(name, str) else None
        if entry is None or name in self.project.registered:
            return None
        if name not in self.tolerated:
            self.report(node, prefix + name, entry["m"])
        return Properties(prefix + name) if prefix == "bpy.ops." and "p" in entry else None

    def check_enum(self, node, symbol, values, exists):
        """Report enum identifiers that some versions do not accept."""
        if not values or symbol == "RenderSettings.engine":
            return
        for item in node.elts if isinstance(node, ast.Set) else self.constants(node):
            self.check_case(item, symbol, values, exists)
            if isinstance(item, ast.Constant) and item.value in values:
                name = f"{symbol} = '{item.value}'" if "(" not in symbol else f"{symbol[:-1]}='{item.value}')"
                self.report(item, name, values[item.value] & exists, hint=ENUM_HINTS.get((symbol, item.value)),
                            elsewhere=self.api.all & ~exists)

    # -- statements --------------------------------------------------------

    def block(self, statements):
        """Visit statements. Returns False when control never reaches the end."""
        live, tolerated, likely = self.live, set(self.tolerated), self.likely
        ends = False
        for statement in statements:
            self.visit(statement)
            ends = ends or self.terminates([statement])
        reach = self.live
        self.live, self.tolerated, self.likely = live, tolerated, likely
        return 0 if ends else reach

    def visit(self, node):
        method = getattr(self, "visit_" + type(node).__name__, None)
        if method:
            method(node)
        elif isinstance(node, ast.expr):
            self.value(node)
        else:
            self.generic_visit(node)

    def hasattr_names(self, node):
        """Names whose existence a condition asks for: hasattr(x, "name") or "name" in x."""
        cache = self.project.asked
        if node not in cache:
            cache[node] = self.find_hasattr_names(node)
        stored = self.stored_test(node)
        return cache[node] | {stored.name} if stored else cache[node]

    def stored_test(self, node):
        """The Asked behind a condition such as `strips is not None`."""
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return self.stored_test(node.operand)
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Is, ast.IsNot)) \
                and isinstance(node.comparators[0], ast.Constant) and node.comparators[0].value is None:
            node = node.left
        if isinstance(node, ast.NamedExpr):
            return self.asked_by_getattr(node.value)
        path = dotted(node) if isinstance(node, (ast.Name, ast.Attribute)) else None
        if isinstance(node, ast.Subscript) and dotted(node.value) and isinstance(node.slice, ast.Constant):
            path = f"{dotted(node.value)}.[{node.slice.value!r}]"
        stored = self.env.get(f"{path}.?") if path else None
        if stored is None and isinstance(node, ast.Attribute) and getattr(node.value, "id", "") == "self":
            stored = self.field(self.current_class, node.attr)
        return stored if isinstance(stored, Asked) else None

    def store_test(self, target, value):
        """Remember that x = getattr(owner, "name", None) makes `if x` a test for the name."""
        if isinstance(target, ast.Name) and getattr(getattr(value, "func", None), "attr", "") == "get":
            answer = self.direct_test(value)
            if answer:
                self.env[f"{target.id}.?"] = Asked("", answer)
            return
        if isinstance(value, ast.Dict) and dotted(target):
            for key, item in zip(value.keys, value.values):
                asked = self.asked_by_getattr(item) if isinstance(key, ast.Constant) else None
                if asked:
                    self.env[f"{dotted(target)}.[{key.value!r}].?"] = asked
            return
        asked = self.asked_by(value)
        if asked and dotted(target):
            self.env[f"{dotted(target)}.?"] = asked

    def asked_by(self, node):
        """The Asked for the value of a variable, when testing the variable is a version check."""
        if isinstance(node, (ast.Compare, ast.UnaryOp)) or getattr(getattr(node, "func", None), "id", "") == "hasattr":
            true, false = self.evaluate(node)
            names = self.hasattr_names(node)
            if true != self.api.all or false != self.api.all:
                return Asked(next(iter(names)) if len(names) == 1 else "", (true, false))
            return None
        return self.asked_by_getattr(node)

    def asked_by_getattr(self, node):
        """The Asked for getattr(owner, "name", None), also inside list(... or [])."""
        while True:
            if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or) and len(node.values) == 2 \
                    and is_empty(node.values[1]):
                node = node.values[0]
            elif isinstance(node, ast.Call) and getattr(node.func, "id", "") in PASS_THROUGH and len(node.args) == 1:
                node = node.args[0]
            else:
                break
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "getattr" and len(node.args) == 3 \
                and is_empty(node.args[2]) and isinstance(getattr(node.args[1], "value", None), str):
            return Asked(node.args[1].value, self.direct_test(hasattr_call(*node.args[:2])))
        return None

    @staticmethod
    def find_hasattr_names(node):
        names = set()
        if isinstance(node, (ast.Name, ast.Attribute, ast.Constant)):
            return names
        for item in ast.walk(node):
            if isinstance(item, ast.Call) and getattr(item.func, "id", "") == "hasattr" and len(item.args) == 2:
                item = item.args[1]
            elif isinstance(item, ast.Compare) and isinstance(item.ops[0], (ast.In, ast.NotIn)):
                item = item.left
            else:
                continue
            if isinstance(item, ast.Constant) and isinstance(item.value, str):
                names.add(item.value)
        return names

    def visit_If(self, node):
        true, false = self.evaluate(node.test)
        self.value(node.test)
        live, env = self.live, dict(self.env)
        likely, (likely_true, likely_false) = self.likely, self.expected(node.test, true, false)
        names = self.hasattr_names(node.test) if true & false else set()
        added = names - self.tolerated
        self.tolerated |= added
        when_false = self.narrow(node.test, False)
        self.env.update(self.narrow(node.test, True))
        chosen = asks_for_value(node.test)
        self.chosen += chosen
        self.live, self.likely = live & true, likely & likely_true
        after_body = self.block(node.body)
        body_env, self.env = self.env, {**env, **when_false}
        self.live, self.likely = live & false, likely & likely_false
        after_else = self.block(node.orelse)
        self.chosen -= chosen
        body_ends, else_ends = self.terminates(node.body), self.terminates(node.orelse)
        if not body_ends:
            self.likely = likely & likely_true if else_ends else likely
        if body_ends:
            pass                                      # keep the environment of the else branch
        elif else_ends:
            self.env = body_env
        else:
            merged = {k: v for k, v in self.env.items() if body_env.get(k) == v}
            for one, other in ((self.env, body_env), (body_env, self.env)):
                # A conditional import leaves the name undefined in the other branch.
                merged.update({k: v for k, v in one.items()
                               if k not in other and k not in env and isinstance(v, (Module, Class))})
            merged.update(self.merge_choices(body_env, after_body, self.env, after_else))
            self.env = merged
        self.live = after_body | after_else
        # `if not hasattr(...): return` protects the rest of the block as well.
        if not body_ends:
            self.tolerated -= added

    def expected(self, test, true, false):
        """The versions for both branches of hasattr(unknown, "name"), if every such object has the name."""
        everything = self.api.all
        if self.hasattr_names(test) and (true == everything) != (false == everything):
            return (true, everything & ~true) if false == everything else (everything & ~false, false)
        return everything, everything

    @staticmethod
    def terminates(body):
        if not body:
            return False
        last = body[-1]
        return isinstance(last, (ast.Return, ast.Raise, ast.Continue, ast.Break)) or (
            isinstance(last, ast.Expr) and isinstance(last.value, ast.Call)
            and dotted(last.value.func) in ("self.skipTest", "pytest.skip", "sys.exit"))

    def visit_Try(self, node):
        caught = set()
        for handler in node.handlers:
            if handler.type is None:
                caught.add("Exception")
            else:
                caught |= {getattr(n, "id", getattr(n, "attr", "")) for n in ast.walk(handler.type)}
        guard = bool(caught & GUARD_ERRORS)
        before = dict(self.env)
        self.protected += guard
        self.block(node.body)
        self.protected -= guard
        ends = [] if self.terminates(node.body) else [self.env]
        # A handler runs because something was missing, so its versions are unknown.
        self.protected += guard
        for handler in node.handlers:
            self.env = {k: v for k, v in before.items() if (ends[0] if ends else before).get(k) == v}
            self.block(handler.body)
            if not self.terminates(handler.body):
                ends.append(self.env)
        self.protected -= guard
        if ends:
            # A name that only the body or a handler sets was set by an import, or is undefined.
            self.env = {k: v for env in ends for k, v in env.items()
                        if all(other.get(k, None if k in before else v) == v for other in ends)}
        self.block(node.orelse)
        self.block(node.finalbody)

    def from_outside(self, node, name):
        """Whether an imported module is the add-on's own, or one that Python removed, which is reported."""
        top = name.split(".")[0]
        if top not in MODULES:
            return False
        own = top in self.project.modules or PurePath(self.path).name == "setup.py"        # never runs in Blender
        if top in REMOVED_MODULES and not own:
            self.report(node, top, self.api.symbols[top]["m"])
        return own or top in REMOVED_MODULES

    def visit_Import(self, node):
        for alias in node.names:
            name = alias.name
            self.project.flow.reach(name.split(".")[-1], self.live)
            if self.from_outside(node, name):
                self.env.pop(alias.asname or name.split(".")[0], None)
            elif name.split(".")[0] in ("bpy",) or name in self.api.symbols:
                entry = self.api.symbols.get(name)
                if entry:
                    self.report(node, name, entry["m"])
                self.env[alias.asname or name.split(".")[0]] = Module(name if alias.asname else name.split(".")[0])
            else:
                self.env.pop(alias.asname or name.split(".")[0], None)

    def visit_ImportFrom(self, node):
        for alias in node.names:
            local = alias.asname or alias.name
            self.env.pop(local, None)
            if alias.name == "*" and node.level:
                self.env.setdefault("bpy", Module("bpy"))        # shared imports of the add-on
            for name in (node.module or "").split(".")[-1], alias.name:
                self.project.flow.reach(name, self.live)
            if node.level or not node.module or self.from_outside(node, node.module) \
                    or node.module not in self.api.symbols:
                continue
            entry = self.api.symbols[node.module]
            self.report(node, node.module, entry["m"])
            value = self.module_member(node, node.module, alias.name)
            if value is not None:
                self.env[local] = value

    def forget(self, path):
        """Drop what is known about a name or attribute path and everything below it."""
        for key in [k for k in self.env if k == path or k.startswith(path + ".")]:
            del self.env[key]

    def assign(self, target, value, placeholder=False):
        if placeholder:
            pass
        elif isinstance(target, ast.Attribute):
            if self.current_class and getattr(target.value, "id", "") == "self":
                self.project.flow.merge(self.project.flow.fields, (self.current_class, target.attr), value)
            else:
                self.project.flow.shared.add(target.attr)
        elif isinstance(target, ast.Name) and self.current_class and self.current is None:
            self.project.flow.merge(self.project.flow.fields, (self.current_class, target.id), value)
        if isinstance(target, (ast.Name, ast.Attribute)):
            if isinstance(target, ast.Attribute):
                self.value(target)
            path = dotted(target)
            if path:
                self.forget(path)
                if value is not None:
                    self.env[path] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            items = self.element(value)
            for item in target.elts:
                self.assign(item, items)
        elif isinstance(target, ast.Starred):
            self.assign(target.value, None)
        else:
            self.value(target)

    def assign_items(self, target, iterable, value):
        """Bind the variables of a loop, also in `for i, x in enumerate(...)` and `for a, b in zip(...)`."""
        name = getattr(iterable.func, "id", None) if isinstance(iterable, ast.Call) else None
        if name in ("enumerate", "zip") and isinstance(target, ast.Tuple) and iterable.args:
            sources = [None, iterable.args[0]] if name == "enumerate" else iterable.args
            if len(sources) == len(target.elts):
                for item, source in zip(target.elts, sources):
                    self.assign(item, self.element(self.quiet_value(source)) if source is not None else None)
                return
        elif isinstance(target, ast.Tuple):
            self.assign(target, None)           # items() and other pairs
            return
        self.assign(target, self.element(value))

    def visit_Assign(self, node):
        value = self.value(node.value)
        pairs = list(self.unpack(node.targets[0], node.value)) if len(node.targets) == 1 else []
        if len(pairs) > 1:
            for target, value in [(target, self.quiet_value(item)) for target, item in pairs]:
                self.assign(target, value)
            return
        if isinstance(node.value, ast.Constant) and node.value.value is None:
            # Not the value it will have when it is used.
            for target in node.targets:
                self.assign(target, None, placeholder=True)
            return
        for target in node.targets:
            if isinstance(target, ast.Attribute):
                self.check_assigned_enum(target, node.value)
            self.assign(target, value or self.asked_by(node.value) if isinstance(target, ast.Attribute) else value)
            self.store_test(target, node.value)
            self.store_choice(target, node.value)

    def unpack(self, target, value):
        """The single assignments in a, (b, c) = 1, (2, 3)."""
        if isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple) and len(target.elts) == len(value.elts):
            for item, part in zip(target.elts, value.elts):
                yield from self.unpack(item, part)
        else:
            yield target, value

    def check_assigned_enum(self, target, value):
        if not isinstance(value, (ast.Constant, ast.Set, ast.IfExp)):
            return
        path = dotted(target) or ""
        if path.startswith("bpy.") and "bpy" not in self.env:
            return                      # a stand-in for tests
        if path.endswith("render.engine"):
            for constant in self.constants(value):
                self.check_engine(constant)
            return
        owner = self.value(target.value)
        if isinstance(owner, Properties):
            entry = self.api.symbols[owner.operator]
            self.check_enum(value, f"{owner.operator}({target.attr})", entry.get("pe", {}).get(target.attr), entry["m"])
        if target.attr == "file_format" and (isinstance(owner, Typed) and "ImageFormatSettings" in owner.types
                                             or path.endswith("render.image_settings.file_format")):
            for constant in self.constants(value):
                if constant.value == "FFMPEG":
                    self.check_video(constant)
        for name, mask in owner.types.items() if isinstance(owner, Typed) else ():
            for m, entry in self.api.member(name, target.attr):
                self.check_enum(value, f"{name}.{target.attr}", entry.get("e"), m & mask)

    def check_case(self, node, symbol, values, exists):
        """'cycles' instead of 'CYCLES'."""
        value = getattr(node, "value", None)
        if isinstance(value, str) and value not in values and value.upper() in values:
            self.report_everywhere(node, f"{symbol} = '{value}'", "does not exist in any Blender version",
                                   f"use '{value.upper()}'", exists)

    def check_engine(self, node):
        self.check_case(node, "RenderSettings.engine", ENGINES, self.api.all)
        next_versions = self.api.select(minimum=(4, 2), maximum=(4, 5))
        if node.value == "BLENDER_EEVEE_NEXT":
            self.report(node, "render engine 'BLENDER_EEVEE_NEXT'", next_versions, hint="since 5.0 use 'BLENDER_EEVEE'")
        elif node.value == "BLENDER_EEVEE":
            self.report(node, "render engine 'BLENDER_EEVEE'", self.api.all & ~next_versions,
                        hint="use 'BLENDER_EEVEE_NEXT' in 4.2-4.5")

    def visit_AnnAssign(self, node):
        value = self.value(node.value) if node.value else None
        kind = node.annotation
        if self.current is None:
            self.value(kind)
        if isinstance(kind, ast.Call) and last_name(kind.func) == "PointerProperty":
            kind = next((k.value for k in kind.keywords if k.arg == "type"), None)
        self.assign(node.target, self.annotated(kind) or value)

    def visit_AugAssign(self, node):
        self.value(node.value)
        self.value(node.target)
        if dotted(node.target):
            self.forget(dotted(node.target))

    def value_NamedExpr(self, node):
        value = self.value(node.value)
        self.assign(node.target, value)
        self.store_test(node.target, node.value)
        return value

    def forget_assigned(self, loop):
        """Names rebound inside a loop have no single value there."""
        if loop not in self.stored:
            self.stored[loop] = {dotted(node) for statement in loop.body for node in ast.walk(statement)
                                 if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Store)}
        for path in self.stored[loop] - {None}:
            self.forget(path)

    def visit_For(self, node):
        items = self.value(node.iter)
        self.forget_assigned(node)
        self.assign_items(node.target, node.iter, items)
        # Without the name there is nothing to loop over.
        asked = self.stored_test(node.iter) or self.asked_by_getattr(node.iter)
        live = self.live
        if asked and asked.answer:
            self.live &= asked.answer[0]
        self.block(node.body)
        self.live = live
        self.forget_assigned(node)
        self.block(node.orelse)

    visit_AsyncFor = visit_For

    def visit_While(self, node):
        self.forget_assigned(node)
        true, live = self.evaluate(node.test)[0], self.live
        self.value(node.test)
        self.live &= true
        self.block(node.body)
        self.live = live
        self.forget_assigned(node)
        self.block(node.orelse)

    def visit_With(self, node):
        for item in node.items:
            value = self.value(item.context_expr)
            if item.optional_vars is not None:
                self.assign(item.optional_vars, None if isinstance(value, Typed) else value)
        suppress = any("suppress" in (dotted(getattr(i.context_expr, "func", None)) or "") for i in node.items)
        self.protected += suppress
        self.live = self.block(node.body) or self.live
        self.protected -= suppress

    visit_AsyncWith = visit_With

    def visit_Assert(self, node):
        true = self.evaluate(node.test)[0]
        self.generic_visit(node)
        self.live &= true
        self.env.update(self.narrow(node.test, True))

    def visit_Match(self, node):
        self.value(node.subject)
        live, left, reached, env = self.live, self.live, 0, self.env
        for case in node.cases:
            true = false = self.api.all
            pattern = case.pattern
            if isinstance(pattern, ast.MatchValue):
                true, false = self.evaluate(ast.Compare(node.subject, [ast.Eq()], [pattern.value]))
            elif isinstance(pattern, ast.MatchAs) and pattern.pattern is None:
                false = 0
            self.live, self.env = left & true, dict(env)
            for item in ast.walk(pattern):
                if getattr(item, "name", None):
                    self.forget(item.name)
            if case.guard:
                self.value(case.guard)
                self.live &= self.evaluate(case.guard)[0]
                false = self.api.all
            reached |= self.block(case.body)
            left &= false
        self.live, self.env = (reached | left) or live, env
        for case in node.cases:
            self.forget_assigned(case)

    def visit_ClassDef(self, node):
        saved, saved_env = (self.class_draws, self.in_class), dict(self.env)
        self.in_class = True
        outer, self.current_class = self.current_class, node
        self.class_draws = self.project.draws(node)
        self.check_init(node, [self.value(base) for base in node.bases])
        self.block(node.body)
        (self.class_draws, self.in_class), self.env = saved, saved_env
        self.current_class = outer

    def visit_FunctionDef(self, node):
        for decorator in node.decorator_list:
            self.value(decorator)
        self.function(node)
        self.env.pop(node.name, None)

    visit_AsyncFunctionDef = visit_FunctionDef

    def function(self, node):
        saved = self.env
        self.env = dict(saved)
        args = node.args
        for default in args.defaults + [d for d in args.kw_defaults if d]:
            self.value(default)
        everything = args.posonlyargs + args.args + args.kwonlyargs + [a for a in (args.vararg, args.kwarg) if a]
        if isinstance(node, SCOPES[:2]) and not self.file.lazy_annotations:
            for annotation in [node.returns] + [arg.annotation for arg in everything]:
                self.value(annotation)          # runs when the function is defined
        for arg in everything:
            value = self.annotated(arg.annotation) if isinstance(node, SCOPES[:2]) else None
            self.forget(arg.arg)
            value = value or self.project.flow.argument(node, arg.arg)
            if value:
                self.env[arg.arg] = value
            elif arg.arg in KNOWN_ARGUMENTS and not getattr(arg, "annotation", None):
                self.env[arg.arg] = self.typed(KNOWN_ARGUMENTS[arg.arg])
        for arg, default in zip(args.args[::-1], args.defaults[::-1]):
            if isinstance(default, (ast.Name, ast.Attribute, ast.Compare)):
                true, false = self.evaluate(default)
                if not true & false and true and false:         # def f(use_old=IS_OLD_BLENDER)
                    self.env[f"{arg.arg}.?"] = Asked("", (true, false))
        names = [arg.arg for arg in args.args]
        if names[:2] == ["self", "context"] and not self.in_class:
            self.env["self.layout"] = self.typed("UILayout")      # appended to a menu or panel
        protected, self.protected = self.protected, 0
        live, self.live = self.live, self.project.flow.reached(node, self.live)
        current, self.current = self.current, None if isinstance(node, ast.Lambda) else node
        if isinstance(node, ast.Lambda):
            self.protected = protected
            self.value(node.body)
        else:
            self.block(node.body)
        self.live = live
        self.protected, self.env, self.current = protected, saved, current


def check_sources(api, sources, target, unsure=False):
    """Check {path: source text}. Returns (issues, [(path, syntax error)]).

    `target`: the versions to check, or {path: versions} when files differ.
    `unsure`: also report names on objects of unknown type.
    """
    if not isinstance(target, dict):
        target = dict.fromkeys(sources, target)
    trees, errors = {}, []
    for path, source in sources.items():
        try:
            trees[path] = ast.parse(source)
            ast.dump(trees[path])           # fails here, not later, when the code is nested too deeply
        except (SyntaxError, ValueError) as error:
            errors.append((path, error))
        except (RecursionError, MemoryError):
            trees.pop(path, None)
            errors.append((path, TOO_DEEP))
    project = Project(api, trees, unsure)
    relevant = [path for path in trees if RELEVANT.search(sources[path])]
    for _ in range(ROUNDS):
        issues = []
        project.flow = Flow(project.guards.definitions, project.flow)
        for path in list(relevant):
            try:
                issues += Checker(project, path, sources[path], trees[path], target[path]).run()
            except RecursionError:
                relevant.remove(path)
                errors.append((path, TOO_DEEP))
        project.flow.known = None
    return issues, errors
