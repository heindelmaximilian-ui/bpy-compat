"use strict";
const $ = id => document.getElementById(id);
let ready = false, chosen = null, python, run, find;

const PYTHON = `
import contextlib, io, json, tempfile
from bpy_compat.api import Api
from bpy_compat.cli import main
from bpy_compat.lookup import LIMIT, lookup, similar

def run(name, data, minimum, unsure):
    out, err = io.StringIO(), io.StringIO()
    options = ["--format", "json"] + (["--min", minimum] if minimum else []) + (["--unsure"] if unsure else [])
    with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
        with open(name, "wb") as file:
            file.write(data.to_py())
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            main([*options, "--", name])
    return out.getvalue() or json.dumps({"failed": err.getvalue().replace("bpy-compat: ", "")})

def find(name):
    api = Api.load()
    found = lookup(api, name)
    return json.dumps({"found": [[n, api.label(m), h] for n, m, h in found[:LIMIT]], "more": len(found) - LIMIT,
                       "similar": [] if found else similar(api, name)})

json.dumps(Api.load().names)
`;

// Text from an add-on only ever becomes text, never HTML.
function add(parent, tag, text, className) {
  const element = document.createElement(tag);
  element.textContent = text;
  if (className) element.className = className;
  parent.append(element);
  return element;
}

function status(text, error = false) {
  $("status").textContent = text;
  $("status").className = error ? "error" : "";
}

const many = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
const paint = () => new Promise(done => requestAnimationFrame(() => setTimeout(done)));

async function check() {
  if (!chosen) return;
  if (!ready) return status(`${chosen.name} will be checked as soon as Python is loaded…`);
  $("result").hidden = true;
  status(`Checking ${chosen.name}…`);
  await paint();
  try {
    const data = new Uint8Array(await chosen.arrayBuffer());
    const name = chosen.name.replace(/[\\/]/g, "_");
    show(chosen.name, JSON.parse(run(name, data, $("min").value, $("unsure").checked)));
  } catch (error) {
    console.error(error);
    status("Something went wrong while checking this file. Please report it with the name of the add-on.", true);
  }
}

function show(name, result) {
  if (result.failed) return status(result.failed, true);
  status("");
  const { checked, issues, errors } = result;
  $("result-title").textContent = `${name}: ${issues.length ? many(issues.length, "problem")
    : errors.length ? "could not be checked completely" : "no problems found"}`;
  $("origin").textContent = $("min").value ? "" : result.minimum_from
    ? `Checked from Blender ${checked[0]} on, the oldest version declared in ${result.minimum_from}.`
    : `It declares no oldest version, so it was checked from Blender ${checked[0]} on.`;
  $("matrix").replaceChildren();
  for (const version of checked) {
    const count = issues.filter(issue => issue.missing_in.includes(version)).length;
    const item = add($("matrix"), "li", "");
    add(item, "strong", version);
    const clean = errors.length ? "unclear" : "ok";
    add(item, "span", count ? many(count, "problem") : clean, count ? "bad" : errors.length ? "" : "good");
  }
  $("issues").replaceChildren();
  for (const error of errors) add($("issues"), "p", `Could not read ${error.path}: ${error.message}`, "bad");
  const files = new Map();        // path -> text of the problem -> its issues
  for (const issue of issues) {
    if (!files.has(issue.path)) files.set(issue.path, new Map());
    const same = files.get(issue.path), text = `${issue.message}\n${issue.hint}`;
    same.set(text, [...(same.get(text) || []), issue]);
  }
  for (const [path, same] of files) {
    add($("issues"), "h3", path);
    const list = add($("issues"), "ul", "");
    for (const found of same.values()) {
      const lines = found.map(issue => issue.line).join(", ");
      const item = add(list, "li", `Line${found.length > 1 ? "s" : ""} ${lines}: ${found[0].message}`);
      if (found[0].hint) add(item, "span", found[0].hint);
    }
  }
  $("result").hidden = false;
  $("result-title").focus();
}

function look() {
  const name = $("name").value.trim();
  const list = $("found");
  list.replaceChildren();
  if (!name || !ready) return;
  const { found, more, similar } = JSON.parse(find(name));
  for (const [full, versions, hint] of found) {
    const item = add(list, "li", "");
    add(item, "code", full);
    item.append(`: Blender ${versions}`);
    if (hint) add(item, "span", hint);
  }
  if (more > 0) add(list, "li", `${more} more. Use a longer name such as ${found[0][0]}.`);
  if (!found.length) {
    add(list, "li", `${name} is not known in any version.` + (similar.length ? ` Similar: ${similar.join(", ")}` : ""));
  }
}

$("file").addEventListener("change", event => { chosen = event.target.files[0]; check(); });
$("paste").addEventListener("submit", event => {
  event.preventDefault();
  if (!$("code").value.trim()) return $("code").focus();
  chosen = new File([$("code").value], "pasted_script.py");
  $("file").value = "";
  check();
});
$("min").addEventListener("change", check);
$("unsure").addEventListener("change", check);
$("lookup").addEventListener("submit", event => { event.preventDefault(); look(); });
for (const type of ["dragover", "dragleave", "drop"]) {
  document.addEventListener(type, event => {
    event.preventDefault();
    $("drop").classList.toggle("over", type === "dragover");
    if (type === "drop" && event.dataTransfer.files.length) { chosen = event.dataTransfer.files[0]; check(); }
  });
}

(async () => {
  try {
    python = await loadPyodide();
    const wheel = await fetch("bpy_compat.whl");
    if (!wheel.ok) throw new Error(`bpy_compat.whl: ${wheel.status}`);
    python.unpackArchive(await wheel.arrayBuffer(), "wheel");
    for (const version of JSON.parse(python.runPython(PYTHON))) $("min").add(new Option(version, version));
    run = python.globals.get("run");
    find = python.globals.get("find");
    ready = true;
    document.querySelector("#lookup button").disabled = false;
    status("Ready.");
    check();
  } catch (error) {
    console.error(error);
    status("Python could not be loaded. Check your connection or try a current browser.", true);
  }
})();
