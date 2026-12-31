"""Work out for which Blender versions a condition can be true.

Add-ons hide version checks behind flags and small helper functions. Instead of
matching patterns, a tiny interpreter runs the relevant expressions once per
Blender version. It supports only harmless operations on plain values and gives
up (Unknown) on everything else; add-on code is never executed by Python.
"""
import ast
import operator
import re

from .external import NUMPY, PYTHON, shipped

# Patch releases to try: enough to notice that a check depends on the patch level.
PATCHES = (0, 1, 99)
MAX_STEPS = 2000

BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv,
          ast.Div: operator.truediv, ast.Mod: operator.mod}
COMPARE = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
           ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.In: lambda a, b: a in b,
           ast.NotIn: lambda a, b: a not in b, ast.Is: operator.is_, ast.IsNot: operator.is_not}
def short_range(*args):
    if len(range(*args)) > 1000:
        raise Unknown                   # never spend time on other people's loops
    return range(*args)


FUNCTIONS = {"int": int, "float": float, "str": str, "bool": bool, "tuple": tuple, "list": list, "len": len,
             "min": min, "max": max, "abs": abs, "sum": sum, "any": any, "all": all, "range": short_range, "zip": zip}
PROPERTIES = {"property", "cached_property", "classproperty"}
# packaging.version and what came before it.
VERSION_PARSERS = {"Version", "LooseVersion", "StrictVersion", "parse"}
STRING_METHODS = {"split", "startswith", "endswith", "strip", "replace", "join", "lower"}


class Unknown(Exception):
    """The value cannot be determined without running the add-on."""


class Return(Exception):
    def __init__(self, value):
        super().__init__()
        self.value = value


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return ".".join([node.id] + parts[::-1])
    return None


def last_name(node):
    return getattr(node, "id", getattr(node, "attr", None))


class Path(str):
    """Stands for a value that is only known by where it comes from, such as bpy.context.scene."""


class Interpreter:
    """Evaluate expressions of an add-on for one Blender version."""

    def __init__(self, definitions, file, version, exists):
        self.definitions = definitions
        self.file = file                # where names are looked up first
        self.version = version
        self.exists = exists            # (dotted module path, attribute) -> bool, or None when unknown
        self.steps = 0
        self.depth = 0
        self.used_version = False

    def run(self, node, scope=None):
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise Unknown
        method = getattr(self, "run_" + type(node).__name__, None)
        if method is None:
            raise Unknown
        return method(node, scope or {})

    def run_Constant(self, node, scope):
        return node.value

    def run_Tuple(self, node, scope):
        return tuple(self.run(item, scope) for item in node.elts)

    def run_List(self, node, scope):
        return [self.run(item, scope) for item in node.elts]

    def lookup(self, name):
        """The value of a name that is defined exactly once."""
        file, definition = self.definitions.find("names", name, self.file)
        if definition is None or self.depth > 8:
            raise Unknown
        previous, self.file = self.file, file
        self.depth += 1
        try:
            return self.run(definition)
        finally:
            self.depth -= 1
            self.file = previous

    def run_Dict(self, node, scope):
        if node.keys:
            raise Unknown
        return {}                       # an empty cache

    def run_JoinedStr(self, node, scope):
        return "".join(str(self.run(v.value if isinstance(v, ast.FormattedValue) else v, scope)) for v in node.values)

    def run_Name(self, node, scope):
        if node.id in scope:
            if isinstance(scope[node.id], Path):
                raise Unknown
            return scope[node.id]
        if node.id in self.file.version_names:
            self.used_version = True
            return self.version
        return self.lookup(node.id)

    def run_Attribute(self, node, scope):
        path = dotted(node) or ""
        if path.endswith("app.version"):
            self.used_version = True
            return self.version
        if path.endswith("app.version_string"):
            self.used_version = True
            return "{}.{}.{}".format(*self.version)
        if path in ("sys.version_info", "sys.version_info.major", "sys.version_info.minor"):
            self.used_version = True
            python = shipped(PYTHON, self.version)
            return {"major": python[0], "minor": python[1]}.get(node.attr, (*python, 0))
        if path in ("np.__version__", "numpy.__version__"):
            self.used_version = True
            return "{}.{}.0".format(*shipped(NUMPY, self.version))
        file, function = self.definitions.find("functions", node.attr, self.file)
        if function is not None and any(last_name(d) in PROPERTIES for d in function.decorator_list):
            previous, self.file = self.file, file
            try:
                return self.call(function, [], {})
            finally:
                self.file = previous
        return self.lookup(node.attr)

    def run_Subscript(self, node, scope):
        value = self.run(node.value, scope)
        if isinstance(node.slice, ast.Slice):
            parts = [self.run(p, scope) if p else None for p in (node.slice.lower, node.slice.upper, node.slice.step)]
            return value[slice(*parts)]
        return value[self.run(node.slice, scope)]

    def run_UnaryOp(self, node, scope):
        value = self.run(node.operand, scope)
        if isinstance(node.op, ast.Not):
            return not value
        if isinstance(node.op, ast.USub):
            return -value
        raise Unknown

    def run_BinOp(self, node, scope):
        function = BINARY.get(type(node.op))
        left, right = self.run(node.left, scope), self.run(node.right, scope)
        numbers = isinstance(left, (int, float)) and isinstance(right, (int, float))
        if function is None or (function is operator.mul and not numbers):
            raise Unknown
        return function(left, right)

    def run_BoolOp(self, node, scope):
        for item in node.values:
            value = self.run(item, scope)
            if bool(value) != isinstance(node.op, ast.And):
                break
        return value

    def run_IfExp(self, node, scope):
        return self.run(node.body if self.run(node.test, scope) else node.orelse, scope)

    def run_Compare(self, node, scope):
        known = self.type_test(node)
        if known is not None:
            return known
        left = self.run(node.left, scope)
        for op, item in zip(node.ops, node.comparators):
            right = self.run(item, scope)
            if not COMPARE[type(op)](left, right):
                return False
            left = right
        return True

    def type_test(self, node):
        """The answer to `"slots" in bpy.types.Action.bl_rna.properties`."""
        if not isinstance(node.ops[0], (ast.In, ast.NotIn)) or not isinstance(node.left, ast.Constant):
            return None
        right = node.comparators[0]
        if isinstance(right, ast.Call) and last_name(right.func) == "keys":
            right = right.func.value
        match = re.fullmatch(r"(bpy\.types\.\w+)\.bl_rna\.(properties|functions)", dotted(right) or "")
        found = self.exists(match[1] + ".bl_rna", node.left.value, self.version) if match else None
        if found is None:
            return None
        self.used_version = True
        return found == isinstance(node.ops[0], ast.In)

    def pattern(self, node, scope):
        """re.match(pattern, text).group(n)"""
        inner = node.func.value
        if isinstance(inner, ast.Name):
            inner = self.definitions.find("names", inner.id, self.file)[1]
        if not isinstance(inner, ast.Call) or dotted(inner.func) not in ("re.match", "re.search"):
            raise Unknown
        pattern, text = (self.run(a, scope) for a in inner.args[:2])
        if len(text) > 20:
            raise Unknown
        return getattr(re, inner.func.attr)(pattern, text).group(*(self.run(a, scope) for a in node.args))

    def comprehension(self, node, scope):
        if len(node.generators) != 1:
            raise Unknown
        generator, result = node.generators[0], []
        for value in self.run(generator.iter, scope):
            inner = dict(scope)
            self.assign(generator.target, value, inner)
            if all(self.run(test, inner) for test in generator.ifs):
                result.append(self.run(node.elt, inner))
        return result

    run_ListComp = run_GeneratorExp = comprehension

    def run_Call(self, node, scope):
        name = last_name(node.func)
        if name == "hasattr" and len(node.args) == 2:
            first, dot, rest = (dotted(node.args[0]) or "").partition(".")
            if isinstance(scope.get(first), Path):
                first = scope[first]
            found = self.exists(first + dot + rest, getattr(node.args[1], "value", None), self.version)
            if found is None:
                raise Unknown
            self.used_version = True
            return found
        if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
            raise Unknown
        if isinstance(node.func, ast.Name) and name == "map" and len(node.args) == 2:
            function = FUNCTIONS.get(last_name(node.args[0]))
            if function is None:
                raise Unknown
            return [function(item) for item in self.run(node.args[1], scope)]
        if isinstance(node.func, ast.Attribute) and name == "group":
            return self.pattern(node, scope)
        if isinstance(node.func, ast.Attribute) and name in STRING_METHODS:
            owner = self.run(node.func.value, scope)
            if not isinstance(owner, str):
                raise Unknown
            return getattr(owner, name)(*(self.run(a, scope) for a in node.args))
        if isinstance(node.func, ast.Name) and name in FUNCTIONS and name not in self.file.functions:
            return FUNCTIONS[name](*(self.run(a, scope) for a in node.args))
        file, function = self.definitions.find("functions", name, self.file)
        if function is not None:
            values = [self.run(a, scope) for a in node.args]
            keywords = {k.arg: self.run(k.value, scope) for k in node.keywords}
            previous, self.file = self.file, file
            try:
                return self.call(function, values, keywords)
            finally:
                self.file = previous
        if name in VERSION_PARSERS and len(node.args) == 1:
            text = self.run(node.args[0], scope)
            if isinstance(text, str) and re.match(r"\d+(\.\d+)*", text):
                numbers = [int(n) for n in re.match(r"\d+(\.\d+)*", text).group().split(".")]
                return tuple(numbers + [0] * (4 - len(numbers)))
        raise Unknown

    def call(self, function, values, keywords):
        if self.depth > 8 or function.args.vararg or function.args.kwarg:
            raise Unknown
        names = [a.arg for a in function.args.posonlyargs + function.args.args]
        if names[:1] in (["self"], ["cls"]):
            names = names[1:]
        inner = {}
        defaults = function.args.defaults
        for name, default in zip(names[len(names) - len(defaults):], defaults):
            inner[name] = self.run(default)
        for arg, default in zip(function.args.kwonlyargs, function.args.kw_defaults):
            if default is not None:
                inner[arg.arg] = self.run(default)
        inner.update(zip(names, values))
        inner.update(keywords)
        self.depth += 1
        try:
            self.body(function.body, inner)
        except Return as result:
            return result.value
        finally:
            self.depth -= 1
        return None

    def value_or_path(self, node, scope):
        path = dotted(node) or ""
        if path.startswith("bpy.") and not path.startswith("bpy.app."):
            return Path(path)
        return self.run(node, scope)

    def assign(self, target, value, scope):
        if isinstance(target, ast.Name):
            scope[target.id] = value
        elif isinstance(target, ast.Tuple) and len(target.elts) == len(value):
            for item, part in zip(target.elts, value):
                self.assign(item, part, scope)
        else:
            raise Unknown

    def body(self, statements, scope):
        for node in statements:
            self.steps += 1
            if isinstance(node, ast.Return):
                raise Return(self.run(node.value, scope) if node.value else None)
            if isinstance(node, ast.If):
                self.body(node.body if self.run(node.test, scope) else node.orelse, scope)
            elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
                continue                # filling a cache does not change the result
            elif isinstance(node, ast.Assign) and len(node.targets) == 1:
                self.assign(node.targets[0], self.value_or_path(node.value, scope), scope)
            elif isinstance(node, ast.For) and not node.orelse:
                for value in self.run(node.iter, scope):
                    self.assign(node.target, value, scope)
                    self.body(node.body, scope)
            elif isinstance(node, (ast.Pass, ast.Global)) or (
                    isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
                continue
            else:
                raise Unknown


class File:
    """Names and functions of one file; None marks those with more than one meaning."""

    MAX_LINES = 80                      # longer functions are not version helpers

    def __init__(self, tree, module=""):
        self.module = module            # the last part of its import path
        self.names, self.functions = {}, {}
        self.imports = {}               # imported name -> module it comes from
        self.version_names = set()      # from bpy.app import version
        self.nodes = [node for node in ast.walk(tree)
                      if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.For, ast.NamedExpr, ast.FunctionDef,
                                           ast.Call, ast.ClassDef, ast.ImportFrom))]
        self.lazy_annotations = any(isinstance(node, ast.ImportFrom) and node.module == "__future__"
                                    and any(alias.name == "annotations" for alias in node.names) for node in self.nodes)
        self.mentions_media_type = any(getattr(node, "attr", getattr(node, "value", None)) == "media_type"
                                       for node in ast.walk(tree) if isinstance(node, (ast.Attribute, ast.Constant)))
        for node in self.nodes:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    self.define(target, node.value)
            elif isinstance(node, ast.AnnAssign):
                if node.value:
                    self.define(node.target, node.value)
            elif isinstance(node, (ast.AugAssign, ast.For, ast.NamedExpr)):
                for item in ast.walk(node.target):
                    if last_name(item):
                        self.names[last_name(item)] = None
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if node.module == "bpy.app" and alias.name == "version":
                        self.version_names.add(alias.asname or alias.name)
                    self.imports[alias.asname or alias.name] = (node.module or "").split(".")[-1]
            elif isinstance(node, ast.FunctionDef):
                self.functions[node.name] = None if node.name in self.functions else node

    def define(self, target, value):
        if isinstance(target, (ast.Tuple, ast.List)):
            for index, item in enumerate(target.elts):
                self.define(item, ast.Subscript(value=value, slice=ast.Constant(index), ctx=ast.Load()))
            return
        name = last_name(target)
        if name is None:
            return
        if name not in self.names:
            self.names[name] = value
        elif self.names[name] is not None and ast.dump(self.names[name]) != ast.dump(value):
            self.names[name] = None

    def words(self):
        """(name, words used in its definition) for everything that could be a version check."""
        for name, node in self.names.items():
            if node is not None and not isinstance(node, (ast.Constant, ast.Dict, ast.List)):
                yield name, node
        for name, node in self.functions.items():
            if node is not None and node.end_lineno - node.lineno <= self.MAX_LINES:
                yield name, node


class Definitions:
    """All files of an add-on. A name is looked up in its own file, then where it was imported from."""

    def __init__(self, files):
        self.owners = {"names": {}, "functions": {}}
        for file in files:
            for kind, owners in self.owners.items():
                for name in getattr(file, kind):
                    owners.setdefault(name, []).append(file)
        self.relevant = self.find_relevant(files)

    def find(self, kind, name, file):
        if name in getattr(file, kind):
            return file, getattr(file, kind)[name]
        owners = self.owners[kind].get(name, [])
        if len(owners) > 1:
            owners = [owner for owner in owners if owner.module == file.imports.get(name)]
        return (owners[0], getattr(owners[0], kind)[name]) if len(owners) == 1 else (None, None)

    @staticmethod
    def find_relevant(files):
        """Names that lead to a version check, directly or through other names."""
        users = {}
        for file in files:
            for name, node in file.words():
                for item in ast.walk(node):
                    word = last_name(item)
                    if word:
                        users.setdefault(word, set()).add(name)
        queue = ["version", "version_string", "version_info", "__version__", "hasattr", "bl_rna",
                 *{n for file in files for n in file.version_names}]
        relevant = set(queue)
        while queue:
            for name in users.get(queue.pop(), ()):
                if name not in relevant:
                    relevant.add(name)
                    queue.append(name)
        return relevant


class Guards:
    def __init__(self, api, files):
        self.api = api
        self.definitions = Definitions(files)
        self.unknown = (api.all, api.all)
        self.cache = {}

    def exists(self, path, attr, version):
        """What hasattr(path, attr) returns, when path is a module or leads from bpy.context or bpy.data to a known type."""
        # bpy.ops pretends to have every attribute, and classes do not list their properties.
        if not path or not isinstance(attr, str) or path.startswith("bpy.ops"):
            return None
        index = self.api.versions.index(version[:2])
        if path.endswith(".bl_rna"):
            found = self.api.member(path.split(".")[2], attr) if path.split(".")[2] in self.api.types else []
            return any(mask >> index & 1 for mask, _ in found) if found else None
        if path.startswith(("bpy.context.", "bpy.data.")):
            return self.member_exists(path.split("."), attr, index)
        entry = self.api.symbols.get(f"{path}.{attr}")
        if entry is None or path not in self.api.symbols or path.startswith("bpy.types."):
            return None
        return bool(entry["m"] >> index & 1)

    def member_exists(self, parts, attr, index):
        """The same for bpy.context.scene.eevee, following the type of each member."""
        type_name = "Context" if parts[1] == "context" else "BlendData"
        for part in parts[2:]:
            types = {t for mask, entry in self.api.member(type_name, part) if mask >> index & 1
                     for t, valid in entry.get("t", {}).items() if valid >> index & 1}
            if len(types) != 1 or next(iter(types)).startswith("*"):
                return None
            type_name = types.pop()
        found = self.api.member(type_name, attr)
        if any(mask >> index & 1 for mask, _ in found):
            return True
        # A name that Blender never had is a property of the add-on, and a subclass may have it.
        return False if found and not self.api.subclass_mask(type_name, attr) >> index & 1 else None

    def evaluate(self, node, file, leaf=None):
        """(versions in which the condition may be true, versions in which it may be false).

        `leaf` may answer for single conditions first; it returns such a pair or None.
        """
        if isinstance(node, ast.Constant):
            return (self.api.all, 0) if node.value else (0, self.api.all)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            true, false = self.evaluate(node.operand, file, leaf)
            return false, true
        if isinstance(node, ast.BoolOp):
            parts = [self.evaluate(value, file, leaf) for value in node.values]
            true, false = parts[0]
            for t, f in parts[1:]:
                true, false = (true & t, false | f) if isinstance(node.op, ast.And) else (true | t, false & f)
            return true, false
        answer = leaf(node) if leaf else None
        if answer is not None:
            return answer
        if not isinstance(node, (ast.Name, ast.Attribute, ast.Compare, ast.Call, ast.Subscript)):
            return self.unknown
        if node not in self.cache:
            self.cache[node] = self.look_up(node, file)
        return self.cache[node]

    def look_up(self, node, file):
        words = {last_name(item) for item in ast.walk(node)}
        if words.isdisjoint(self.definitions.relevant) and words.isdisjoint(file.version_names):
            return self.unknown
        key = (file, ast.dump(node))        # the same condition elsewhere in the file
        if key not in self.cache:
            self.cache[key] = self.interpret(node, file)
        return self.cache[key]

    def interpret(self, node, file):
        true = false = 0
        for i, version in enumerate(self.api.versions):
            for patch in PATCHES:
                interpreter = Interpreter(self.definitions, file, version + (patch,), self.exists)
                try:
                    result = bool(interpreter.run(node))
                except (Unknown, Return, ArithmeticError, LookupError, TypeError, ValueError, AttributeError,
                        RecursionError):
                    return self.unknown
                if not interpreter.used_version:
                    return self.unknown         # an ordinary setting, which may change at run time
                if result:
                    true |= 1 << i
                else:
                    false |= 1 << i
        return true, false
