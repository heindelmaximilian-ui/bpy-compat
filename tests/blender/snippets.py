"""Statements that work in some Blender versions and fail in others.

run_snippets.py executes them in real Blenders and records which ones fail;
test_against_blender.py checks that bpy-compat predicts exactly that.
"""

SETUP = """
import bpy, blf, gpu, bmesh, mathutils
context = bpy.context
scene = context.scene
mesh = bpy.data.meshes.new("m")
obj = bpy.data.objects.new("o", mesh)
scene.collection.objects.link(obj)
context.view_layer.objects.active = obj
obj.select_set(True)
material = bpy.data.materials.new("mat")
material.use_nodes = True
nodes = material.node_tree.nodes
principled = nodes.new("ShaderNodeBsdfPrincipled")
armature = bpy.data.armatures.new("a")
action = bpy.data.actions.new("act")
camera = bpy.data.cameras.new("c")
comp = bpy.data.node_groups.new("comp", "CompositorNodeTree").nodes
group = bpy.data.node_groups.new("g", "GeometryNodeTree")
sequencer = scene.sequence_editor_create()
"""

REGISTER = "bpy.types.Object.my = bpy.props.IntProperty()\n"
SOCKET = """modifier = obj.modifiers.new("gn", "NODES")
modifier.node_group = group
socket = group.interface.new_socket("R", in_out="INPUT", socket_type="NodeSocketFloat")
"""
OPERATOR = """class Test(bpy.types.Operator):
  bl_idname = "test.test"
  bl_label = "Test"
  def execute(self, context):
    return {{"FINISHED"}}
  def __init__({}):
"""
CALL = "bpy.utils.register_class(Test)\nbpy.ops.test.test()"

SNIPPETS = [
    # attributes and methods
    "mesh.use_auto_smooth = True", "mesh.auto_smooth_angle", "mesh.calc_normals()", "mesh.calc_normals_split()",
    "mesh.create_normals_split()", "mesh.free_normals_split()", "mesh.set_sharp_from_angle(angle=1.0)",
    "mesh.corner_normals", "mesh.shade_smooth()", "mesh.vertex_colors", "mesh.color_attributes", "mesh.attributes",
    "scene.node_tree", "scene.compositing_node_group", "action.fcurves", "action.groups", "action.slots",
    "action.layers", "group.inputs", "group.outputs", "group.interface.new_socket('x')", "armature.layers",
    "armature.collections", "obj.face_maps", "sequencer.sequences", "sequencer.strips", "sequencer.sequences_all",
    "material.shadow_method = 'NONE'", "material.surface_render_method = 'DITHERED'", "scene.eevee.use_bloom",
    "scene.eevee.use_gtao", "scene.eevee.use_raytracing", "scene.eevee.taa_samples",
    "scene.tool_settings.unified_paint_settings", "context.preferences.extensions", "context.temp_override()",
    "context.window_manager.clipboard", "bpy.data.hair_curves", "bpy.data.orphans_purge(do_recursive=True)",
    "camera.cycles", "context.scene.eevee.use_ssr", "obj.children_recursive", "scene.render.bake_type",
    "bpy.data.materials['mat'].use_nodes", "obj.modifiers.active", "armature.bones.active", "obj.data.name", "material.blend_method = 'BLEND'",
    # modules and functions
    "import bgl", "bpy.app.online_access", "bpy.app.handlers.save_post_fail", "bpy.utils.extension_path_user",
    "from bpy_extras.anim_utils import action_get_channelbag_for_slot", "blf.size(0, 12, 72)", "blf.size(0, 12)",
    "gpu.state.active_framebuffer_get", "gpu.types.GPUShaderCreateInfo", "gpu.platform.backend_type_get",
    # operators and their parameters
    "bpy.ops.export_mesh.stl.get_rna_type()", "bpy.ops.wm.stl_export.get_rna_type()",
    "bpy.ops.import_scene.obj.get_rna_type()", "bpy.ops.wm.obj_import.get_rna_type()",
    "bpy.ops.mesh.primitive_cube_add(size=1.0)", "bpy.ops.object.shade_smooth()",
    "bpy.ops.object.shade_smooth(use_auto_smooth=True)", "bpy.ops.object.shade_auto_smooth.get_rna_type()",
    "bpy.ops.object.select_all({'scene': scene}, action='SELECT')",
    "bpy.ops.transform.mirror(proportional_size=1.0)", "bpy.ops.mesh.loop_multi_select.get_rna_type()",
    "bmesh.ops.create_icosphere(bmesh.new(), subdivisions=1, radius=1.0)",
    "bmesh.ops.create_icosphere(bmesh.new(), subdivisions=1, diameter=1.0)",
    # nodes, sockets and enum values
    "nodes.new('ShaderNodeMixRGB')", "nodes.new('ShaderNodeMix')", "nodes.new('ShaderNodeTexMusgrave')",
    "nodes.new('ShaderNodeBsdfGlossy')", "nodes.new(type='ShaderNodeBsdfAnisotropic')",
    "principled.inputs['Specular']", "principled.inputs['Specular IOR Level']", "principled.inputs['Emission']",
    "principled.inputs['Emission Color']", "principled.inputs['Clearcoat']", "principled.inputs['Coat Weight']",
    "principled.inputs['Transmission']", "principled.inputs['Base Color']",
    "nodes.new('ShaderNodeValToRGB').inputs['Fac']", "nodes.new('ShaderNodeMixShader').inputs['Fac']",
    "comp.new('CompositorNodeBlur').size_x", "comp.new('CompositorNodeBlur').filter_type",
    "comp.new('CompositorNodeOutputFile').base_path", "comp.new('CompositorNodeOutputFile').file_slots",
    "comp.new('CompositorNodeScale').space", "nodes.new('ShaderNodeSeparateRGB')", "nodes.new('ShaderNodeSeparateColor')",
    "scene.render.engine = 'BLENDER_EEVEE'", "scene.render.engine = 'BLENDER_EEVEE_NEXT'",
    "obj.modifiers.new('x', 'SUBSURF')", "obj.modifiers.new('x', type='GREASE_PENCIL_NOISE')",
    "obj.modifiers.new('x', 'NODES')", "scene.render.image_settings.file_format = 'AVI_JPEG'",
    "scene.render.image_settings.file_format = 'PNG'",
    # added after the checker was finished, to test it on cases it was not built for
    "obj.visible_camera", "obj.cycles_visibility", "obj.display.show_shadows",
    "obj.pass_index", "obj.is_holdout", "obj.lightgroup", "obj.light_linking", "obj.instance_type",
    "mesh.polygons.add(1)", "mesh.edges.foreach_get", "mesh.has_crease_vertex", "mesh.sculpt_vertex_colors",
    "mesh.attributes.new('x', 'FLOAT', 'POINT')", "mesh.attributes.new('x', 'QUATERNION', 'POINT')",
    "mesh.uv_layers.new(name='u').uv", "mesh.skin_vertices", "mesh.remesh_mode = 'VOXEL'", "mesh.use_customdata_edge_crease",
    "scene.render.use_motion_blur", "scene.render.motion_blur_position", "scene.render.film_transparent",
    "scene.render.use_persistent_data", "scene.render.compositor_device = 'GPU'", "scene.render.ffmpeg.codec = 'AV1'",
    "scene.render.ffmpeg.codec = 'H265'", "scene.render.ffmpeg.format = 'MPEG4'", "scene.view_settings.view_transform",
    "scene.grease_pencil", "scene.annotation", "scene.simulation_frame_start", "scene.use_custom_simulation_range",
    "scene.time_jump_unit", "scene.eevee.shadow_cube_size", "scene.eevee.use_shadows", "scene.eevee.gi_diffuse_bounces",
    "scene.eevee.volumetric_samples", "scene.eevee.fast_gi_method", "scene.eevee.use_soft_shadows",
    "context.preferences.system.gpu_backend", "context.preferences.edit.use_global_undo",
    "context.preferences.system.use_online_access", "context.preferences.view.show_developer_ui",
    "bpy.data.grease_pencils", "bpy.data.grease_pencils_v3", "bpy.data.annotations", "bpy.data.pointclouds",
    "bpy.data.file_path_map", "bpy.data.brushes", "bpy.data.palettes.new('p')", "bpy.data.lights.new('l', 'POINT').use_shadow",
    "bpy.data.lights.new('l', 'SUN').shadow_cascade_count", "bpy.data.lights.new('l', type='AREA').temperature",
    "camera.composition_guide_color", "camera.dof.focus_distance", "bpy.data.worlds.new('w').use_sun_shadow",
    "bpy.data.worlds.new('w').node_tree", "material.use_raytrace_refraction",
    "material.displacement_method", "material.use_transparent_shadow",
    "action.frame_range", "action.use_frame_range", "action.id_root", "action.is_action_layered", "action.fcurve_ensure_for_datablock",
    "bpy.utils.user_resource('CONFIG')", "bpy.utils.make_rna_paths('A', 'b', 'c')", "bpy.app.timers.register",
    "bpy.app.binary_path_python", "bpy.app.build_options.usd", "bpy.app.handlers.annotation_pre",
    "bpy.app.handlers.blend_import_post", "bpy.app.handlers.xr_session_start_pre", "bpy.app.module", "bpy.app.portable",
    "import bl_math", "from bpy_extras.node_utils import connect_sockets", "from bpy_extras.io_utils import poll_file_object_drop",
    "gpu.capabilities.hdr_support_get", "gpu.capabilities.compute_shader_support_get", "gpu.shader.unbind", "gpu.compute.dispatch",
    "blf.draw_buffer", "blf.bind_imbuf", "mathutils.Matrix.LocRotScale", "bmesh.ops.join_triangles",
    "bpy.ops.wm.fbx_import.get_rna_type()", "bpy.ops.wm.collada_export.get_rna_type()", "bpy.ops.wm.grease_pencil_import_svg.get_rna_type()",
    "bpy.ops.export_scene.fbx.get_rna_type()", "bpy.ops.import_curve.svg.get_rna_type()",
    "bpy.ops.image.import_as_mesh_planes.get_rna_type()", "bpy.ops.object.gpencil_add(type='EMPTY')",
    "bpy.ops.object.grease_pencil_add(type='EMPTY')", "bpy.ops.object.light_add(type='SUN')",
    "bpy.ops.object.convert(target='CURVES')", "bpy.ops.mesh.primitive_monkey_add(size=2.0)",
    "bpy.ops.object.modifier_add(type='SURFACE_DEFORM')",
    "bpy.ops.object.empty_add(type='ARROWS')", "bpy.ops.object.text_add(radius=1.0)",
    "nodes.new('ShaderNodeBsdfHairPrincipled')", "nodes.new('ShaderNodeBsdfMetallic')", "nodes.new('ShaderNodeTexGabor')",
    "nodes.new('ShaderNodeBsdfVelvet')", "nodes.new('ShaderNodeTexPointDensity')", "nodes.new('ShaderNodeBsdfSheen')",
    "nodes.new('ShaderNodeTexNoise').inputs['Lacunarity']", "nodes.new('ShaderNodeTexNoise').noise_type = 'FBM'",
    "nodes.new('ShaderNodeTexVoronoi').inputs['Detail']", "nodes.new('ShaderNodeTexSky').sky_type = 'NISHITA'",
    "nodes.new('ShaderNodeMapRange').inputs['Value']", "nodes.new('ShaderNodeMath').operation = 'PINGPONG'",
    "group.nodes.new('GeometryNodeMenuSwitch')",
    "group.nodes.new('GeometryNodeObjectInfo').inputs['As Instance']", "group.nodes.new('GeometryNodeMeshBoolean').solver = 'MANIFOLD'",
    "group.nodes.new('GeometryNodeDistributePointsOnFaces').outputs['Rotation']", "group.is_modifier", "group.is_tool",
    "group.nodes.new('GeometryNodeSwitch').inputs['False']", "group.nodes.new('GeometryNodeTransform').mode",
    "group.nodes.new('FunctionNodeRotateEuler')",
    "comp.new('CompositorNodeGlare').glare_type", "comp.new('CompositorNodeMixRGB')", "comp.new('CompositorNodeKuwahara')",
    "sequencer.active_strip", "sequencer.strips.new_effect(name='c', type='COLOR', channel=1, frame_start=1, length=5)",
    "sequencer.strips.new_effect(name='c', type='COLOR', channel=1, frame_start=1, frame_end=5)",
    "armature.collections_all", "armature.edit_bones", "armature.display_type = 'STICK'", "armature.pose_position",
    # second round, written after types started to pass through functions and names given as text
    "obj.keyframe_insert('location')",
    "scene.eevee.driver_add('taa_render_samples')",
    "material.keyframe_insert('shadow_method')", "material.keyframe_insert('blend_method')", "camera.driver_add('lens')",
    "scene.path_resolve('render.use_persistent_data')", "scene.path_resolve('eevee.use_ssr')", "scene.path_resolve('eevee.use_raytracing')",
    "getattr(scene.eevee, 'use_ssr')", "getattr(scene.eevee, 'use_ssr', None)", "getattr(mesh, 'use_auto_smooth')",
    "getattr(mesh, 'use_auto_smooth', False)", "setattr(mesh, 'auto_smooth_angle', 1.0)", "setattr(scene.render, 'use_simplify', True)",
    "setattr(material, 'surface_render_method', 'BLENDED')", "setattr(scene, 'use_nodes', True)",
    "mesh.copy().calc_normals()", "mesh.copy().shade_flat()", "obj.copy().data.use_auto_smooth", "action.copy().fcurves",
    "action.copy().slots.new('OBJECT', 'x')", "material.copy().shadow_method = 'NONE'", "armature.copy().layers[0]",
    "armature.copy().collections.new('c')", "camera.copy().dof.use_dof", "scene.copy().node_tree", "group.copy().interface",
    "obj.evaluated_get(context.evaluated_depsgraph_get()).data.use_auto_smooth",
    "obj.evaluated_get(context.evaluated_depsgraph_get()).evaluated_geometry()",
    "obj.evaluated_get(context.evaluated_depsgraph_get()).to_mesh().calc_normals()",
    "def f(m):\n    return m.vertex_colors\nf(mesh)", "def f(m):\n    m.use_auto_smooth = True\nf(mesh)",
    "def f(m):\n    return m.shadow_method\nf(material)", "def f(a):\n    return a.groups\nf(action)",
    "def f(s):\n    return s.sequences_all\nf(sequencer)", "def f():\n    return bpy.context.scene\nf().compositing_node_group",
    "def f():\n    return bpy.context.scene.eevee\nf().use_gtao", "def f(g, name):\n    g.inputs.new('NodeSocketFloat', name)\nf(group, 'x')",
    "def f(o):\n    return o.data\nf(obj).corner_normals", "def f(tree):\n    return tree.interface\nf(group).new_socket('x')",
    "for i, m in enumerate(bpy.data.meshes):\n    m.use_auto_smooth", "for i, m in enumerate(bpy.data.materials):\n    m.use_backface_culling_shadow",
    "for a, b in zip(bpy.data.materials, bpy.data.meshes):\n    b.calc_tangents\n    a.shadow_method",
    "[m.auto_smooth_angle for m in bpy.data.meshes]", "{m.name: m.use_screen_refraction for m in bpy.data.materials}",
    "m, a = bpy.data.materials[0], bpy.data.actions[0]\na.fcurves", "m, a = bpy.data.materials[0], bpy.data.actions[0]\nm.use_sss_translucency",
    "group.is_type_mesh", "group.is_mode_edit", "group.color_tag", "group.default_group_node_width", "group.is_type_grease_pencil",
    "if bpy.app.version < (4, 1, 0):\n    mesh.use_auto_smooth", "if bpy.app.version < (4, 3, 0):\n    mesh.use_auto_smooth",
    "if bpy.app.version >= (4, 0, 0):\n    armature.collections", "if bpy.app.version >= (3, 6, 0):\n    armature.collections",
    "if hasattr(mesh, 'calc_normals'):\n    mesh.calc_normals()",
    "if 'slots' in bpy.types.Action.bl_rna.properties:\n    action.slots", "if 'slots' not in bpy.types.Action.bl_rna.properties:\n    action.slots",
    "def old():\n    mesh.calc_normals()\nif bpy.app.version < (4, 0):\n    old()", "def old():\n    mesh.calc_normals()\nold()",
    "try:\n    mesh.calc_normals()\nexcept AttributeError:\n    pass",
    "import re\nif float(re.match(r'\\d\\.\\d', bpy.app.version_string).group()) < 4.2:\n    scene.eevee.use_bloom",
    "major, minor = bpy.app.version[:2]\nif major * 100 + minor < 500:\n    scene.node_tree",
    "major, minor = bpy.app.version[:2]\nif major * 100 + minor <= 500:\n    scene.node_tree",
    "bpy.data.lights.new('l', 'AREA').shape = 'DISK'", "bpy.data.lights.new('l', 'SPOT').use_square", "bpy.data.lights.new('l', 'SUN').shadow_cascade_exponent",
    "bpy.data.lights.new('l', 'POINT').shadow_buffer_clip_start", "bpy.data.lights.new('l', 'AREA').use_shadow_jitter",
    "bpy.data.node_groups.new('s', 'ShaderNodeTree').inputs", "bpy.data.node_groups.new('s', 'ShaderNodeTree').interface.items_tree",
    "bpy.data.node_groups.new('s', 'ShaderNodeTree').nodes.new('ShaderNodeMixRGB').blend_type = 'MIX'",
    # the same names behave differently
    REGISTER + "obj.my = 5\nobj['my']", REGISTER + "obj.my = 5\nobj.my", REGISTER + "obj['other'] = 5\nobj['other']",
    "scene.render.image_settings.file_format = 'FFMPEG'",
    "s = scene.render.image_settings\nif bpy.app.version >= (5, 0, 0):\n    s.media_type = 'VIDEO'\ns.file_format = 'FFMPEG'",
    "scene.render.image_settings.file_format = 'PNG'",
    SOCKET + "modifier[socket.identifier] = 2.5", SOCKET + "modifier.keys()", SOCKET + "modifier.node_group",
    OPERATOR.format("self") + "    self.x = 1\n" + CALL,
    OPERATOR.format("self") + "    super(Test, self).__init__()\n" + CALL,
    OPERATOR.format("self, *args, **kwargs") + "    self.x = 1\n" + CALL,
    OPERATOR.format("self, *args, **kwargs") + "    super(Test, self).__init__(*args, **kwargs)\n    self.x = 1\n" + CALL,
    "def f(tree):\n    tree.new('ShaderNodeSeparateRGB')\nf(nodes)", "def f(tree):\n    tree.new('ShaderNodeTexMusgrave')\nf(nodes)",
    "def f(s: bpy.types.Sequence):\n    pass", "def f() -> bpy.types.Strip:\n    pass",
    # removed in 2.80
    "obj.select = True", "obj.hide", "obj.show_x_ray", "obj.draw_type", "obj.dupli_type", "obj.dupli_group", "obj.is_visible",
    "scene.update()", "scene.cursor_location", "scene.objects.link(obj)", "scene.objects.unlink(obj)", "scene.objects.active",
    "bpy.data.lamps", "bpy.data.groups", "bpy.context.user_preferences", "material.use_shadeless", "material.diffuse_intensity",
    "material.specular_hardness", "material.texture_slots", "scene.tool_settings.snap_element", "mesh.uv_textures",
    "bpy.utils.register_module(__name__)", "bpy.types.Lamp", "bpy.types.INFO_MT_file_export", "bpy.types.INFO_MT_mesh_add",
    "bpy.ops.object.lamp_add()", "bpy.ops.mesh.primitive_cube_add(radius=1)", "bpy.ops.mesh.primitive_cube_add(size=1)",
    "bpy.ops.mesh.primitive_plane_add(radius=1)", "bpy.ops.mesh.primitive_uv_sphere_add(radius=1)",
    "if not hasattr(obj, 'select_set'):\n    obj.select = True", "nodes.new('FunctionNodeCombineXYZ')",
    "nodes.new('ShaderNodeCombineXYZ')", "options = {'size': 1}\nbpy.ops.mesh.primitive_cube_add(**options)",
    "options = {'radius': 1}\nbpy.ops.mesh.primitive_cube_add(**options)",
    "options = {'radius': 1}\noptions.pop('radius')\nbpy.ops.mesh.primitive_cube_add(**options)",
    "action.id_root = 'OBJECT'", "action.id_root = 'KEY' if bpy.app.version >= (3, 0, 0) else 'OBJECT'",
    "if hasattr(bpy.ops.export_mesh, 'stl'):\n    bpy.ops.export_mesh.stl.get_rna_type()",
    "if 'stl' in dir(bpy.ops.export_mesh):\n    bpy.ops.export_mesh.stl.get_rna_type()",
    "if hasattr(bpy.types.Action, 'slots'):\n    raise AttributeError",
    "if hasattr(bpy.types.Scene, 'compositing_node_group'):\n    raise AttributeError",
]
