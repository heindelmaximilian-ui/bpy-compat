"""Record what each snippet does in the running Blender: null or the error.

blender --background --factory-startup --python tests/blender/run_snippets.py [-- SNIPPET_TO_SKIP ...]

If Blender itself crashes, skip the last snippet printed, or the one before it if that left broken data behind.
"""
import json
import re
import sys
from pathlib import Path

import bpy

FOLDER = Path(__file__).resolve().parent
sys.path.insert(0, str(FOLDER))
sys.dont_write_bytecode = True
from snippets import SETUP, SNIPPETS  # noqa: E402

skipped = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
outcome = {}
for snippet in SNIPPETS:
    if snippet in skipped:
        continue
    print("RUN", snippet, flush=True)
    bpy.ops.wm.read_factory_settings()
    names = {}
    exec(SETUP, names)
    try:
        exec(snippet, names)
        outcome[snippet] = None
    except Exception as error:
        text = f"{type(error).__name__}: {error}".strip().splitlines()[0]
        outcome[snippet] = re.sub(r" \(/.*", "", text)[:160]       # without the path of this Blender

path = FOLDER / "results.json"
results = json.loads(path.read_text()) if path.is_file() else {}
results["{}.{}".format(*bpy.app.version)] = outcome
ordered = dict(sorted(results.items(), key=lambda item: tuple(map(int, item[0].split(".")))))
path.write_text(json.dumps(ordered, indent=1) + "\n")
print("SNIPPETS", bpy.app.version_string, len(outcome), "run,", sum(map(bool, outcome.values())), "failed")
