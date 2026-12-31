# bpy-compat

<!-- mcp-name: io.github.heindelmaximilian-ui/bpy-compat -->

[![test](https://github.com/heindelmaximilian-ui/bpy-compat/actions/workflows/test.yml/badge.svg)](https://github.com/heindelmaximilian-ui/bpy-compat/actions/workflows/test.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/heindelmaximilian-ui/bpy-compat/badge)](https://scorecard.dev/viewer/?uri=github.com/heindelmaximilian-ui/bpy-compat)

**Find out which Blender versions your add-on really works with, without starting Blender.**

Most Blender releases remove or rename parts of the Python API. You usually learn about it from a bug
report. `bpy-compat` reads your code, compares it with the API of Blender 2.83 to 5.3 and tells you
what breaks where:

```console
$ bpy-compat my_addon --matrix
my_addon/bake.py:4:1: bgl does not exist in Blender 5.0-5.3 (available: 2.83-4.5); use the gpu module
my_addon/bake.py:9:9: Mesh.use_auto_smooth does not exist in Blender 4.1-5.3 (available: 2.83-4.0); since 4.1 sharp edges are always respected; see Mesh.set_sharp_from_angle

Blender  result
4.0      ok
4.1      1 problem
...
5.0      2 problems
```

**[Try it in your browser](https://heindelmaximilian-ui.github.io/bpy-compat/)**: drop your add-on's ZIP on the page. Nothing is
installed or uploaded, the check runs on your computer.

Did an AI write the script? [Paste it there](https://heindelmaximilian-ui.github.io/bpy-compat/), or
[connect bpy-compat to your AI assistant](#ai-assistants) so that it checks its own code.

## Usage

Python 3.9 or newer, no dependencies:

```bash
pip install bpy-compat
bpy-compat path/to/addon        # a folder, a Python file or the ZIP you are about to publish
```

The oldest version to check comes from `blender_version_min` in `blender_manifest.toml`, or from `bl_info`, or is 4.2
when neither exists. When a folder holds several add-ons, each is checked against its own range. The newest is
`blender_version_max` or the newest version bpy-compat knows.

| Option | Meaning |
| --- | --- |
| `--min 4.2`, `--max 5.0` | check this range instead |
| `--unsure` | also report likely problems: objects whose type is unknown, and names no Blender version ever had; finds more, but is wrong more often |
| `--matrix` | also print a result per Blender version |
| `--format json` / `github` | machine-readable output / annotations in pull requests |
| `--lookup NAME` | show in which versions a name exists, instead of checking files |
| `--mcp` | run as an MCP server, see [AI assistants](#ai-assistants) |
| `--exit-zero` | do not fail when problems are found |

The same problem in several places is reported once, followed by the other lines. `--format json` and `github` list every
place.

Exit codes: `0` no problems, `1` problems found, `2` something could not be checked.
Files are parsed by the Python that runs bpy-compat, so use one at least as new as your add-on needs.

### Look up a name

```console
$ bpy-compat --lookup Scene.node_tree
Scene.node_tree: 2.83-4.5; since 5.0 use Scene.compositing_node_group
$ bpy-compat --lookup Specular
ShaderNodeBsdfPrincipled input 'Specular': 2.83-3.6; since 4.0 the input is called 'Specular IOR Level'
```

### AI assistants

AI assistants learned Blender's API from years of old scripts and like to write calls that are gone, such as
`scene.node_tree`. `bpy-compat --mcp` is an [MCP](https://modelcontextprotocol.io) server that tells them which line is
wrong and what to use instead, before the script runs. It works offline, without Blender, next to any Blender MCP server.

After installing bpy-compat, in Claude Code:

```bash
claude mcp add bpy-compat -- bpy-compat --mcp
```

In other programs, add it to the list of MCP servers:

```json
{"mcpServers": {"bpy-compat": {"command": "bpy-compat", "args": ["--mcp"]}}}
```

The assistant gets two tools: `check_blender_code` checks a script for one Blender version or a range, and
`look_up_blender_name` shows where a name exists. Both only read text and never run code.

### GitHub Actions

```yaml
- uses: actions/checkout@v7
- uses: heindelmaximilian-ui/bpy-compat@v0.2.0
  with:
    path: my_addon      # default: the whole repository
    # min: "4.2"        # default: from blender_manifest.toml or bl_info
    # max: "5.3"        # default: newest known version
```

Problems appear next to the changed lines and on the summary page of the run, and the job fails.

### pre-commit

```yaml
- repo: https://github.com/heindelmaximilian-ui/bpy-compat
  rev: v0.2.0
  hooks:
    - id: bpy-compat
```

### JSON

`--format json` prints one object:

| Key | Content |
| --- | --- |
| `checked` | the Blender versions that were checked |
| `minimum_from` | where the oldest one comes from: a file name, `bl_info`, `--min`, or `null` for the default |
| `issues` | list of `path`, `line`, `column`, `symbol`, `message`, `hint` and `missing_in` (a list of versions) |
| `errors` | files that could not be read: `path` and `message` |

## What it finds

- modules, functions, classes and operators that do not exist in a version (`bgl`, `bpy.ops.export_mesh.stl`)
- attributes, followed through variables, loops, collections, calls, type annotations and checks such as
  `if obj.type == 'MESH'`
- renamed node sockets (`principled.inputs['Specular']`), removed node types and modifier types
- operator and function parameters, enum values, icon names, also names that no Blender version ever had
- code that still runs into an error although every name in it exists:
  - `obj["my_property"]` for a property registered with `bpy.props` (5.0)
  - `modifier["Socket_2"]` for inputs of a Geometry Nodes modifier (5.2)
  - `file_format = 'FFMPEG'` without `media_type = 'VIDEO'` (5.0)
  - `__init__` of an operator or panel that does not pass on its arguments (4.4)
- code that breaks because Blender ships a newer Python or NumPy: `import imp` or `distutils` (5.1), `collections.Mapping`
  (3.1), `np.float` (4.1), `np.NaN` (5.1)
- compiled modules (`.pyd`, `.so` and wheels) built only for a Python that a Blender version does not have
- `loop[uv_layer].select` of a BMesh (5.0)
- leftovers from Blender 2.7, such as `obj.select = True` or `scene.objects.link(obj)`
- names given as text: `layout.prop(scene.eevee, "use_bloom")`, `layout.operator("export_mesh.stl")`, menus,
  `keyframe_insert`, `getattr`. Blender silently leaves a missing button out of the panel, so this is easy to overlook
- context override dicts, old built-in shader names, EEVEE engine names

It works in both directions: API that was removed, and API that is newer than the minimum you declare.

It also knows two checks that look right but do not work:

- `hasattr(bpy.ops.wm, "stl_export")` is always true, even for invented names. Use `"stl_export" in dir(bpy.ops.wm)`.
- `hasattr(bpy.types.Action, "slots")` is always false, even where actions have slots. Use
  `"slots" in bpy.types.Action.bl_rna.properties`.

Code you already protected is left alone. bpy-compat works out for which versions a condition holds, even when
the check hides in a flag or a helper function from another file:

```python
def is_version(text): ...        # any small function that compares bpy.app.version
OLD = not is_version("4.1.0")

if OLD:
    mesh.use_auto_smooth = True  # fine
```

It follows types through your own functions, and knows when a function or file is only reached in some versions. It
also understands `hasattr`, `getattr(x, "name", None)`, `"Specular" in node.inputs`, early returns and `try`/`except`.
A check with the wrong version is still reported: that is how one real add-on breaks in 4.3 and 4.4, because it guards
`Material.shadow_method` with `version < (4, 5, 0)` although it was removed in 4.3.

Silence a single line with `# bpy-compat: ignore`.

## What it does not find

"No problems" is not a guarantee. bpy-compat only reports what it can resolve, so it skips objects whose type it
cannot work out (type annotations help, and `--unsure` reports likely cases) and most names it has never seen in any
Blender version. Apart from the cases above it does not notice API that still exists but behaves differently.
Conditions that depend on something other than the version, such as a stored setting, can cause a false report, and so
can names that another add-on adds to Blender's types. Test important releases in Blender as well.

## How accurate is it?

- The API data was compared with 18 real Blender releases, 2.93 to 5.3.
- The test suite compares its predictions with 361 statements that were executed in real Blenders.
- In the latest round on add-ons it had never seen, 40 of 45 reviewed findings were right, 3 were wrong and 2 were
  unclear. In the round before, 9 of 45 were wrong. Most causes are fixed.
- It does miss things: of 231 commits in which people repaired their add-on for a newer Blender, it points at the
  repaired place in 132.

[docs/accuracy.md](docs/accuracy.md) explains how this was measured, and where it was worse. Every wrong report helps:
[tell us about it](https://github.com/heindelmaximilian-ui/bpy-compat/issues/new/choose).

## Where the data comes from

Types and signatures come from [fake-bpy-module](https://github.com/nutti/fake-bpy-module), everything else from
the Blender releases themselves. To add a release, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Help and contributing

Questions, wrong reports and ideas are welcome in the [issues](https://github.com/heindelmaximilian-ui/bpy-compat/issues).
[CONTRIBUTING.md](CONTRIBUTING.md) gets you from a clone to a passing test in two commands. Security problems:
[SECURITY.md](SECURITY.md). Most of bpy-compat was written with Claude Code. It is not affiliated with the Blender
Foundation.
