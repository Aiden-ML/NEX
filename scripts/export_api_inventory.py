"""Export source-level HTTP routes without importing or starting application code.

Run from any directory. The CSV records declared dependencies and direct source
references, not a proof of effective authorization or endpoint reachability.
Unknown dynamic route declarations fail instead of disappearing from the list.
"""

from __future__ import annotations

import argparse
import ast
import csv
import io
import re
from pathlib import Path

_METHODS = {"get", "head", "post", "put", "patch", "delete", "options", "trace"}
_COLUMNS = (
    "service",
    "method",
    "path",
    "handler",
    "source",
    "declared_dependencies",
    "direct_calls",
    "frontend_literal_hints",
)


def _literal(expression: ast.AST, bindings: dict[str, object]) -> object:
    if isinstance(expression, ast.Name) and expression.id in bindings:
        return bindings[expression.id]
    if isinstance(expression, (ast.List, ast.Tuple)):
        return [_literal(item, bindings) for item in expression.elts]
    try:
        return ast.literal_eval(expression)
    except (ValueError, TypeError) as error:
        raise ValueError(
            f"Unresolved route expression: {ast.unparse(expression)}"
        ) from error


def _dependencies(
    expression: ast.AST | None,
    aliases: dict[str, ast.AST],
    seen: frozenset[str] = frozenset(),
) -> set[str]:
    if expression is None:
        return set()
    if isinstance(expression, ast.Name) and expression.id in aliases:
        value = aliases[expression.id]
        if not isinstance(value, (ast.Name, ast.Subscript)) and not (
            isinstance(value, ast.Call) and ast.unparse(value.func) == "Depends"
        ):
            return set()
        if expression.id in seen:
            raise ValueError(f"Cyclic dependency alias: {expression.id}")
        return _dependencies(value, aliases, seen | {expression.id})
    if isinstance(expression, ast.Call) and ast.unparse(expression.func) == "Depends":
        return {ast.unparse(expression.args[0])} if expression.args else {"implicit"}
    return set().union(
        *(
            _dependencies(child, aliases, seen)
            for child in ast.iter_child_nodes(expression)
        )
    )


def extract_routes(source: str, filename: str, service: str) -> list[dict[str, str]]:
    """Read decorator and literal-loop registrations; reject unresolved bindings.

    Only AST data is inspected. Dependencies refer to declarations and aliases;
    their runtime behavior and service-layer checks require a separate review.
    """
    rows: list[dict[str, str]] = []
    tree = ast.parse(source, filename=filename)

    def record(path_node, methods, handler, prefixes, aliases, values, declaration):
        receiver, suffix = path_node
        if receiver not in prefixes:
            raise ValueError(f"Unknown route owner {receiver} in {filename}")
        route_path = _literal(suffix, values)
        if not isinstance(route_path, str):
            raise TypeError(f"Non-string route path in {filename}")
        dependencies = _dependencies(declaration, aliases)
        dependencies.update(_dependencies(aliases.get(receiver), aliases))
        for argument in (
            *handler.args.posonlyargs,
            *handler.args.args,
            *handler.args.kwonlyargs,
        ):
            dependencies.update(_dependencies(argument.annotation, aliases))
        for default in (*handler.args.defaults, *handler.args.kw_defaults):
            dependencies.update(_dependencies(default, aliases))
        calls = sorted(
            {
                ast.unparse(node.func)
                for statement in handler.body
                for node in ast.walk(statement)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            }
        )
        for method in methods:
            if not isinstance(method, str) or method.lower() not in _METHODS:
                raise ValueError(f"Unknown HTTP method in {filename}: {method!r}")
            rows.append(
                {
                    "service": service,
                    "method": method.upper(),
                    "path": prefixes[receiver] + route_path,
                    "handler": handler.name,
                    "source": f"{filename}:{handler.lineno}",
                    "declared_dependencies": "; ".join(sorted(dependencies)),
                    "direct_calls": "; ".join(calls),
                    "frontend_literal_hints": "",
                }
            )

    def record_decorators(handler, prefixes, aliases, values):
        for declaration in handler.decorator_list:
            if not isinstance(declaration, ast.Call) or not isinstance(
                declaration.func, ast.Attribute
            ):
                continue
            attribute = declaration.func
            if attribute.attr not in _METHODS | {"route", "api_route"}:
                continue
            receiver = ast.unparse(attribute.value)
            if receiver not in prefixes:
                raise ValueError(f"Unknown route owner {receiver} in {filename}")
            if attribute.attr in _METHODS:
                methods = [attribute.attr]
            else:
                method_expression = next(
                    (kw.value for kw in declaration.keywords if kw.arg == "methods"),
                    None,
                )
                if method_expression is None:
                    raise ValueError(
                        "Explicit HTTP methods are required in the inventory"
                    )
                methods = _literal(method_expression, values)
            record(
                (receiver, declaration.args[0]),
                methods,
                handler,
                prefixes,
                aliases,
                values,
                declaration,
            )

    def visit(body, prefixes, aliases, values, inherited_functions):
        prefixes, aliases, values = dict(prefixes), dict(aliases), dict(values)
        functions = {
            **inherited_functions,
            **{
                node.name: node
                for node in body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            },
        }
        for node in body:
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if not isinstance(target, ast.Name):
                continue
            aliases[target.id] = node.value
            if isinstance(node.value, ast.Call) and ast.unparse(node.value.func) in {
                "APIRouter",
                "FastAPI",
            }:
                prefix = next(
                    (kw.value for kw in node.value.keywords if kw.arg == "prefix"), None
                )
                prefixes[target.id] = _literal(prefix, values) if prefix else ""
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                record_decorators(node, prefixes, aliases, values)
                visit(node.body, prefixes, aliases, values, functions)
            elif isinstance(node, ast.For):
                if any(
                    isinstance(item, ast.Call)
                    and isinstance(item.func, ast.Attribute)
                    and (
                        item.func.attr == "add_api_route"
                        or (
                            ast.unparse(item.func.value) in prefixes
                            and item.func.attr in _METHODS | {"route", "api_route"}
                        )
                    )
                    for item in ast.walk(node)
                ):
                    if not isinstance(node.target, ast.Name):
                        raise ValueError("Unsupported route-registration loop target")
                    for value in _literal(node.iter, values):
                        visit(
                            node.body,
                            prefixes,
                            aliases,
                            {**values, node.target.id: value},
                            functions,
                        )
            elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                call = node.value
                if (
                    isinstance(call.func, ast.Attribute)
                    and call.func.attr == "add_api_route"
                ):
                    receiver = ast.unparse(call.func.value)
                    handler_name = ast.unparse(call.args[1])
                    handler = functions.get(handler_name)
                    methods = next(
                        (kw.value for kw in call.keywords if kw.arg == "methods"), None
                    )
                    if handler is None or methods is None:
                        raise ValueError("Unresolved imperative route registration")
                    record(
                        (receiver, call.args[0]),
                        _literal(methods, values),
                        handler,
                        prefixes,
                        aliases,
                        values,
                        call,
                    )
            elif isinstance(node, (ast.If, ast.With, ast.AsyncWith, ast.Try)):
                visit(node.body, prefixes, aliases, values, functions)
                visit(getattr(node, "orelse", []), prefixes, aliases, values, functions)
                for handler in getattr(node, "handlers", []):
                    visit(handler.body, prefixes, aliases, values, functions)
                visit(
                    getattr(node, "finalbody", []), prefixes, aliases, values, functions
                )

    visit(tree.body, {}, {}, {}, {})
    return rows


def _path_shape(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path.split("?", 1)[0])


def inventory(root: Path) -> str:
    """Return deterministic CSV including the separate cleaning gateway.

    Frontend hints match literal/template paths only. Missing hints do not prove
    an endpoint is unused; composed URLs, SDKs and operational clients may call it.
    """
    sources = [
        (path, "nex-api") for path in (root / "src/agentic_rag/api").glob("*.py")
    ]
    sources.append(
        (root / "src/agentic_rag/integrations/data_juicer_service.py", "data-juicer")
    )
    rows = [
        row
        for path, service in sources
        for row in extract_routes(
            path.read_text(encoding="utf-8"), path.relative_to(root).as_posix(), service
        )
    ]
    hints: dict[str, set[str]] = {}
    for folder in ("app", "components", "lib"):
        for path in (root / "frontend" / folder).rglob("*.ts*"):
            if path.suffix not in {".ts", ".tsx"}:
                continue
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(
                r"`(?:\\.|[^`\\])*`|'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"", text
            ):
                value = match.group()[1:-1]
                if not value.startswith("/v1/"):
                    continue
                shape = _path_shape(re.sub(r"\$\{[^}]*\}", "{}", value))
                hints.setdefault(shape, set()).add(path.relative_to(root).as_posix())
    seen = set()
    for row in rows:
        key = row["service"], row["method"], row["path"]
        if key in seen:
            raise ValueError(f"Duplicate route binding: {key}")
        seen.add(key)
        row["frontend_literal_hints"] = "; ".join(
            sorted(hints.get(_path_shape(row["path"]), set()))
        )
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(
        sorted(rows, key=lambda row: (row["service"], row["path"], row["method"]))
    )
    return output.getvalue()


def main() -> int:
    """Write the current CSV, or return 1 when --check detects stale output."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    arguments = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    destination = root / "docs/api-endpoints.csv"
    content = inventory(root)
    if arguments.check:
        if (
            not destination.is_file()
            or destination.read_text(encoding="utf-8") != content
        ):
            print("API inventory is stale; run python scripts/export_api_inventory.py")
            return 1
    else:
        destination.write_text(content, encoding="utf-8", newline="\n")
    print(f"API inventory: {len(content.splitlines()) - 1} method/path bindings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
