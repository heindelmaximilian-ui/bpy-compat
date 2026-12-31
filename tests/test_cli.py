import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from bpy_compat.cli import main

MANIFEST = 'schema_version = "1.0.0"\nblender_version_min = "4.2.0"\n'


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(map(str, args)))
    return code, out.getvalue(), err.getvalue()


class CommandLine(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def write(self, name, text):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_range_from_manifest(self):
        self.write("addon/blender_manifest.toml", MANIFEST)
        self.write("addon/__init__.py", "import bgl\n")
        code, out, _ = run(self.folder / "addon")
        self.assertEqual(code, 1)
        self.assertIn("minimum from blender_manifest.toml", out)
        self.assertEqual(run(self.folder / "addon", "--max", "4.5")[0], 0)
        self.assertEqual(run(self.folder / "addon", "--exit-zero")[0], 0)

    def test_range_from_bl_info(self):
        self.write("__init__.py", "bl_info = {'blender': (4, 1, 0)}\nimport bpy\n")
        self.assertIn("4.1-", run(self.folder)[1])

    def test_zip(self):
        path = self.folder / "addon.zip"
        with zipfile.ZipFile(path, "w") as file:
            file.writestr("addon/blender_manifest.toml", MANIFEST)
            file.writestr("addon/__init__.py", "import bgl\n")
            file.writestr("../outside.py", "import bgl\n")
        code, out, _ = run(path, "--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual({i["path"] for i in json.loads(out)["issues"]},
                         {path.as_posix() + "/addon/__init__.py", path.as_posix() + "/outside.py"})
        self.assertFalse((self.folder.parent / "outside.py").exists())

    def test_unreadable_input(self):
        self.assertEqual(run(self.folder / "missing")[0], 2)
        self.assertEqual(run(self.folder)[0], 2)
        self.assertEqual(run(self.write("broken.zip", "no zip"))[0], 2)
        code, _, err = run(self.write("broken.py", "import bpy\ndef (:\n"))
        self.assertEqual(code, 2)
        self.assertIn("broken.py", err)

    def test_deeply_nested_code(self):
        path = self.write("deep.py", "import bpy\nx = " + " + ".join(["bpy.x"] * 5000))
        code, _, err = run(path)
        self.assertEqual(code, 2)
        self.assertIn("nested too deeply", err)
        path = self.write("less_deep.py", "import bpy\nx = " + " + ".join(["bpy.x"] * 900))
        self.assertIn(run(path)[0], (0, 2))         # depends on the Python version

    def test_manifest_wins_over_bl_info(self):
        self.write("a/blender_manifest.toml", MANIFEST)
        self.write("a/__init__.py", "bl_info = {'blender': (3, 0, 0)}\nimport bpy\n")
        self.assertIn("for Blender 4.2-", run(self.folder)[1])

    def test_unsure(self):
        path = self.write("a.py", "import bpy, other\nclass A:\n    file_slots = other.base_path = 1\n"
                          "def f(x, y):\n    x.use_mask_layer\n    y.file_slots\n    x.unknown_name\n"
                          "    other.use_mask_layer\n")
        self.assertEqual(run(path)[0], 0)
        code, out, _ = run(path, "--unsure", "--format", "json")
        self.assertEqual(code, 1)
        self.assertIn(5, [i["line"] for i in json.loads(out)["issues"]])
        self.assertNotIn(7, [i["line"] for i in json.loads(out)["issues"]])
        self.assertNotIn(8, [i["line"] for i in json.loads(out)["issues"]])

    def test_several_addons_in_one_folder(self):
        for name, minimum in (("old", "(3, 0, 0)"), ("new", "(4, 1, 0)")):
            self.write(f"{name}.py", f"bl_info = {{'blender': {minimum}}}\nimport bpy\nbpy.context.temp_override()\n")
        code, out, _ = run(self.folder, "--format", "json")
        self.assertEqual([Path(i["path"]).name for i in json.loads(out)["issues"]], ["old.py"])

    def test_package_with_its_own_minimum(self):
        self.write("a/__init__.py", "bl_info = {'blender': (3, 0, 0)}\n")
        self.write("b/__init__.py", "bl_info = {'blender': (4, 1, 0)}\n")
        self.write("b/deep/tool.py", "import bpy\nbpy.context.temp_override()\n")
        self.assertEqual(run(self.folder)[0], 0)

    def test_console_that_cannot_show_a_file_name(self):
        self.write("\u0430\u0434\u0434\u043e\u043d.py", "import bgl\n")
        done = subprocess.run([sys.executable, "-m", "bpy_compat", str(self.folder)], capture_output=True, text=True,
                              env={**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONPATH": os.pathsep.join(sys.path)})
        self.assertEqual((done.returncode, done.stderr), (1, ""))
        self.assertIn("\\u0434", done.stdout)

    def test_no_python_warnings_about_the_checked_code(self):
        self.write("a.py", 'import re\nre.compile("\\*")\n')
        done = subprocess.run([sys.executable, "-m", "bpy_compat", str(self.folder)], capture_output=True, text=True,
                              env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
        self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_same_problem_in_many_places(self):
        self.write("a.py", "import bgl\nimport bpy\nimport bgl\nimport bgl\n")
        self.write("b.py", "import bgl\n")
        out = run(self.folder)[1].splitlines()
        self.assertEqual(len(out), 4)
        self.assertIn("a.py:1:1: bgl", out[0])
        self.assertEqual(out[1], "    also in lines 3, 4")
        self.assertEqual(out[2], f"    also in {(self.folder / 'b.py').as_posix()}, line 1")
        self.assertTrue(out[3].startswith("4 problems (1 different) in 2 files"), out[3])
        self.assertEqual(len(json.loads(run(self.folder, "--format", "json")[1])["issues"]), 4)

    def test_compiled_modules(self):
        self.write("addon/blender_manifest.toml", MANIFEST)
        self.write("addon/__init__.py", "import bpy\n")
        self.write("addon/fast.cp311-win_amd64.pyd", "")
        self.write("addon/both.cpython-37m-darwin.so", "")
        self.write("addon/both.cpython-311-x86_64-linux-gnu.so", "")
        self.write("addon/lib/both.cpython-313-x86_64-linux-gnu.so", "")
        self.write("addon/wheels/old-1.0-cp311-cp311-win_amd64.whl", "")
        self.write("addon/wheels/stable-1.0-cp37-abi3-win_amd64.whl", "")
        self.write("addon/wheels/pure-1.0-py3-none-any.whl", "")
        expected = [("fast", ["5.1", "5.2", "5.3"]), ("old", ["5.1", "5.2", "5.3"])]
        archive = self.folder / "addon.zip"
        with zipfile.ZipFile(archive, "w") as file:
            for path in (self.folder / "addon").rglob("*.*"):
                file.write(path, path.relative_to(self.folder))
        for path in self.folder / "addon", archive:
            issues = json.loads(run(path, "--format", "json")[1])["issues"]
            self.assertEqual([(i["symbol"], i["missing_in"]) for i in issues], expected)
            self.assertTrue(issues[0]["path"].startswith(path.as_posix() + "/"))

    def test_github_format(self):
        path = self.write("a.py", "import bgl\n")
        summary = self.folder / "summary.md"
        with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
            out = run(path, "--format", "github")[1]
        self.assertIn(f"::error file={path.as_posix()},line=1,col=1,title=bpy-compat::bgl", out)
        text = summary.read_text(encoding="utf-8")
        self.assertIn("| 4.5 | ok |\n| 5.0 | 1 problem |", text)
        self.assertIn(f"{path.as_posix()}:1: bgl does not exist", text)


if __name__ == "__main__":
    unittest.main()
