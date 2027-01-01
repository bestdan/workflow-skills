"""Find the files that code given inline to an interpreter writes.

Agents edit files with ``python3 - <<'PY'`` as often as with an edit tool, so a
guard on writes has to read that code. It is read, never run. Each target is
worked out from the code's own literals, and one that depends on anything else
(an argument, the environment, a temp directory) is unknown and not reported.
"""

from __future__ import annotations

import ast
import glob
import os
import re
import warnings

WRITE, REMOVE = "write", "remove"

# Enough for any edit script, and a bound on one built to loop.
_MAX_STEPS = 20_000
_MAX_VALUES = 50

_MODE = re.compile(r"[rwaxbtU+]{1,4}")
_WRITERS = {"write_text", "write_bytes", "touch"}
_SAVERS = {"to_csv", "to_json", "to_excel", "to_parquet", "savefig"}
_SAME = {"resolve", "absolute", "expanduser", "as_posix", "abspath", "realpath"}
_COPIES = {"copy", "copy2", "copyfile", "copytree", "move"}


class _Stop(Exception):
    pass


class _Python:
    """Walks a program in order, tracking which paths each name can hold.

    A value is the list of strings an expression may be, and ``[]`` is unknown.
    A list of paths is the same thing, which is what a loop over it needs.
    """

    def __init__(self, cwd: str | None) -> None:
        self.cwd = cwd
        self.names: dict[str, list[str]] = {}
        self.functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self.targets: list[tuple[str, str]] = []
        self.steps = 0
        self.depth = 0

    # --- statements

    def block(self, body: list[ast.stmt]) -> None:
        for node in body:
            self.statement(node)

    def statement(self, node: ast.stmt) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self.functions[node.name] = node
            return
        if isinstance(node, ast.ClassDef):
            return
        if isinstance(node, ast.Assign):
            value = self.value(node.value)
            for target in node.targets:
                self.bind(target, value, node.value)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            value = self.value(node.value) if node.value else []
            self.bind(node.target, [] if isinstance(node, ast.AugAssign) else value)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            self.bind(node.target, self.value(node.iter))
            self.block(node.body)
            self.block(node.orelse)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                value = self.value(item.context_expr)
                if item.optional_vars:
                    self.bind(item.optional_vars, value)
            self.block(node.body)
        else:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.expr):
                    self.value(child)
                elif isinstance(child, ast.stmt):
                    self.statement(child)
                elif hasattr(child, "body"):  # an `except` or `case` clause
                    self.block(child.body)

    def bind(self, target, value: list[str], source=None) -> None:
        if isinstance(target, ast.Name):
            self.names[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            parts = getattr(source, "elts", None) or []
            for i, item in enumerate(target.elts):
                known = len(parts) == len(target.elts)
                self.bind(item, self.value(parts[i]) if known else [])

    # --- expressions

    def value(self, node: ast.expr) -> list[str]:
        self.steps += 1
        if self.steps > _MAX_STEPS:
            raise _Stop
        return self.evaluate(node)[:_MAX_VALUES]

    def evaluate(self, node: ast.expr) -> list[str]:
        if isinstance(node, ast.Constant):
            return [node.value] if isinstance(node.value, str) else []
        if isinstance(node, ast.Name):
            return self.names.get(node.id, [])
        if isinstance(node, ast.JoinedStr):
            return self.formatted(node)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return [v for item in node.elts for v in self.value(item)]
        if isinstance(node, ast.BinOp):
            left, right = self.value(node.left), self.value(node.right)
            if isinstance(node.op, ast.Div):
                return [os.path.join(a, b) for a in left for b in right]
            if isinstance(node.op, ast.Add):
                # Two lists joined read the same as two strings, so a list
                # literal decides which one this is.
                if isinstance(node.left, ast.List) or isinstance(node.right, ast.List):
                    return left + right
                return [a + b for a in left for b in right]
            return []
        if isinstance(node, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            for clause in node.generators:
                self.bind(clause.target, self.value(clause.iter))
            return self.value(node.elt)
        if isinstance(node, ast.Call):
            return self.call(node)
        if isinstance(node, ast.Attribute):
            base = self.value(node.value)
            if node.attr == "parent":
                return [os.path.dirname(b) or "." for b in base]
            if node.attr == "name":
                return [os.path.basename(b) for b in base]
            if node.attr == "stem":
                return [os.path.splitext(os.path.basename(b))[0] for b in base]
            return []
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                self.value(child)
        return []

    def formatted(self, node: ast.JoinedStr) -> list[str]:
        """An f-string. An unknown hole is fatal at the start, where it may be
        a whole directory, and stands for some text anywhere else."""
        out = [""]
        for part in node.values:
            hole = part.value if isinstance(part, ast.FormattedValue) else part
            values = self.value(hole)
            if not values:
                if out == [""]:
                    return []
                values = ["_"]
            out = [a + b for a in out for b in values][:_MAX_VALUES]
        return out

    def call(self, node: ast.Call) -> list[str]:
        func = node.func
        owner = self.value(func.value) if isinstance(func, ast.Attribute) else []
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        module = ""
        if isinstance(func, ast.Attribute):
            inner = func.value
            module = getattr(inner, "id", getattr(inner, "attr", ""))
        args = [self.value(a) for a in node.args]
        named = {k.arg: self.value(k.value) for k in node.keywords}
        first = args[0] if args else []
        if isinstance(func, ast.Name) and name in self.functions:
            return self.invoke(self.functions[name], args, named)
        self.effect(name, module, owner, args, named)

        if name in {"Path", "PurePath", "PosixPath", "P"}:
            return self.join(args) if args else ["."]
        if name == "join":
            if module == "path":
                return self.join(args)
            return []  # `", ".join(…)`
        if name in {"str", "list", "sorted", "set", "tuple", "reversed", "fspath"}:
            return first
        if name in _SAME:
            values = owner or first
            return [os.path.expanduser(v) for v in values]
        if name == "joinpath":
            return self.join([owner, *args])
        if name == "with_name":
            return [os.path.join(os.path.dirname(o), f) for o in owner for f in first]
        if name == "with_suffix":
            return [os.path.splitext(o)[0] + f for o in owner for f in first]
        if name in {"cwd", "getcwd"}:
            return ["."]
        if name == "home" and module in {"Path", "P"}:
            return [os.path.expanduser("~")]
        if name in {"glob", "iglob", "rglob", "iterdir"}:
            if name == "iterdir":
                first = ["*"]
            bases = [""] if module == "glob" else owner
            deep = "**" if name == "rglob" else ""
            return [
                hit
                for b in bases
                for f in first
                for hit in self.matches(os.path.join(b, deep, f))
            ]
        return []

    def join(self, parts: list[list[str]]) -> list[str]:
        out = [""]
        for values in parts:
            out = [os.path.join(a, b) for a in out for b in values][:_MAX_VALUES]
        return out

    def matches(self, pattern: str) -> list[str]:
        path = self.path(pattern)
        if not path or path.count("*") > 4:
            return []
        found = glob.iglob(path, recursive=True)
        return [hit for _, hit in zip(range(_MAX_VALUES), found)]

    def invoke(self, func, args, named) -> list[str]:
        """Run a function the program defines, with the arguments of this call."""
        if self.depth > 5:
            return []
        outer, self.names = self.names, dict(self.names)
        params = [a.arg for a in func.args.args]
        defaults = func.args.defaults
        for param, default in zip(params[len(params) - len(defaults) :], defaults):
            self.names[param] = self.value(default)
        for i, param in enumerate(params):
            if i < len(args):
                self.names[param] = args[i]
            elif param in named:
                self.names[param] = named[param]
            elif i < len(params) - len(defaults):
                self.names[param] = []
        self.depth += 1
        self.block(func.body)
        out = [
            v
            for node in ast.walk(func)
            if isinstance(node, ast.Return) and node.value
            for v in self.value(node.value)
        ]
        self.depth -= 1
        self.names = outer
        return out

    def path(self, text: str) -> str | None:
        if os.path.isabs(text):
            return os.path.normpath(text)
        if not self.cwd or not text or "\n" in text:
            return None
        return os.path.normpath(os.path.join(self.cwd, text))

    def add(self, values: list[str], kind: str = WRITE) -> None:
        for value in values:
            path = self.path(value)
            if path and len(self.targets) < 500:
                self.targets.append((path, kind))

    def effect(self, name, module, owner, args, named) -> None:
        """Record what a call writes or removes."""
        first = args[0] if args else []
        second = args[1] if len(args) > 1 else []
        if name == "chdir":
            self.cwd = self.path(first[0]) if first else None
        elif name == "open":
            # `open(path, mode)`, `io.open(path, mode)`, or `path.open(mode)`.
            is_method = bool(owner)
            mode = named.get("mode") or (first if is_method else second)
            if any(_MODE.fullmatch(m) and set(m) & set("wax+") for m in mode):
                self.add(owner if is_method else first or named.get("file", []))
        elif name in _WRITERS:
            self.add(owner)
        elif name in _SAVERS:
            self.add(first)
        elif name in _COPIES and module == "shutil":
            self.into(first, second)
            if name == "move":
                self.add(first, REMOVE)
        elif name in {"rename", "replace"} and module == "os":
            self.into(first, second)
            self.add(first, REMOVE)
        elif name == "rename" and owner:
            self.add(first)
            self.add(owner, REMOVE)
        elif name in {"remove", "unlink", "rmtree"}:
            self.add(first if module in {"os", "shutil"} else owner, REMOVE)

    def into(self, sources: list[str], dests: list[str]) -> None:
        for dest in dests:
            path = self.path(dest)
            if path and os.path.isdir(path):
                self.add([os.path.join(dest, os.path.basename(s)) for s in sources])
            else:
                self.add([dest])


def python_targets(code: str, cwd: str | None) -> list[tuple[str, str]]:
    """``(path, kind)`` for each file this Python writes or removes."""
    walker = _Python(cwd)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # its bad escapes are not ours to report
            tree = ast.parse(code)
        walker.block(tree.body)
    except (_Stop, SyntaxError, ValueError, RecursionError):
        pass  # what was read before this still counts
    return walker.targets


# Node and Ruby have no parser here, so only a target written out in the call, or
# one held by a name assigned once to a plain string, is known.
_CALL = re.compile(
    r"\b(?:(?:writeFile|appendFile|createWriteStream)(?:Sync)?|File\.write)\(\s*"
    r"(?:(['\"`])([^'\"`\n]{1,400})\1|([A-Za-z_]\w*))\s*[,)]"
)
_RUBY_OPEN = re.compile(r"\bFile\.open\(\s*(['\"])([^'\"\n]{1,400})\1,\s*['\"][wa]")
_CHDIR = re.compile(r"\bchdir\(\s*(['\"`])([^'\"`\n]{1,400})\1")


def script_targets(code: str, cwd: str | None) -> list[tuple[str, str]]:
    """``(path, kind)`` for each file this Node or Ruby code writes."""
    moved = _CHDIR.search(code)
    if moved:
        cwd = os.path.join(cwd, moved[2]) if cwd else None
    found = [m[2] for m in _RUBY_OPEN.finditer(code)]
    for match in _CALL.finditer(code):
        if match[2]:
            found.append(match[2])
            continue
        assigned = re.findall(
            rf"\b{re.escape(match[3])}\s*=(?!=)\s*(?:(['\"])([^'\"\n]{{1,400}})\1\s*(?:[;,\n]|$))?",
            code,
        )
        if len(assigned) == 1 and assigned[0][1]:
            found.append(assigned[0][1])
    out = []
    for text in dict.fromkeys(found):
        if text.startswith(("${", "#{")):
            continue
        text = re.sub(r"[$#]\{[^}]*\}", "_", text)
        if os.path.isabs(text) or cwd:
            out.append((os.path.normpath(os.path.join(cwd or "", text)), WRITE))
    return out
