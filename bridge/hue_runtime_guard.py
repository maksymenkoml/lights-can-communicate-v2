"""Check the diyHue names that the bridge patches before anything imports diyHue.

The check reads the diyHue sources (``ast``), so it imports nothing and changes
nothing: a runtime that lacks a patched name, or whose function takes other
parameters, stops the gateway with ``GUARD_EXIT`` instead of serving half-patched.
"""

import ast
import json
import os
from pathlib import Path

# EX_CONFIG: the supervisor keeps the gateway stopped after this exit.
GUARD_EXIT = 78
STATUS_FILE = "hue-runtime.json"

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _bindings(body):
    """Map each name a module or class body binds to the node that binds it."""
    names = {}
    for node in body:
        if isinstance(node, (*_DEFS, ast.ClassDef)):
            names[node.name] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names[target.id] = node
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            if isinstance(node.target, ast.Name):
                names[node.target.id] = node
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names[(alias.asname or alias.name).split(".")[0]] = node
    return names


def _parameters(function):
    arguments = function.args
    names = [item.arg for item in arguments.posonlyargs + arguments.args]
    if arguments.vararg:
        names.append("*" + arguments.vararg.arg)
    names += [item.arg for item in arguments.kwonlyargs]
    if arguments.kwarg:
        names.append("**" + arguments.kwarg.arg)
    return names


def _find(tree, dotted):
    node, body = None, tree.body
    for part in dotted.split("."):
        node = _bindings(body).get(part)
        if node is None:
            return None
        body = node.body if isinstance(node, ast.ClassDef) else []
    return node


def check(points, root):
    """Return one problem per patch point that ``root`` no longer satisfies."""
    root, trees, problems = Path(root), {}, []
    for point in points:
        label = f"{point['file']}:{point['name']}"
        if point["file"] not in trees:
            try:
                trees[point["file"]] = ast.parse((root / point["file"]).read_text())
            except FileNotFoundError:
                trees[point["file"]] = None
            except (OSError, SyntaxError, ValueError):
                trees[point["file"]] = "unreadable"
        tree = trees[point["file"]]
        if tree == "unreadable":
            problems.append(f"{label}: unreadable")
            continue
        node = None if tree is None else _find(tree, point["name"])
        if node is None:
            problems.append(f"{label}: missing")
        elif point["kind"] == "binding":
            continue
        elif not isinstance(node, _DEFS):
            problems.append(f"{label}: not callable")
        elif _parameters(node) != point["params"]:
            problems.append(f"{label}: parameters changed")
    return problems


def report(state, problems):
    """Record the problems for Light Studio, or clear an earlier record after a pass."""
    if state is None:
        return
    path = Path(state) / STATUS_FILE
    if not problems:
        path.unlink(missing_ok=True)
        return
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps({"version": 1, "state": "incompatible",
                                     "problems": list(problems)}) + "\n")
    os.chmod(temporary, 0o644)
    os.replace(temporary, path)
