# Contributing

A wrong or missing report is the most useful thing you can send: open an issue with the smallest code that
shows it and the Blender version you tried it in.

You do not need Blender for most changes, and there is nothing to install:

```bash
git clone https://github.com/heindelmaximilian-ui/bpy-compat && cd bpy-compat
PYTHONPATH=src python3 -m unittest discover -s tests
```

## Good places to start

- **A replacement hint.** `src/bpy_compat/hints.py` maps old names to advice. Find the new name with
  `--lookup`, add one line and run the tests: they check that the old name is gone and the new one exists.
- **A wrong report.** Copy the code into a test in `tests/test_checker.py` and see it fail. `self.check(code)` expects
  no report, `self.check(code, "Scene.node_tree")` expects exactly that one.
- **A statement for `tests/blender/snippets.py`**, if you have Blender installed. It is executed in Blender, and the
  result is compared with what bpy-compat predicts.

## Pull requests

1. Open an issue first if the change is large, so that no work is wasted.
2. New behaviour and fixed bugs need a test that fails without the change.
3. `ruff check .` and the tests must pass. The same checks run on every pull request.
4. bpy-compat stays free of dependencies, and never runs the code it checks.
5. A missed problem is better than a false one. When in doubt, stay silent, or report it only with `--unsure`.

Using AI tools is fine. Say so in the pull request, and only send what you have checked and can explain.

How the code is organised:

| File | Task |
| --- | --- |
| `api.py` | answers what exists in which version, from `api_index.json.gz` |
| `checker.py` | walks through the add-on, follows types and reports |
| `external.py` | knows the Python and NumPy in each Blender version and what they removed |
| `guards.py` | works out for which versions a condition is true |
| `flow.py` | what the add-on's own functions receive and return |
| `mcp.py` | server for AI assistants |
| `cli.py`, `lookup.py` | command line; `web/` is the page that runs them in the browser |

## Adding a Blender release

1. Add the version to `VERSIONS` in `tools/fetch_stubs.py`. If fake-bpy-module has no package for it yet, add
   it to `FROM_LATEST` too.
2. Ask every Blender from 2.93 on what it contains. The dumps are not in the repository because of their size:

   ```bash
   blender --background --factory-startup --python tools/dump_blender.py -- dumps/X.Y.json.gz
   ```
3. Build the index:

   ```bash
   python3 tools/fetch_stubs.py stubs
   python3 tools/build_index.py stubs dumps src/bpy_compat/api_index.json.gz
   ```
4. Compare the index with the new release, run the statements in `tests/blender/snippets.py` in it, then the tests:

   ```bash
   blender --background --factory-startup --python tools/verify_index.py
   blender --background --factory-startup --python tests/blender/run_snippets.py
   ```

   If Blender crashes, the script's description explains how to skip a statement.

If the new release renames node types or sockets, run steps 2 and 3 twice: the second dump finds out which old
names Blender still accepts.

## Releasing

1. Set the version in `src/bpy_compat/__init__.py` and `server.json`, and describe the changes in `CHANGELOG.md`.
2. Publish a GitHub release with the tag `vX.Y.Z`. The workflow builds the package and sends it to PyPI.

To try the web page: `pip wheel --no-deps -w web . && mv web/*.whl web/bpy_compat.whl`, then
`python3 -m http.server -d web`.
