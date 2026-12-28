"""What the add-on's own functions receive and return, learned from the calls in its code."""
import ast

from .guards import last_name

HARMLESS_DECORATORS = {"staticmethod", "classmethod", "persistent"}


class Mixed:
    """Marks a parameter or result that can be anything."""


class Flow:
    """One round of observations. A fact counts only if every call and every return agrees with it."""

    def __init__(self, definitions, known=None):
        self.definitions = definitions
        self.known = known              # the finished round before this one
        self.arguments = {}             # function -> {parameter: value}
        self.results = {}               # function -> value
        self.fields = {}                # (class, attribute) -> value assigned to self.attribute
        self.shared = set()             # attributes that are also assigned from outside
        self.live = {}                  # function or module name -> versions that reach it
        self.anything = set()           # functions that are also used without a visible call
        self.everywhere = set()         # functions that somebody unknown may call in any version

    # -- questions, answered from the round before ----------------------------

    def argument(self, function, name):
        if self.known is None or function in self.known.anything:
            return None
        value = self.known.arguments.get(function, {}).get(name)
        return None if value is Mixed else value

    def field(self, cls, attr):
        if self.known is None or attr in self.known.shared:
            return None
        value = self.known.fields.get((cls, attr))
        return None if value is Mixed else value

    def result(self, function):
        value = self.known.results.get(function) if self.known else None
        return None if value is Mixed else value

    def reached(self, key, live):
        """The versions in `live` that get to a function, or to a module of the add-on."""
        if self.known is None or key in self.known.everywhere:
            return live
        return live & self.known.live.get(key, live)

    # -- observations ------------------------------------------------------

    def reach(self, key, live):
        self.live[key] = self.live.get(key, 0) | live

    @staticmethod
    def merge(table, key, value):
        """`value` None means that nothing is known about it."""
        old = table.get(key, value)
        if value is None or old is Mixed:
            table[key] = Mixed
        elif old == value:
            table[key] = value
        elif type(old) is type(value) and hasattr(value, "types"):
            types = dict(old.types)
            for name, mask in value.types.items():
                types[name] = types.get(name, 0) | mask
            table[key] = type(value)(types)
        else:
            table[key] = Mixed

    def candidates(self, name):
        for file in self.definitions.owners["functions"].get(name, ()):
            if file.functions[name] is not None:
                yield file.functions[name]

    def used_as_value(self, name, live):
        """The function is passed around, so somebody unknown may call it, but only in these versions."""
        for function in self.candidates(name):
            self.anything.add(function)
            self.reach(function, live)

    def call(self, node, file, values, live):
        """Record a call of an add-on function. `values` maps argument nodes to what is known about them."""
        name = last_name(node.func)
        function = self.definitions.find("functions", name, file)[1]
        if function is None:
            self.used_as_value(name, live)
            return None
        self.reach(function, live)
        parameters = [a.arg for a in function.args.posonlyargs + function.args.args]
        method = parameters[:1] in (["self"], ["cls"])
        if method and isinstance(node.func, ast.Name):
            return None                 # a different function with the same name
        given = list(node.args)
        if method and not (given and getattr(given[0], "id", None) == parameters[0]):
            parameters = parameters[1:]
        decorators = {last_name(d) for d in function.decorator_list}
        if decorators - HARMLESS_DECORATORS or any(isinstance(a, ast.Starred) for a in given) \
                or any(k.arg is None for k in node.keywords):
            self.anything.add(function)
            if decorators - HARMLESS_DECORATORS - {"lru_cache", "cache", "property", "cached_property"}:
                self.everywhere.add(function)
            return function
        table = self.arguments.setdefault(function, {})
        for parameter, argument in list(zip(parameters, given)) + [(k.arg, k.value) for k in node.keywords]:
            if not (isinstance(argument, ast.Constant) and argument.value is None):
                self.merge(table, parameter, values.get(argument))
        return function

    def returned(self, function, node, value):
        if node is not None and not (isinstance(node, ast.Constant) and node.value is None):
            self.merge(self.results, function, value)
