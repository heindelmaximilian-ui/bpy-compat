# Changelog

Notable changes per release. Versions follow [semantic versioning](https://semver.org): before 1.0, a new minor version
may report more or fewer problems in the same code.

## 0.2.0

- Finds what breaks with the Python and NumPy that Blender ships: removed modules such as `imp` and `distutils`, removed names
  such as `np.float`, `np.NaN` and `collections.Mapping`, and compiled modules built for another Python version
- Finds `loop[uv_layer].select` and `select_edge`, which Blender 5.0 removed from BMesh
- Understands checks of `sys.version_info` and `np.__version__`
- Reports the same problem in several places once, followed by the other lines; JSON and GitHub output still list every place

## 0.1.0

First release.

- Checks add-ons against Blender 2.83 to 5.3: folders, Python files and ZIP files
- Command line tool, GitHub Action, pre-commit hook and a web page that runs in the browser
- `--mcp` lets AI assistants check the Blender code they write, and the web page accepts pasted scripts
- `--lookup` shows in which versions a name exists
- Finds removed and renamed API, code that fails although every name exists (such as `modifier["Socket_2"]` since 5.2), and
  leftovers from Blender 2.7
