"""Quality scan: defect patterns a reader misses in a large tree, over every tracked .py file (none is imported).

usage: python tools/quality_scan.py [--notes] [--root DIR]

Findings (exit status 1 when there is any; tests/test_quality_scan.py keeps the tree at zero):
* unused import: the name is used nowhere in the file, not exported, and no other file takes it from this module;
* dead function: a function or method whose name appears in no tracked source (code run from a string included), spec,
  doc or workflow. A name built at run time (`getattr(self, "_" + verb)`) counts as a use of every function of that
  file with the prefix;
* redefined: a second def or class of the same name in one scope, so the first never runs (a lost test, usually);
* same branches: an if/else whose two sides are equal; repeated condition: an elif that can never be reached;
* unreachable code, a repeated dict key, an assert on a tuple, `is` with a literal, the same operand twice in and/or.

--notes also prints what needs a reader's judgement and never fails: except blocks that swallow every error, loops over
an unsorted set in house_sim/ (order differs between processes), and functions with identical bodies.
"""
import argparse
import ast
import collections
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT = (".json", ".md", ".yml", ".html", ".sh")
SKIP = ("catalog/raw/", "catalog/records/")
# called by unittest, ast, http.server and Python itself
CALLED_BY_NAME = ("test", "setUp", "tearDown", "visit_", "do_", "__")
CALLED_BY_LIBRARY = {"log_message", "load_tests"}
MIN_TWIN_LINES = 7
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def tracked(root):
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=str(root), stdout=subprocess.PIPE, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        out = b""
    if not out:                       # a ZIP download, also one unpacked inside another checkout
        raise ValueError("git tracks no file in {}: the scan needs a git checkout".format(root))
    return [f for f in out.decode("utf-8").split("\0") if f and not f.startswith(SKIP) and (root / f).is_file()]


def module_name(path):
    name = path[:-3].replace("/", ".")
    return name[:-len(".__init__")] if name.endswith(".__init__") else name


def import_base(path, node):
    if not node.level:
        return node.module or ""
    package = module_name(path).split(".")
    if not path.endswith("__init__.py"):
        package = package[:-1]
    package = package[:len(package) - (node.level - 1)]
    return ".".join(package + ([node.module] if node.module else []))


def same(a, b):
    return [ast.dump(x) for x in a] == [ast.dump(x) for x in b]


def docstrings(tree):
    """ids of the docstring nodes: prose about a name is no use of it."""
    scopes = (ast.Module, ast.ClassDef) + FUNCTIONS
    return {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, scopes) and n.body and isinstance(n.body[0], ast.Expr)}


def built_prefixes(tree):
    """Constant prefixes of names looked up at run time: getattr(x, "_" + y), getattr(x, "do_{}".format(y))."""
    found = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "getattr" and len(n.args) > 1:
            parts = (c for c in ast.walk(n.args[1]) if isinstance(c, ast.Constant) and isinstance(c.value, str))
            first = next(parts, None)
            if first is not None and first is not n.args[1]:
                found.add(re.split(r"[{%]", first.value)[0])
    return tuple(p for p in found if p)


def local_findings(path, tree):
    """Findings one file is enough for: [(line, message)]."""
    out = []
    for n in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(n, field, None)
            for a, b in zip(block, block[1:]) if isinstance(block, list) else ():
                if isinstance(a, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
                    out.append((b.lineno, "unreachable code"))
        if isinstance(n, (ast.Module, ast.ClassDef) + FUNCTIONS):
            seen = {}
            for d in n.body:
                if isinstance(d, (ast.ClassDef,) + FUNCTIONS):
                    if d.name in seen and not d.decorator_list:
                        first = "redefined: {} (first at line {} never runs)".format(d.name, seen[d.name])
                        out.append((d.lineno, first))
                    seen[d.name] = d.lineno
        elif isinstance(n, ast.If):
            if n.orelse and same(n.body, n.orelse):
                out.append((n.lineno, "same branches: if {}".format(ast.dump(n.test)[:60])))
            tests, link = [ast.dump(n.test)], n
            while len(link.orelse) == 1 and isinstance(link.orelse[0], ast.If):
                link = link.orelse[0]
                if ast.dump(link.test) in tests:
                    out.append((link.lineno, "repeated condition in an elif"))
                tests.append(ast.dump(link.test))
        elif isinstance(n, ast.IfExp) and same([n.body], [n.orelse]):
            out.append((n.lineno, "same branches in a conditional expression"))
        elif isinstance(n, ast.Dict):
            keys = collections.Counter(repr(k.value) for k in n.keys if isinstance(k, ast.Constant))
            out += [(n.lineno, "repeated dict key {}".format(k)) for k, count in sorted(keys.items()) if count > 1]
        elif isinstance(n, ast.Assert) and isinstance(n.test, ast.Tuple) and n.test.elts:
            out.append((n.lineno, "assert on a tuple is always true"))
        elif isinstance(n, ast.BoolOp) and len({ast.dump(v) for v in n.values}) < len(n.values):
            out.append((n.lineno, "the same operand twice in and/or"))
        elif isinstance(n, ast.Compare):
            for op, c in zip(n.ops, n.comparators):
                if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(c, ast.Constant) \
                        and not (c.value is None or c.value is Ellipsis or isinstance(c.value, bool)):
                    out.append((n.lineno, "`is` with a literal"))
    return sorted(set(out))


def scan(root):
    """(findings, notes), each a sorted list of "path:line: message"."""
    files = tracked(root)
    source = {f: (root / f).read_text(encoding="utf-8") for f in files if f.endswith(".py")}
    trees = {f: ast.parse(s, f) for f, s in source.items()}
    modules = {module_name(f) for f in trees}
    words = set()
    for f in files:
        if f.endswith(TEXT):
            words.update(re.findall(r"[A-Za-z_]\w*", (root / f).read_text(encoding="utf-8")))
    taken = collections.defaultdict(set)            # module -> names other files take from it
    used = {}                                       # file -> names it reads
    for f, tree in trees.items():
        alias, used[f], docs = {}, set(), docstrings(tree)
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                base = import_base(f, n)
                for a in n.names:
                    taken[base].add(a.name)
                    words.add(a.name)
                    if base + "." + a.name in modules:
                        alias[a.asname or a.name] = base + "." + a.name
            elif isinstance(n, ast.Import):
                alias.update({a.asname or a.name: a.name for a in n.names if a.name in modules})
            elif isinstance(n, ast.Name):
                used[f].add(n.id)
            elif isinstance(n, ast.Attribute):
                words.add(n.attr)
            elif isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
                words.update(re.findall(r"[A-Za-z_]\w*", n.value))      # also code run by `python -c`
                head, _, tail = n.value.rpartition(".")
                taken[head].add(tail)               # mock.patch("package.module.name")
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in alias:
                taken[alias[n.value.id]].add(n.attr)
        words |= used[f]
    findings, notes, bodies = [], [], collections.defaultdict(list)
    for f, tree in trees.items():
        def add(where, line, message, path=f):
            where.append("{}:{}: {}".format(path, line, message))
        for line, message in local_findings(f, tree):
            add(findings, line, message)
        exported = " ".join(re.findall(r"__all__\s*=\s*[\[(](.*?)[\])]", source[f], re.S))
        lines, prefixes = source[f].split("\n"), built_prefixes(tree)
        for n in ast.walk(tree):
            if isinstance(n, (ast.Import, ast.ImportFrom)) and not f.endswith("__init__.py") \
                    and getattr(n, "module", "") != "__future__" and "noqa" not in lines[n.lineno - 1]:
                for a in n.names:
                    name = (a.asname or a.name).split(".")[0]
                    if a.name != "*" and name not in used[f] and name not in taken[module_name(f)] \
                            and not re.search(r"\b{}\b".format(name), exported):
                        add(findings, n.lineno, "unused import: {}".format(name))
            elif isinstance(n, FUNCTIONS):
                if n.name not in words and not n.decorator_list and not n.name.startswith(CALLED_BY_NAME + prefixes) \
                        and n.name not in CALLED_BY_LIBRARY:
                    add(findings, n.lineno, "dead function: {}".format(n.name))
                body = n.body[1:] if ast.get_docstring(n) else n.body
                if body and n.end_lineno - body[0].lineno >= MIN_TWIN_LINES:
                    bodies["".join(ast.dump(x) for x in body)].append("{}:{} {}".format(f, n.lineno, n.name))
            elif isinstance(n, ast.ExceptHandler):
                broad = n.type is None or isinstance(n.type, ast.Name) and n.type.id in ("Exception", "BaseException")
                if broad and all(isinstance(x, (ast.Pass, ast.Continue)) or isinstance(x, ast.Return)
                                 and (x.value is None or isinstance(x.value, ast.Constant)) for x in n.body):
                    add(notes, n.lineno, "swallows every error")
            elif isinstance(n, (ast.For, ast.comprehension)) and f.startswith("house_sim/"):
                it = n.iter
                if isinstance(it, (ast.Set, ast.SetComp)) or isinstance(it, ast.Call) \
                        and isinstance(it.func, ast.Name) and it.func.id in ("set", "frozenset"):
                    add(notes, it.lineno, "loops over an unsorted set")
    notes += ["{}: same body as {}".format(v[0], ", ".join(v[1:])) for v in bodies.values() if len(v) > 1]
    return sorted(findings), sorted(notes)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--notes", action="store_true", help="also print what needs a reader's judgement")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        findings, notes = scan(args.root)
    except ValueError as exc:
        parser.error(str(exc))
    print("\n".join(findings + (["", "notes (never fail):"] + notes if args.notes else [])))
    print("quality_scan: {} finding(s), {} note(s)".format(len(findings), len(notes)))
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
