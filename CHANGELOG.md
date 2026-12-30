# Changelog

Notable changes per release. Versions follow [semantic versioning](https://semver.org): before 1.0, a new minor version
may report more or fewer problems in the same code.

## 0.1.0

First release.

- Checks add-ons against Blender 2.83 to 5.3: folders, Python files and ZIP files
- Command line tool, GitHub Action, pre-commit hook and a web page that runs in the browser
- `--mcp` lets AI assistants check the Blender code they write, and the web page accepts pasted scripts
- `--lookup` shows in which versions a name exists
- Finds removed and renamed API, code that fails although every name exists (such as `modifier["Socket_2"]` since 5.2), and
  leftovers from Blender 2.7
