"""MCP server: lets AI assistants check Blender code while they write it.

Speaks JSON-RPC over stdin and stdout, one message per line, in the current protocol (every request names its version)
and in the older ones that start with `initialize`. https://modelcontextprotocol.io/specification
"""
import json
import re
import sys

from . import __version__
from .api import Api
from .checker import check_sources, grouped
from .lookup import LIMIT, lookup, similar

MODERN = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
META = "io.modelcontextprotocol/"
INFO = {"name": "bpy-compat", "version": __version__}
INSTRUCTIONS = ("Blender's Python API changes in almost every release, so names you remember may be gone. "
                "Check Blender code before you run it or hand it over, and look up names you are not sure about.")
READ_ONLY = {"readOnlyHint": True, "openWorldHint": False}
TOOLS = [
    {
        "name": "check_blender_code",
        "title": "Check Blender code",
        "description": "Find Blender Python API (bpy) that does not exist in a Blender version: removed, renamed, not yet "
                       "added or never real. Names the line and often the replacement. The code is only read, never run. "
                       "Use it on every bpy script before running it or giving it to the user.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "The complete Python source"},
                "blender_version": {
                    "type": "string",
                    "description": "The version the code is for, such as 5.3, or a range such as 4.2-5.3. "
                                   "Default: the newest known version"},
            },
            "required": ["code"],
        },
        "annotations": READ_ONLY,
    },
    {
        "name": "look_up_blender_name",
        "title": "Look up a Blender API name",
        "description": "Show in which Blender versions a function, attribute, operator, node socket or icon exists, and "
                       "what replaces it.",
        "inputSchema": {
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Such as Scene.node_tree, bpy.ops.wm.obj_export, "
                                                                     "use_auto_smooth or Specular"}},
            "required": ["name"],
        },
        "annotations": READ_ONLY,
    },
]


class ProtocolError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.error = {"code": code, "message": message, **({"data": data} if data else {})}


def text_argument(arguments, name, default=None):
    value = arguments.get(name, default)
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a text")
    return value


def check_code(arguments):
    api = Api.load()
    code = text_argument(arguments, "code")
    wanted = text_argument(arguments, "blender_version", api.names[-1]).strip()
    match = re.fullmatch(r"(\d+)\.(\d+)(?:\.\d+)?(?:\s*-\s*(\d+)\.(\d+)(?:\.\d+)?)?", wanted)
    if not match:
        raise ValueError(f"blender_version must look like 5.3 or 4.2-5.3, not {wanted!r}")
    numbers = [int(n) for n in match.groups() if n is not None]
    target = api.select(tuple(numbers[:2]), tuple(numbers[-2:]))
    if not target:
        raise ValueError(f"Blender {wanted} is not known; known versions: {api.names[0]}-{api.names[-1]}")
    sure, errors = check_sources(api, {"code": code}, target)
    if errors:
        raise ValueError(f"The code cannot be read: {errors[0][1]}")
    known = {(issue.line, issue.symbol) for issue in sure}
    unsure = [i for i in check_sources(api, {"code": code}, target, unsure=True)[0] if (i.line, i.symbol) not in known]
    versions = api.label(target)
    if not sure and not unsure:
        return (f"No problems found for Blender {versions}. Only names whose type could be worked out were checked, "
                "so this is not a guarantee.")

    def lines(issues):
        return [f"line {', '.join(str(i.line) for i in (first, *others))}: {first.message}"
                + (f"; {first.hint}" if first.hint else "") for first, others in grouped(issues)]
    text = [f"{len(sure)} problem{'s' * (len(sure) != 1)} for Blender {versions}", *lines(sure)]
    if unsure:
        text += ["", "Less certain, verify these:", *lines(unsure)]
    return "\n".join(text)


def look_up(arguments):
    api = Api.load()
    name = text_argument(arguments, "name")
    found = lookup(api, name)
    if not found:
        close = similar(api, name)
        return (f"{name} is not known in any Blender version from {api.names[0]} to {api.names[-1]}."
                + (f" Similar: {', '.join(close)}" if close else ""))
    lines = [f"{full}: Blender {api.label(mask)}" + (f"; {hint}" if hint else "") for full, mask, hint in found[:LIMIT]]
    if len(found) > LIMIT:
        lines.append(f"... and {len(found) - LIMIT} more; use a longer name")
    return "\n".join(lines)


CALLS = {"check_blender_code": check_code, "look_up_blender_name": look_up}


def call_tool(params):
    name, arguments = params.get("name"), params.get("arguments") or {}
    if not isinstance(name, str) or name not in CALLS:
        raise ProtocolError(-32602, f"Unknown tool: {name}")
    try:
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")
        text, failed = CALLS[name](arguments), False
    except ValueError as error:         # the assistant can correct this itself
        text, failed = str(error), True
    return {"content": [{"type": "text", "text": text}], "isError": failed}


def answer(method, params):
    meta = params.get("_meta")
    asked = meta.get(META + "protocolVersion") if isinstance(meta, dict) else None
    if asked not in (None, MODERN):
        raise ProtocolError(-32022, "Unsupported protocol version", {"supported": [MODERN, *LEGACY], "requested": asked})
    if method == "initialize":
        version = params.get("protocolVersion")
        return {"protocolVersion": version if version in LEGACY else LEGACY[0], "capabilities": {"tools": {}},
                "serverInfo": INFO, "instructions": INSTRUCTIONS}
    if method == "ping":
        return {}
    if method == "server/discover":
        return {"supportedVersions": [MODERN, *LEGACY], "capabilities": {"tools": {}}, "instructions": INSTRUCTIONS,
                "_meta": {META + "serverInfo": INFO}, "ttlMs": 3600000, "cacheScope": "public"}
    if method == "tools/list":
        return {"tools": TOOLS, "ttlMs": 3600000, "cacheScope": "public"}
    if method == "tools/call":
        return call_tool(params)
    raise ProtocolError(-32601, f"Method not found: {method}")


def respond(line):
    """The response to one message, or None when it needs none."""
    try:
        message = json.loads(line)
    except (ValueError, RecursionError):
        return {"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}}
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        return {"jsonrpc": "2.0", "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in message:
        return None                     # a notification
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    try:
        params = message.get("params") or {}
        if not isinstance(params, dict):
            raise ProtocolError(-32602, "params must be an object")
        reply["result"] = {"resultType": "complete", **answer(message["method"], params)}
    except ProtocolError as error:
        reply["error"] = error.error
    except Exception as error:          # one bad request must not end the server
        print(f"bpy-compat: {type(error).__name__}: {error}", file=sys.stderr)
        reply["error"] = {"code": -32603, "message": "Internal error"}
    return reply


def serve(source=None, target=None):
    """Answer until the client closes stdin. Bytes, because Windows would use another encoding and line ending."""
    source, target = source or sys.stdin.buffer, target or sys.stdout.buffer
    for line in source:
        reply = respond(line) if line.strip() else None
        if reply:
            target.write(json.dumps(reply).encode() + b"\n")
            target.flush()
    return 0
