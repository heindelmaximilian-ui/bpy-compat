"""Feeds random add-ons to the checker. Finds crashes, hangs and reports that contradict themselves.

    PYTHONPATH=src python fuzz/fuzz_checker.py -max_total_time=300
"""
import sys
import warnings

import atheris

with atheris.instrument_imports():
    from bpy_compat.api import Api
    from bpy_compat.checker import check_sources
    from bpy_compat.lookup import lookup, similar

NAMES = ("bpy", "context", "scene", "obj", "mesh", "node", "self", "new", "f")
PATHS = ("bpy.context.scene", "bpy.context.object", "bpy.data.materials", "bpy.app.version", "bpy.types.Scene", "bgl")
MEMBERS = ("node_tree", "nodes", "inputs", "data", "use_auto_smooth", "eevee", "use_bloom", "type", "links", "outputs")
TESTS = ("bpy.app.version >= (4, {n}, 0)", "bpy.app.version[0] < {n}", "hasattr({a}, '{m}')", "{a} is None", "{a}",
         "not {a}", "{a}.type == 'MESH'", "'{m}' in {a}", "getattr({a}, '{m}', None)", "bpy.app.version_string < '{n}'")
SIMPLE = ("{a} = {b}", "{a}.{m}", "{a} = {b}.{m}", "{a}.{m} = {n}", "{a}['{m}']", "{a} = {t}", "return {a}", "del {a}",
          "{a} = f({b}, {m}={n})", "{a}: bpy.types.Object = {b}", "bpy.ops.object.{m}({b}, {m}={n})", "global {a}",
          "from bpy import {a}", "import bpy, bgl", "{a} = [{a}.{m} for {a} in {b} if {t}]", "assert {t}", "raise {a}",
          "{a}, *{b} = {b}, {n}", "{a} = {b} if {t} else {n}", "{a} = lambda {b}: {b}.{m}", "break", "self.{m} = {b}")
BLOCKS = ("if {t}:", "while {t}:", "for {a} in {b}.{m}:", "def {a}({b}, self=None):", "class {a}(bpy.types.Operator):",
          "with {b} as {a}:", "try:", "else:", "elif {t}:", "except (AttributeError, {b}):", "finally:",
          "match {a}:", "case {n}:")


def program(data):
    """Mostly valid Python that looks like an add-on."""
    def fill(template):
        fields = {
            "a": data.PickValueInList(NAMES), "b": data.PickValueInList(NAMES + PATHS),
            "m": data.PickValueInList(MEMBERS), "n": data.ConsumeIntInRange(-1, 9),
        }
        return template.format(t=data.PickValueInList(TESTS).format(**fields), **fields)

    lines, depth = ["import bpy"], 0
    while data.remaining_bytes() and len(lines) < 200:
        depth = data.ConsumeIntInRange(0, depth)
        if data.ConsumeIntInRange(0, 2):
            lines.append("    " * depth + fill(data.PickValueInList(SIMPLE)))
        else:
            lines.append("    " * depth + fill(data.PickValueInList(BLOCKS)))
            depth += 1
            lines.append("    " * depth + fill(data.PickValueInList(SIMPLE)))
    return "\n".join(lines)


def one_input(raw):
    data = atheris.FuzzedDataProvider(raw)
    api = Api.load()
    unsure = data.ConsumeBool()
    target = data.ConsumeIntInRange(1, api.all)
    if data.ConsumeIntInRange(0, 9):
        source = program(data)
    else:
        source = data.ConsumeUnicode(4000)
        lookup(api, source[:40])
        similar(api, source[:20])
    issues, errors = check_sources(api, {"addon.py": source}, target, unsure)
    if errors and issues:
        raise AssertionError("reported problems in a file that could not be read")
    for issue in issues:
        if not issue.missing or issue.missing & ~target:
            raise AssertionError(f"reported versions that were not asked for: {issue}")
        if not 1 <= issue.line <= source.count("\n") + 1:
            raise AssertionError(f"line does not exist: {issue}")


if __name__ == "__main__":
    warnings.simplefilter("ignore")
    atheris.Setup(sys.argv, one_input)
    atheris.Fuzz()
