"""What changes with a Blender release besides Blender's own API: the Python and NumPy it ships, and bmesh UV data.

Versions: build_files/build_environment/cmake/versions.cmake of each release. Removed names: "What's New in Python" and
numpy/_expired_attrs_2_0.py.
"""
import re
from collections import defaultdict
from pathlib import PurePath

# First Blender version that ships it.
PYTHON = {(2, 83): (3, 7), (2, 93): (3, 9), (3, 1): (3, 10), (4, 1): (3, 11), (5, 1): (3, 13)}
NUMPY = {(2, 83): (1, 17), (2, 93): (1, 19), (3, 0): (1, 21), (3, 1): (1, 22), (3, 5): (1, 23), (4, 1): (1, 24),
         (4, 4): (1, 26), (5, 1): (2, 3)}

# Module -> (Python version without it, replacement)
REMOVED_MODULES = {
    "imp": ((3, 12), "use importlib"),
    "distutils": ((3, 12), "use shutil, subprocess or sysconfig; for strtobool compare the text yourself"),
    "asynchat": ((3, 12), "use asyncio"),
    "asyncore": ((3, 12), "use asyncio"),
    "smtpd": ((3, 12), None),
    "cgi": ((3, 13), "use urllib.parse or email.message"),
    "imghdr": ((3, 13), "compare the first bytes of the file yourself"),
    "pipes": ((3, 13), "use subprocess; shlex.quote replaces pipes.quote"),
    **dict.fromkeys("aifc audioop cgitb chunk crypt lib2to3 mailcap msilib nis nntplib ossaudiodev sndhdr spwd sunau "
                    "telnetlib uu xdrlib".split(), ((3, 13), None)),
}
REMOVED_FROM_PYTHON = {
    **{f"collections.{name}": ((3, 10), f"use collections.abc.{name}") for name in
       "Callable Container Generator Hashable ItemsView Iterable Iterator KeysView Mapping MappingView MutableMapping "
       "MutableSequence MutableSet Sequence Set Sized ValuesView".split()},
    "configparser.SafeConfigParser": ((3, 12), "use configparser.ConfigParser"),
    "inspect.getargspec": ((3, 11), "use inspect.getfullargspec"),
    "time.clock": ((3, 8), "use time.perf_counter"),
}
REMOVED_FROM_NUMPY = {
    **{f"numpy.{name}": ((1, 24), f"use {name}, or np.{scalar} for the NumPy type") for name, scalar in {
        "bool": "bool_", "complex": "complex128", "float": "float64", "int": "int64", "object": "object_",
        "str": "str_"}.items()},
    **{f"numpy.{name}": ((2, 0), f"use {new}" if new else None) for name, new in {
        "Inf": "np.inf", "Infinity": "np.inf", "NaN": "np.nan", "NINF": "-np.inf", "PINF": "np.inf", "alltrue": "np.all",
        "asfarray": "np.asarray with a dtype", "cast": "np.asarray with a dtype", "complex_": "np.complex128",
        "find_common_type": "np.promote_types or np.result_type", "float_": "np.float64", "infty": "np.inf",
        "issubclass_": "issubclass", "issubsctype": "np.issubdtype", "mat": "np.asmatrix", "obj2sctype": "np.dtype(x).type",
        "recfromcsv": "np.genfromtxt", "recfromtxt": "np.genfromtxt", "round_": "np.round", "sctypes": None,
        "set_string_function": "np.set_printoptions", "sometrue": "np.any", "string_": "np.bytes_",
        "unicode_": "np.str_"}.items()},
}
MODULES = {name.partition(".")[0] for name in (*REMOVED_FROM_PYTHON, *REMOVED_FROM_NUMPY)} | set(REMOVED_MODULES)
HINTS = {name: hint for table in (REMOVED_MODULES, REMOVED_FROM_PYTHON, REMOVED_FROM_NUMPY)
         for name, (_, hint) in table.items() if hint}
HINTS.update(dict.fromkeys(("BMLoopUV.select", "BMLoopUV.select_edge"),
                           "since 5.0 the selection is stored once for all UV maps; use loop.uv_select_vert, "
                           "loop.uv_select_edge or face.uv_select"))

COMPILED = re.compile(r"(.+?)\.(?:cp|cpython-)(\d)(\d+)\D.*\.?(?:pyd|so)")
WHEEL = re.compile(r"([^-]+)-.+-cp(\d)(\d+)-cp\d+\w*-[^-]+\.whl")        # abi3 wheels work with later versions too


def shipped(table, version):
    """The Python or NumPy version in a Blender version."""
    return table[max(first for first in table if first <= version)]


def before(api, table, limit):
    """Mask of the Blender versions that ship something older than `limit`."""
    return sum(1 << i for i, version in enumerate(api.versions) if shipped(table, version) < limit)


def symbols(api):
    result = {name: {"m": api.all} for name in MODULES}
    for table, names in (PYTHON, REMOVED_MODULES), (PYTHON, REMOVED_FROM_PYTHON), (NUMPY, REMOVED_FROM_NUMPY):
        result.update((name, {"m": before(api, table, limit)}) for name, (limit, _) in names.items())
    result["numpy.bool"]["m"] |= api.all & ~before(api, NUMPY, (2, 0))      # came back as the NumPy type
    return result


def types(api):
    """The part of bmesh needed to follow bm.loops.layers.uv to loop[uv_layer].select."""
    old = api.select(maximum=(4, 5))
    layer = {"m": api.all, "t": {"BMLayerItemUV": api.all}}
    return {
        "BMLayerCollectionUV": {"m": api.all, "b": {}, "i": {"BMLayerItemUV": api.all}, "a": {
            "active": layer, "new": {**layer, "p": {}}, "verify": {**layer, "p": {}}}},
        "BMLayerItemUV": {"m": api.all, "b": {}, "a": {}},
        "BMLoopUV": {"m": api.all, "b": {}, "a": {"select": {"m": old}, "select_edge": {"m": old}}},
    }


def is_compiled(name):
    return bool(COMPILED.fullmatch(name) or WHEEL.fullmatch(name))


def check_compiled(api, targets):
    """[(path, module, versions of Blender it cannot be loaded in, message)] for {path: versions} of compiled modules.

    An add-on may ship one file per Python version, so all files of a module count together.
    """
    modules = defaultdict(list)
    for path in sorted(targets):
        name = PurePath(path).name
        module, major, minor = (COMPILED.fullmatch(name) or WHEEL.fullmatch(name)).groups()
        modules[module].append((path, (int(major), int(minor))))
    result = []
    for module, files in modules.items():
        built = {python for _, python in files}
        missing = sum(1 << i for i, version in enumerate(api.versions)
                      if any(targets[path] >> i & 1 for path, _ in files) and shipped(PYTHON, version) not in built)
        if missing:
            text = ", ".join(f"{major}.{minor}" for major, minor in sorted(built))
            needed = sorted({shipped(PYTHON, v) for i, v in enumerate(api.versions) if missing >> i & 1})
            result.append((files[0][0], module, missing,
                           f"compiled module {module} is built for Python {text} and cannot be loaded in Blender "
                           f"{api.label(missing)}, which has Python {', '.join('.'.join(map(str, v)) for v in needed)}"))
    return result
