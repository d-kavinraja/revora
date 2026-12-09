"""API endpoint discovery for Python and JavaScript/TypeScript sources.

Detection is deterministic and purely syntactic: no request is made, no code is
imported or executed, and no path is guessed. A decorator whose path is not a
string literal produces no endpoint at all rather than a fabricated "/".

Supported, and nothing beyond it:

* FastAPI / Starlette decorators on app/router-style receivers
  (@app.get(...), @router.post(...), @api_router.put(...)).
* Flask route decorators (@app.route("/x", methods=[...])) including the
  methods list; a route without methods is a GET (Flask's default).
* Django URLconf helpers (path(), re_path(), url()) but only inside a module
  named urls.py. Django matches by URL pattern, not by HTTP verb, so those
  endpoints are recorded with method ANY instead of pretending they are GETs.
* Next.js route handlers (export function GET) but only in a real
  app/**/route.ts or pages/api/** file, with the route derived from the file
  path. A handler exported from any other module is not an HTTP route.
* Express-style app.get("/x", ...) / router.post(...).
"""

import os
import re

from app.core.constants import filter_skip_dirs
from app.indexing.models import CodeGraph, GraphEdge, GraphNode

_HTTP_METHODS = "get|post|put|patch|delete|options|head"

#: FastAPI/Starlette/Flask-2 style method decorator with a literal route. The
#: leading @ is what keeps requests.get("/x") from matching.
FASTAPI_DECORATOR_RE = re.compile(
    r"@\s*(?:app|api|bp|blueprint|\w*router|\w+_app)\s*\.\s*(?:"
    + _HTTP_METHODS
    + r")\s*\(\s*[\"']([^\"']+)[\"']",
    re.IGNORECASE,
)

#: Flask route decorator with an optional methods=[...] list.
FLASK_ROUTE_RE = re.compile(
    r"@\s*(?:app|bp|blueprint|\w+_bp|\w+_blueprint)\s*\.\s*route\s*\(\s*"
    r"[\"']([^\"']+)[\"']([^)]*)",
    re.IGNORECASE,
)
_FLASK_METHODS_RE = re.compile(r"methods\s*=\s*\[([^\]]*)\]", re.IGNORECASE)

#: Django URLconf helpers. Applied only to urls.py modules.
DJANGO_URL_PATTERNS = [
    re.compile(r"\bpath\s*\(\s*[\"']([^\"']+)[\"']"),
    re.compile(r"\bre_path\s*\(\s*r?[\"']([^\"']+)[\"']"),
    re.compile(r"\burl\s*\(\s*r?[\"']([^\"']+)[\"']"),
]

#: Express-style method routes. The receiver is part of the match so
#: someObject.get("key") in arbitrary JS never becomes a route.
EXPRESS_PATTERNS = [
    re.compile(
        r"\b(?:app|router|api|server)\s*\.\s*(get|post|put|delete|patch|use)\s*"
        r"\(\s*[\"']([^\"']+)[\"']",
        re.IGNORECASE,
    )
]

NEXTJS_API_PATTERNS = [
    re.compile(r"export\s+(?:async\s+)?function\s+(GET|POST|PUT|DELETE|PATCH)\b"),
    re.compile(r"export\s+(?:const|let|var)\s+(GET|POST|PUT|DELETE|PATCH)\s*="),
]

_NEXT_APP_ROUTE_RE = re.compile(
    r"(?:^|/)app/(?P<dir>(?:.+/)?)route\.(?:ts|tsx|js|jsx)$"
)
_NEXT_PAGES_API_RE = re.compile(
    r"(?:^|/)pages/api/(?P<dir>.+)\.(?:ts|tsx|js|jsx)$"
)
_ROUTE_GROUP_RE = re.compile(r"\([^)]*\)/?")
_DYNAMIC_SEGMENT_RE = re.compile(r"\[([^\]]+)\]")


def _nextjs_route_path(relative_path: str) -> str | None:
    """Return the URL path a Next.js route file serves, or None."""
    posix = relative_path.replace(os.sep, "/")
    match = _NEXT_APP_ROUTE_RE.search(posix)
    if match:
        directory = _ROUTE_GROUP_RE.sub("", match.group("dir") or "").strip("/")
        return f"/{directory}" if directory else "/"
    match = _NEXT_PAGES_API_RE.search(posix)
    if match:
        directory = match.group("dir")
        directory = re.sub(r"(?:^|/)index$", "", directory)
        directory = _DYNAMIC_SEGMENT_RE.sub(r"[\1]", directory)
        return f"/api/{directory}"
    return None


def _line_of(content: str, offset: int) -> int:
    return content.count("\n", 0, offset) + 1


def _python_endpoints(relative_path: str, content: str) -> list[tuple[str, str, int]]:
    endpoints: list[tuple[str, str, int]] = []

    for match in FASTAPI_DECORATOR_RE.finditer(content):
        decorator = content[match.start() : match.end()]
        method_match = re.search(_HTTP_METHODS, decorator, re.IGNORECASE)
        if not method_match:
            continue
        endpoints.append(
            (
                method_match.group(0).upper(),
                match.group(1),
                _line_of(content, match.start()),
            )
        )

    for match in FLASK_ROUTE_RE.finditer(content):
        route = match.group(1)
        line = _line_of(content, match.start())
        methods_match = _FLASK_METHODS_RE.search(match.group(2) or "")
        if methods_match:
            methods = [
                item.strip().strip("\"'").upper()
                for item in methods_match.group(1).split(",")
                if item.strip()
            ]
        else:
            methods = ["GET"]
        for method in methods:
            endpoints.append((method, route, line))

    if os.path.basename(relative_path).lower() == "urls.py":
        for pattern in DJANGO_URL_PATTERNS:
            for match in pattern.finditer(content):
                endpoints.append(
                    ("ANY", match.group(1), _line_of(content, match.start()))
                )

    return endpoints


def _javascript_endpoints(
    relative_path: str, content: str
) -> list[tuple[str, str, int]]:
    endpoints: list[tuple[str, str, int]] = []

    for pattern in EXPRESS_PATTERNS:
        for match in pattern.finditer(content):
            endpoints.append(
                (
                    match.group(1).upper(),
                    match.group(2),
                    _line_of(content, match.start()),
                )
            )

    next_route = _nextjs_route_path(relative_path)
    if next_route is not None:
        for pattern in NEXTJS_API_PATTERNS:
            for match in pattern.finditer(content):
                endpoints.append(
                    (
                        match.group(1).upper(),
                        next_route,
                        _line_of(content, match.start()),
                    )
                )

    return endpoints


def build_api_graph(repo_path: str) -> CodeGraph:
    graph = CodeGraph()

    # (relative file, method, route, line) - collected first so the final
    # graph is emitted in a stable, path-then-line order.
    discovered: list[tuple[str, str, str, int]] = []

    for root, dirs, files in os.walk(repo_path):
        dirs[:] = filter_skip_dirs(dirs)
        for f in files:
            if not f.endswith((".py", ".js", ".ts", ".tsx", ".jsx")):
                continue

            fp = os.path.join(root, f)
            rel_path = os.path.relpath(fp, repo_path).replace(os.sep, "/")
            try:
                with open(fp, "r", encoding="utf-8", errors="ignore") as fh:
                    content = fh.read()
            except OSError:
                continue

            if f.endswith(".py"):
                found = _python_endpoints(rel_path, content)
            else:
                found = _javascript_endpoints(rel_path, content)

            for method, route, line in found:
                path = route if route.startswith("/") else f"/{route}"
                discovered.append((rel_path, method, path, line))

    seen: set[tuple[str, str, str, int]] = set()
    for rel_path, method, path, line in sorted(
        discovered, key=lambda item: (item[0], item[3], item[1], item[2])
    ):
        key = (rel_path, method, path, line)
        if key in seen:
            continue
        seen.add(key)

        file_id = f"file:{rel_path}"
        endpoint_id = f"endpoint:{method}:{path}:{rel_path}"
        graph.nodes.append(
            GraphNode(
                id=endpoint_id,
                type="endpoint",
                name=f"{method} {path}",
                file_path=rel_path,
                line_start=line,
                line_end=line,
                metadata={"method": method, "path": path},
            )
        )
        graph.edges.append(
            GraphEdge(source=file_id, target=endpoint_id, type="defines")
        )

    return graph
