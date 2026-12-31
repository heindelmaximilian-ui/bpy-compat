"""Command line interface."""
import argparse
import ast
import functools
import gc
import json
import operator
import os
import re
import sys
import tempfile
import tokenize
import warnings
import zipfile
from pathlib import Path, PurePath

from . import __version__
from .api import Api
from .checker import Issue, check_sources, grouped
from .external import check_compiled, is_compiled
from .lookup import LIMIT, lookup, similar
from .mcp import serve

SKIP_DIRS = {"__pycache__", "node_modules", "venv", "env", "site-packages", "build", "dist"}
SIDE_FOLDER = re.compile(r"example|test|docs?$|archive", re.I)
# Without a declared minimum: the first release with extensions.
DEFAULT_MINIMUM = (4, 2)
SUMMARY_LIMIT = 200
MAX_UNPACKED = 200 * 1024 * 1024
MANIFEST_KEY = re.compile(r"""^\s*(blender_version_(?:min|max))\s*=\s*["'](\d+(?:\.\d+)+)["']""", re.M)


def version(text):
    if not re.fullmatch(r"\d+\.\d+(\.\d+)?", text):
        raise argparse.ArgumentTypeError(f"expected a version such as 4.2, got {text!r}")
    return tuple(map(int, text.split(".")))


def find_files(paths, fits=lambda name: name.endswith(".py")):
    for path in map(Path, paths):
        if path.is_file():
            yield path
            continue
        for root, dirs, files in os.walk(path):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
            for name in sorted(files):
                if fits(name):
                    yield Path(root, name)


def unpack(archive, folder):
    """Extract the parts of an add-on ZIP that matter and name its compiled modules. Nothing in it is ever run."""
    with zipfile.ZipFile(archive) as file:
        members = [m for m in file.infolist() if m.filename.endswith((".py", "blender_manifest.toml"))]
        if sum(m.file_size for m in members) > MAX_UNPACKED:
            raise zipfile.BadZipFile("contains more than 200 MB of Python files")
        for member in members:
            file.extract(member, folder)       # keeps every path inside the folder
        return [m.filename for m in file.infolist() if is_compiled(PurePath(m.filename).name)]


def read(path):
    with tokenize.open(path) as file:
        return file.read()


def bl_info_minimum(source):
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "bl_info" for t in node.targets):
            try:
                value = ast.literal_eval(node.value).get("blender")
                return tuple(value) if value and len(value) >= 2 else None
            except (ValueError, AttributeError, TypeError):
                return None
    return None


def manifest_range(path):
    try:
        found = dict(MANIFEST_KEY.findall(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError):
        return None
    limits = {k: tuple(map(int, v.split("."))) for k, v in found.items()}
    if not limits:
        return None
    return limits.get("blender_version_min"), limits.get("blender_version_max"), path.name


def declared_range(paths, sources):
    """(minimum, exclusive maximum, where it was found) as declared by the add-on.

    The declaration closest to the given paths wins; examples and tests are not asked.
    """
    folders = [p if p.is_dir() else p.parent for p in map(Path, paths)]
    for folder in folders:
        for parent in (folder.resolve(), *folder.resolve().parents):
            found = manifest_range(parent / "blender_manifest.toml")
            if found:
                return found
    candidates = list(find_files(folders, "blender_manifest.toml".__eq__))
    candidates += [Path(path) for path, source in sources.items() if "bl_info" in source]
    candidates = [p for p in candidates if not any(SIDE_FOLDER.search(part) for f in folders
                                                   if f in p.parents for part in p.relative_to(f).parts[:-1])]
    for path in sorted(candidates, key=lambda p: (len(p.parts), p.suffix == ".py", p)):
        if path.name == "blender_manifest.toml":
            found = manifest_range(path)
        else:
            minimum = bl_info_minimum(sources[path.as_posix()])
            found = minimum and (minimum, None, "bl_info")
        if found:
            return found
    return None, None, None


def ranges_per_file(paths, sources):
    """{path: (minimum, exclusive maximum)} for files that belong to an add-on with a declaration of its own."""
    folders = {p.resolve() for p in map(Path, paths) if p.is_dir()}
    contents = {Path(path).resolve(): source for path, source in sources.items() if "bl_info" in source}
    result = {}

    @functools.lru_cache(maxsize=None)
    def from_manifest(folder):
        found = manifest_range(folder / "blender_manifest.toml")
        return found and found[:2]

    @functools.lru_cache(maxsize=None)
    def from_bl_info(file):
        minimum = bl_info_minimum(contents[file]) if file in contents else None
        return minimum and (minimum, None)

    for path in sources:
        parents = list(Path(path).resolve().parents)
        top = next((i for i, parent in enumerate(parents) if parent in folders), None)
        if top is None:
            continue
        inside = parents[:top + 1]
        files = [folder / "__init__.py" for folder in inside] + [Path(path).resolve()]
        found = (next(filter(None, map(from_manifest, inside)), None)
                 or next(filter(None, map(from_bl_info, files)), None))
        if found:
            result[path] = found
    return result


def print_matrix(api, issues, target):
    print("\nBlender  result")
    for i, name in enumerate(api.names):
        if target >> i & 1:
            count = sum(issue.missing >> i & 1 for issue in issues)
            print(f"{name:<8} " + (f"{count} problem{'s' * (count != 1)}" if count else "ok"))


def write_summary(file, api, issues, target, headline):
    """Markdown for the summary page of a GitHub Actions run, which shows only a few annotations per step."""
    lines = [f"### bpy-compat: {headline}", "", "| Blender | Result |", "| --- | --- |"]
    for i, name in enumerate(api.names):
        if target >> i & 1:
            count = sum(issue.missing >> i & 1 for issue in issues)
            lines.append(f"| {name} | " + (f"{count} problem{'s' * (count != 1)} |" if count else "ok |"))
    if issues:
        lines += ["", "```text"]
        found = [line.replace("`", "'") for issue, others in grouped(issues)
                 for line in (f"{issue.path}:{issue.line}: {issue.message}", *also_at(others, issue))]
        lines += found[:SUMMARY_LIMIT]
        lines += [f"... and {len(found) - SUMMARY_LIMIT} more lines"] * (len(found) > SUMMARY_LIMIT) + ["```"]
    with open(file, "a", encoding="utf-8") as out:
        out.write("\n".join(lines) + "\n")


def print_lookup(name):
    api = Api.load()
    found = lookup(api, name)
    if not found:
        close = similar(api, name)
        print(f"bpy-compat: {name} is not known in any Blender version from {api.names[0]} to {api.names[-1]}"
              + (f"; similar: {', '.join(close)}" if close else ""), file=sys.stderr)
        return 1
    for full_name, mask, hint in found[:LIMIT]:
        print(f"{full_name}: {api.label(mask)}" + (f"; {hint}" if hint else ""))
    if len(found) > LIMIT:
        print(f"... and {len(found) - LIMIT} more; use a longer name such as {found[LIMIT][0]}")
    return 0


def escape(text):
    return str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):          # file names may not fit the console's encoding
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(
        prog="bpy-compat",
        description="Check which Blender versions an add-on really works with, without running Blender.")
    parser.add_argument("paths", nargs="*", default=["."], help="add-on folders, ZIP files or Python files (default: .)")
    parser.add_argument("--min", type=version, metavar="X.Y",
                        help="oldest version to support (default: from blender_manifest.toml or bl_info)")
    parser.add_argument("--max", type=version, metavar="X.Y", help="newest version to support (default: newest known)")
    parser.add_argument("--unsure", action="store_true",
                        help="also report likely problems on objects whose type is unknown")
    parser.add_argument("--matrix", action="store_true", help="also print a result per Blender version")
    parser.add_argument("--format", choices=("text", "json", "github"), default="text")
    parser.add_argument("--exit-zero", action="store_true", help="exit with 0 even when problems were found")
    parser.add_argument("--lookup", metavar="NAME", help="show in which versions a name exists, such as Scene.node_tree")
    parser.add_argument("--mcp", action="store_true", help="run as an MCP server, for AI assistants")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)
    warnings.simplefilter("ignore", SyntaxWarning)      # the style of the checked code is not our business
    if args.mcp:
        return serve()
    gc.disable()        # syntax trees live until the end anyway; saves a third of the time
    if args.lookup is not None:
        return print_lookup(args.lookup)

    missing = [p for p in args.paths if not Path(p).exists()]
    if missing:
        print(f"bpy-compat: no such file or folder: {', '.join(missing)}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="bpy-compat-") as folder:
        compiled = []
        unpacked = {}               # temporary folder -> ZIP file it came from
        for index, path in enumerate(args.paths):
            if path.lower().endswith(".zip") and Path(path).is_file():
                target = Path(folder, str(index))
                target.mkdir()
                try:
                    compiled += [f"{target.as_posix()}/{name}" for name in unpack(path, target)]
                except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as error:
                    print(f"bpy-compat: cannot read {path}: {error}", file=sys.stderr)
                    return 2
                args.paths[index] = str(target)
                unpacked[target.as_posix()] = Path(path).as_posix()
        return check(args, unpacked, compiled)


def also_at(others, first):
    """Where else a problem occurs, one line per file."""
    lines = {}
    for issue in others:
        lines.setdefault(issue.path, []).append(str(issue.line))
    return [f"    also in {'' if path == first.path else path + ', '}line{'s' * (len(found) > 1)} {', '.join(found)}"
            for path, found in lines.items()]


def check(args, unpacked, compiled):
    def shown(path):
        for folder, archive in unpacked.items():
            if path.startswith(folder + "/"):
                return archive + path[len(folder):]
        return path

    api = Api.load()
    sources, failed = {}, []
    for path in find_files(args.paths):
        try:
            sources[path.as_posix()] = read(path)
        except (OSError, SyntaxError, UnicodeDecodeError) as error:
            failed.append((path.as_posix(), error))
    if not sources and not failed:
        print("bpy-compat: no Python files found", file=sys.stderr)
        return 2

    minimum, too_new, origin = declared_range(args.paths, sources)
    if args.min:
        minimum, origin = args.min, "--min"
    elif not minimum:
        minimum = DEFAULT_MINIMUM
    target = api.select(minimum, args.max, None if args.max else too_new)
    if not target:
        print("bpy-compat: no known Blender version in the requested range "
              f"(known: {api.names[0]}-{api.names[-1]})", file=sys.stderr)
        return 2

    compiled += [path.as_posix() for path in find_files(args.paths, is_compiled) if is_compiled(path.name)]
    targets = dict.fromkeys([*sources, *compiled], target)
    if not args.min and not args.max:
        for path, (low, high) in ranges_per_file(args.paths, {**sources, **dict.fromkeys(compiled, "")}).items():
            targets[path] = api.select(low or minimum, None, high) or target
        target = functools.reduce(operator.or_, targets.values(), 0) or target
    issues, errors = check_sources(api, sources, targets, args.unsure)
    issues += [Issue(path, 1, 1, module, message, missing, "add a build for that Python version")
               for path, module, missing, message in check_compiled(api, {path: targets[path] for path in compiled})]
    issues = [issue._replace(path=shown(issue.path)) for issue in issues]
    failed = [(shown(path), error) for path, error in failed + errors]
    if args.format == "json":
        print(json.dumps({
            "checked": [n for i, n in enumerate(api.names) if target >> i & 1],
            "minimum_from": origin,
            "issues": [{"path": i.path, "line": i.line, "column": i.col, "symbol": i.symbol, "message": i.message,
                        "hint": i.hint, "missing_in": [n for k, n in enumerate(api.names) if i.missing >> k & 1]}
                       for i in issues],
            "errors": [{"path": p, "message": str(e)} for p, e in failed],
        }, indent=2))
    else:
        groups = grouped(issues)
        for issue, others in groups:
            text = issue.message + (f"; {issue.hint}" if issue.hint else "")
            if args.format == "github":
                for place in (issue, *others):          # an annotation belongs to one line
                    print(f"::error file={escape(place.path)},line={place.line},col={place.col},"
                          f"title=bpy-compat::{escape(text)}")
            else:
                print(f"{issue.path}:{issue.line}:{issue.col}: {text}", *also_at(others, issue), sep="\n")
        for path, error in failed:
            print(f"bpy-compat: cannot read {path}: {error}", file=sys.stderr)
        if any(isinstance(error, SyntaxError) for _, error in failed):
            print("bpy-compat: files are parsed with Python {}.{}; use a newer Python if the add-on needs one"
                  .format(*sys.version_info), file=sys.stderr)
        if args.matrix:
            print_matrix(api, issues, target)
        source = f" (minimum from {origin})" if origin else " (no minimum declared; choose one with --min)"
        summary = f"{len(issues)} problem{'s' * (len(issues) != 1)}" if issues else "No problems"
        summary += f" ({len(groups)} different)" if len(groups) < len(issues) else ""
        summary += f" in {len(sources)} file{'s' * (len(sources) != 1)} for Blender {api.label(target)}{source}"
        print(summary)
        if args.format == "github" and os.environ.get("GITHUB_STEP_SUMMARY"):
            write_summary(os.environ["GITHUB_STEP_SUMMARY"], api, issues, target, summary)
    if failed:
        return 2
    return 1 if issues and not args.exit_zero else 0
