"""Inspect git objects without checking out or importing pull request code."""

import ast
import json
import os
import re
import subprocess
from collections import defaultdict
from pathlib import PurePosixPath

SOURCE = {".py", ".cpp", ".cc", ".c", ".hpp", ".h", ".cxx", ".cu", ".lua", ".pyx"}
ASSETS = {
    ".json",
    ".cfg",
    ".ini",
    ".yaml",
    ".yml",
    ".xml",
    ".urdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".gif",
    ".svg",
    ".obj",
    ".stl",
    ".dae",
    ".mtl",
    ".mesh",
    ".wad",
    ".state",
    ".bin",
    ".npy",
    ".npz",
    ".csv",
    ".dat",
    ".rom",
    ".ttf",
    ".tga",
    ".map",
    ".txt",
    ".acs",
    ".pk3",
}
SKIP = re.compile(
    r"(^|/)(tests?|testing|examples?|tutorials?|docs?|benchmarks?|third.party|vendor|external|scripts|policies|__pycache__)/|(^|/)(test_.*|.*_test|manual_policy|manual_control|setup|benchmark)\.py$|(^|/)(README|LICENSE|CHANGELOG|VERSION|CMakeLists)\b",
    re.IGNORECASE,
)
VERSION = re.compile(r"(.+?)(?:[-_]v|V)([0-9]+)$")


def git(*args):
    return subprocess.check_output(["git", *args])


def names(rev):
    return {
        os.fsdecode(p)
        for p in git("ls-tree", "-rz", "--name-only", rev).split(b"\0")
        if p
    }


def normalize(value):
    return re.sub("[^a-z0-9]", "", value.lower())


def aliases(value):
    key = normalize(value.rsplit("/", 1)[-1])
    return {key, key.removesuffix("env").removesuffix("wrapper")} - {""}


def content(rev, name):
    return git("cat-file", "blob", f"{rev}:{name}")


class Clean(ast.NodeTransformer):
    """Discard documentation and static annotations, preserving executable defaults."""

    def visit_Expr(self, node):
        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            return None
        return self.generic_visit(node)

    def visit_arg(self, node):
        node.annotation = None
        return node

    def visit_FunctionDef(self, node):
        node.returns = None
        return self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_AnnAssign(self, node):
        if node.value is None:
            return None
        return self.generic_visit(ast.Assign(targets=[node.target], value=node.value))

    def visit_Assign(self, node):
        if any(
            isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets
        ) and literal(node.value):
            return None
        return self.generic_visit(node)

    def visit_If(self, node):
        if ast.unparse(node.test) in ("TYPE_CHECKING", "typing.TYPE_CHECKING"):
            return None
        return self.generic_visit(node)

    def visit_Import(self, node):
        node.names = [
            n for n in node.names if n.name not in ("typing", "typing_extensions")
        ]
        return node if node.names else None

    def visit_ImportFrom(self, node):
        if node.module in ("typing", "typing_extensions", "__future__"):
            return None
        return node


def literal(node):
    return (
        node.value
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        else ""
    )


def registration(node):
    if (
        not isinstance(node, ast.Call)
        or getattr(node.func, "id", getattr(node.func, "attr", "")) != "register"
    ):
        return ""
    kw = {k.arg: k.value for k in node.keywords}
    value = kw.get("id", node.args[0] if node.args else None)
    if isinstance(value, ast.JoinedStr):
        return "".join(
            literal(part)
            if isinstance(part, ast.Constant)
            else "{" + ast.unparse(part.value) + "}"
            for part in value.values
        )
    return literal(value)


class Registrations(ast.NodeTransformer):
    """Compare individual registrations even inside register_envs functions."""

    def __init__(self, units, entries):
        self.units = units
        self.entries = entries

    def visit_Expr(self, node):
        key = registration(node.value)
        if not key:
            return self.generic_visit(node)
        self.units[key].append(ast.dump(node))
        family = VERSION.fullmatch(key)
        if family:
            for kw in node.value.keywords:
                if kw.arg in ("entry_point", "vector_entry_point") and literal(
                    kw.value
                ):
                    self.entries[family[1]].add(literal(kw.value).split(":")[-1])
        return None


def python_units(data, versions, entries):
    tree = Clean().visit(ast.parse(data.decode("utf-8-sig")))
    for node in ast.walk(tree):
        values = []
        if isinstance(node, ast.Call):
            values.append(registration(node))
        if isinstance(node, ast.ClassDef):
            values.append(node.name)
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and any(
                        getattr(t, "id", "") in ("version", "VERSION", "__version__")
                        for t in stmt.targets
                    )
                    and (
                        isinstance(stmt.value, ast.Constant)
                        and type(stmt.value.value) is int
                    )
                ):
                    values.append(f"{node.name}-v{stmt.value.value}")
        if isinstance(node, ast.Dict):
            values.extend(
                literal(v)
                for k, v in zip(node.keys, node.values)
                if literal(k) in ("name", "id")
            )
        if isinstance(node, ast.Assign) and any(
            getattr(t, "id", "") in ("ENV_ID", "ENV_NAME", "WRAPPER_ID")
            for t in node.targets
        ):
            values.append(literal(node.value))
        for value in values:
            match = VERSION.fullmatch(value)
            if match:
                # Preserve namespace and exact family when comparing version numbers.
                versions[match[1]] = max(versions.get(match[1], -1), int(match[2]))
    units = defaultdict(list)
    Registrations(units, entries).visit(tree)
    for node in tree.body:
        key = ""
        if isinstance(node, ast.ClassDef):
            key = node.name
        elif isinstance(node, ast.Expr):
            key = registration(node.value)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            # Ignore changes in line wrapping and import ordering.
            key = "imports"
        units[key].append(ast.dump(node))
    if "imports" in units:
        units["imports"].sort()
    return units


def native_tokens(data, suffix):
    text = data.decode("utf-8", "replace")
    if suffix == ".json":
        try:
            return json.loads(text)
        except ValueError:
            pass
    if suffix in SOURCE:
        # Retain quoted strings and token boundaries while skipping comments.
        token = (
            r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//[^\n]*|/\*[\s\S]*?\*/|\w+|[^\s]"""
        )
        if suffix == ".lua":
            token = token.replace("//[^\\n]*", "--[^\\n]*")
        return [
            t for t in re.findall(token, text) if not t.startswith(("//", "/*", "--"))
        ]
    return data


def needs_review(base, head, pattern):
    changed = git(
        "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, head
    ).split(b"\0")
    paths = [
        os.fsdecode(p)
        for p in changed
        if p and re.match(pattern, os.fsdecode(p)) and not SKIP.search(os.fsdecode(p))
    ]
    if not paths:
        return False
    old_files, new_files = names(base), names(head)
    before, after = {}, {}
    entries = defaultdict(set)
    bumped, impacts = set(), []

    previous = {}
    for path in old_files:
        p = PurePosixPath(path)
        if p.suffix == ".py" and (match := VERSION.fullmatch(p.stem)):
            family = (p.parent, match[1])
            previous[family] = max(previous.get(family, -1), int(match[2]))

    # Public version modules can be added without changing the previous file.
    for path in new_files - old_files:
        p = PurePosixPath(path)
        if p.suffix != ".py" or not re.match(pattern, path) or SKIP.search(path):
            continue
        match = VERSION.fullmatch(p.stem)
        if match and 0 <= previous.get((p.parent, match[1]), -1) < int(match[2]):
            bumped.update(aliases(match[1]))

    for path in paths:
        p = PurePosixPath(path)
        suffix = p.suffix.lower()
        if suffix not in SOURCE | ASSETS:
            continue
        stem = re.sub(r"[-_]v[0-9]+$", "", p.stem)
        keys = aliases(stem)
        if stem.endswith("_utils") or p.parent.name == stem:
            keys.update(aliases(p.parent.name))
        if "momaland/envs/" in path:
            keys.add("mo" + normalize(p.parent.name))
        if p.name == "all_modules.py":
            # Registry indexes mirror the public module names, not environment logic.
            continue
        if suffix in ASSETS:
            if (
                suffix == ".json"
                and path in old_files
                and path in new_files
                and native_tokens(content(base, path), suffix)
                == native_tokens(content(head, path), suffix)
            ):
                continue
            if p.name in ("scenario.json", "data.json", "metadata.json"):
                keys.update(aliases(p.parent.name))
            impacts.append(keys)
            continue
        a = content(base, path) if path in old_files else b""
        b = content(head, path) if path in new_files else b""
        if suffix != ".py":
            if native_tokens(a, suffix) != native_tokens(b, suffix):
                impacts.append(keys)
            continue
        try:
            left = python_units(a, before, entries)
            right = python_units(b, after, entries)
        except (SyntaxError, ValueError, RecursionError):
            impacts.append(keys)
            continue
        for key in left.keys() | right.keys():
            if left.get(key) == right.get(key):
                continue
            if key == "imports" and p.name == "__init__.py":
                continue
            if not key or key == "imports":
                impacts.append(keys)
            else:
                match = VERSION.fullmatch(key)
                family = match[1] if match else key
                impacts.append(
                    aliases(family) | (keys if p.name != "__init__.py" else set())
                )
    for family, version in after.items():
        if family in before and version > before[family]:
            bumped.update(aliases(family))
            for cls in entries[family]:
                bumped.update(aliases(cls))
    return any(not (keys & bumped) for keys in impacts)


if __name__ == "__main__":
    head = os.environ["HEAD_SHA"]
    base = git("merge-base", os.environ["BASE_SHA"], head).decode().strip()
    result = needs_review(base, head, os.environ["WATCH"])
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"remind={str(result).lower()}", file=output)
