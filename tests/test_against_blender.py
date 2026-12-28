"""Compare predictions with what happened when the snippets ran in real Blenders."""
import json
import sys
import unittest
from pathlib import Path

from bpy_compat.api import Api
from bpy_compat.checker import check_sources

FOLDER = Path(__file__).with_name("blender")
sys.path.insert(0, str(FOLDER))
from snippets import SETUP  # noqa: E402

API = Api.load()
RESULTS = json.loads((FOLDER / "results.json").read_text())


class Reality(unittest.TestCase):
    def test_predictions(self):
        lines = SETUP.count("\n")
        for version, outcome in RESULTS.items():
            target = 1 << API.names.index(version)
            for snippet, error in outcome.items():
                with self.subTest(snippet, version=version):
                    issues, errors = check_sources(API, {"x.py": SETUP + snippet}, target)
                    self.assertFalse(errors)
                    predicted = any(issue.line > lines for issue in issues)
                    self.assertEqual(predicted, error is not None, error or "worked")


if __name__ == "__main__":
    unittest.main()
