import io
import json
import unittest
from pathlib import Path

from bpy_compat import __version__
from bpy_compat.api import Api
from bpy_compat.mcp import LEGACY, MODERN, respond, serve

VERSION = "io.modelcontextprotocol/protocolVersion"


def request(method, **params):
    return respond(json.dumps({"jsonrpc": "2.0", "id": 7, "method": method, "params": params}))


def call(tool, /, **arguments):
    result = request("tools/call", name=tool, arguments=arguments)["result"]
    return result["isError"], result["content"][0]["text"]


class Protocol(unittest.TestCase):
    def test_current_clients(self):
        result = request("server/discover", _meta={VERSION: MODERN})["result"]
        self.assertIn(MODERN, result["supportedVersions"])
        self.assertEqual(result["resultType"], "complete")

    def test_unsupported_version(self):
        error = request("tools/list", _meta={VERSION: "1900-01-01"})["error"]
        self.assertEqual((error["code"], error["data"]["requested"]), (-32022, "1900-01-01"))

    def test_older_clients(self):
        for version in LEGACY:
            self.assertEqual(request("initialize", protocolVersion=version)["result"]["protocolVersion"], version)
        self.assertEqual(request("initialize", protocolVersion="1900-01-01")["result"]["protocolVersion"], LEGACY[0])

    def test_notifications_get_no_answer(self):
        self.assertIsNone(respond('{"jsonrpc": "2.0", "method": "notifications/initialized"}'))

    def test_errors(self):
        self.assertEqual(request("nope")["error"]["code"], -32601)
        self.assertEqual(request("tools/call", name="nope")["error"]["code"], -32602)
        self.assertEqual(request("tools/call", name=["nope"])["error"]["code"], -32602)
        self.assertEqual(respond("{")["error"]["code"], -32700)
        self.assertEqual(respond("[]")["error"]["code"], -32600)

    def test_every_listed_tool_can_be_called(self):
        for tool in request("tools/list")["result"]["tools"]:
            arguments = dict.fromkeys(tool["inputSchema"]["required"], "import bpy")
            self.assertFalse(call(tool["name"], **arguments)[0])

    def test_stream(self):
        out = io.BytesIO()
        code = "# \u00fc \u4e2d\nimport bgl\n"
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "check_blender_code", "arguments": {"code": code}}}
        serve(io.BytesIO(json.dumps(message, ensure_ascii=False).encode() + b"\n\n{\n"), out)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("line 2: bgl", json.loads(lines[0])["result"]["content"][0]["text"])


class Tools(unittest.TestCase):
    def test_check(self):
        code = "import bpy\nbpy.context.scene.node_tree\n"
        failed, text = call("check_blender_code", code=code)
        self.assertFalse(failed)
        self.assertIn("1 problem for Blender " + Api.load().names[-1], text)
        self.assertIn("line 2: Scene.node_tree", text)
        self.assertIn("compositing_node_group", text)
        self.assertIn("No problems", call("check_blender_code", code=code, blender_version="4.2")[1])
        self.assertIn("1 problem", call("check_blender_code", code=code, blender_version="4.2.1 - 5.0")[1])

    def test_invented_names_are_less_certain(self):
        text = call("check_blender_code", code="import bpy\nbpy.context.scene.make_it_nice()\nbpy.ops.mesh.add_house()")[1]
        self.assertIn("0 problems", text)
        certain, unsure = text.split("Less certain")
        self.assertIn("Scene.make_it_nice", unsure)
        self.assertIn("bpy.ops.mesh.add_house", unsure)

    def test_mistakes_the_assistant_can_correct(self):
        for arguments in ({"code": "def"}, {}, {"code": 1}, {"code": "", "blender_version": "new"},
                          {"code": "", "blender_version": "9.9"}):
            self.assertTrue(call("check_blender_code", **arguments)[0], arguments)

    def test_look_up(self):
        self.assertIn("compositing_node_group", call("look_up_blender_name", name="Scene.node_tree")[1])
        self.assertIn("Similar", call("look_up_blender_name", name="Mesh.set_sharpness_by_angle")[1])


class Registry(unittest.TestCase):
    def test_entry_matches_the_package(self):
        root = Path(__file__).parents[1]
        entry = json.loads((root / "server.json").read_text(encoding="utf-8"))
        self.assertEqual({entry["version"], entry["packages"][0]["version"]}, {__version__})
        self.assertIn(f"<!-- mcp-name: {entry['name']} -->", (root / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
