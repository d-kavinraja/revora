"""Endpoint detection: correct methods/routes, and no fabricated endpoints."""

import os

import pytest

from app.core.constants import is_vendored_path
from app.indexing.api_graph import build_api_graph


def _write(root, relative_path: str, body: str) -> None:
    path = os.path.join(str(root), relative_path.replace("/", os.sep))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)


def _endpoints(graph) -> list[tuple[str, str, str, int]]:
    return [
        (
            node.metadata["method"],
            node.metadata["path"],
            node.file_path,
            node.line_start,
        )
        for node in graph.nodes
        if node.type == "endpoint"
    ]


@pytest.fixture
def fastapi_repo(tmp_path):
    _write(
        tmp_path,
        "app/main.py",
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "\n"
        '@app.get("/items")\n'
        "def list_items(): ...\n"
        "\n"
        '@app.post("/items")\n'
        "def create_item(): ...\n"
        "\n"
        '@app.put("/items/{item_id}")\n'
        "def replace_item(item_id): ...\n"
        "\n"
        '@app.patch("/items/{item_id}")\n'
        "def patch_item(item_id): ...\n"
        "\n"
        '@app.delete("/items/{item_id}")\n'
        "def delete_item(item_id): ...\n"
        "\n",
    )
    _write(
        tmp_path,
        "app/routes/users.py",
        "from fastapi import APIRouter\n"
        'router = APIRouter(prefix="/users")\n'
        "\n"
        '@router.get("/me")\n'
        "def me(): ...\n"
        "\n",
    )
    return tmp_path


def test_fastapi_method_decorators_keep_their_method(fastapi_repo):
    endpoints = _endpoints(build_api_graph(str(fastapi_repo)))
    assert ("GET", "/items", "app/main.py", 4) in endpoints
    assert ("POST", "/items", "app/main.py", 7) in endpoints
    assert ("PUT", "/items/{item_id}", "app/main.py", 10) in endpoints
    assert ("PATCH", "/items/{item_id}", "app/main.py", 13) in endpoints
    assert ("DELETE", "/items/{item_id}", "app/main.py", 16) in endpoints


def test_router_decorators_are_detected(fastapi_repo):
    endpoints = _endpoints(build_api_graph(str(fastapi_repo)))
    assert ("GET", "/me", "app/routes/users.py", 4) in endpoints


def test_non_literal_route_decorator_creates_no_endpoint(tmp_path):
    """A decorator without a string literal must not become GET /.

    The previous detector emitted a bare "GET /" for every such decorator,
    which then showed up as a real endpoint in the API report.
    """
    _write(
        tmp_path,
        "app/main.py",
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "settings = {}\n"
        '@app.get(settings["some_path"])\n'
        "def dynamic(): ...\n",
    )
    assert build_api_graph(str(tmp_path)).nodes == []


def test_flask_route_methods_are_honoured(tmp_path):
    _write(
        tmp_path,
        "app/flask_app.py",
        "from flask import Flask\n"
        "app = Flask(__name__)\n"
        "\n"
        '@app.route("/hello")\n'
        "def hello(): ...\n"
        "\n"
        '@app.route("/submit", methods=["POST", "PUT"])\n'
        "def submit(): ...\n",
    )
    endpoints = _endpoints(build_api_graph(str(tmp_path)))
    assert ("GET", "/hello", "app/flask_app.py", 4) in endpoints
    assert ("POST", "/submit", "app/flask_app.py", 7) in endpoints
    assert ("PUT", "/submit", "app/flask_app.py", 7) in endpoints
    assert not any(method == "GET" and path == "/submit" for method, path, _, _ in endpoints)


def test_django_paths_are_read_only_from_urlconfs(tmp_path):
    _write(
        tmp_path,
        "app/urls.py",
        "from django.urls import path, re_path\n"
        "urlpatterns = [\n"
        '    path("users/", views.list_users),\n'
        '    re_path(r"^legacy/$", views.legacy),\n'
        "]\n",
    )
    _write(
        tmp_path,
        "app/views.py",
        "def helper(tmp_path):\n"
        '    return path("not-a-route")\n',
    )
    _write(
        tmp_path,
        "tests/test_paths.py",
        "def test_path(tmp_path):\n"
        '    assert tmp_path("nested") is not None\n',
    )
    endpoints = _endpoints(build_api_graph(str(tmp_path)))
    routes = {(path, method) for method, path, _, _ in endpoints}
    assert ("/users/", "ANY") in routes
    assert ("/^legacy/$", "ANY") in routes
    # A generic path() call and a pytest fixture path are not URL patterns.
    assert not any(path in {"/not-a-route", "/nested"} for path, _ in routes)
    # Django dispatches by URL, so claiming a verb would be a fabrication.
    assert all(method == "ANY" for method, _, file, _ in endpoints if file == "app/urls.py")


def test_pytest_tmp_path_is_not_a_route(tmp_path):
    _write(
        tmp_path,
        "tests/test_thing.py",
        "def test_thing(tmp_path):\n"
        '    folder = tmp_path("sub")\n'
        "    assert folder\n",
    )
    assert build_api_graph(str(tmp_path)).nodes == []


def test_express_routes_require_a_server_receiver(tmp_path):
    _write(
        tmp_path,
        "web/index.js",
        'app.get("/home", handler)\n'
        'router.post("/save", handler)\n'
        'someObject.get("config-key")\n'
        'cache.delete("k")\n',
    )
    endpoints = _endpoints(build_api_graph(str(tmp_path)))
    routes = {(method, path) for method, path, _, _ in endpoints}
    assert ("GET", "/home") in routes
    assert ("POST", "/save") in routes
    assert not any(path == "/config-key" for _, path in routes)


def test_nextjs_handlers_only_in_route_files(tmp_path):
    _write(
        tmp_path,
        "app/api/items/route.ts",
        "export async function GET(request) { return Response.json([]) }\n"
        "export const POST = async (request) => Response.json({})\n",
    )
    _write(
        tmp_path,
        "app/(marketing)/about/page.tsx",
        "export function GET() { return null }\n",
    )
    _write(tmp_path, "lib/helpers.ts", "export function GET() { return null }\n")

    endpoints = _endpoints(build_api_graph(str(tmp_path)))
    by_file: dict[str, set[tuple[str, str]]] = {}
    for method, path, file, _line in endpoints:
        by_file.setdefault(file, set()).add((method, path))

    assert by_file["app/api/items/route.ts"] == {("GET", "/api/items"), ("POST", "/api/items")}
    assert "lib/helpers.ts" not in by_file
    assert "app/(marketing)/about/page.tsx" not in by_file


def test_pages_api_route_is_derived_from_the_file_path(tmp_path):
    _write(tmp_path, "pages/api/users/[id].ts", "export default function handler() {}\n")
    endpoints = _endpoints(build_api_graph(str(tmp_path)))
    assert not endpoints  # a default handler says nothing about the HTTP verb


def test_vendored_tree_never_yields_endpoints(tmp_path):
    _write(
        tmp_path,
        ".venv/lib/python3.11/site-packages/fake/api.py",
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        '@app.get("/vendored")\n'
        "def v(): ...\n",
    )
    _write(
        tmp_path,
        "third_party/bundle/api.py",
        '@app.get("/vendored")\ndef v(): ...\n',
    )
    _write(
        tmp_path,
        "app/main.py",
        '@app.get("/real")\ndef v(): ...\n',
    )
    endpoints = _endpoints(build_api_graph(str(tmp_path)))
    assert [path for _, path, _, _ in endpoints] == ["/real"]


def test_endpoints_are_ordered_by_file_then_line(tmp_path):
    _write(
        tmp_path,
        "app/z_last.py",
        '@app.get("/z")\ndef z(): ...\n',
    )
    _write(
        tmp_path,
        "app/a_first.py",
        '@app.post("/a2")\ndef a2(): ...\n'
        '@app.get("/a1")\ndef a1(): ...\n',
    )
    endpoints = _endpoints(build_api_graph(str(tmp_path)))
    assert [(file, line) for _, _, file, line in endpoints] == [
        ("app/a_first.py", 1),
        ("app/a_first.py", 3),
        ("app/z_last.py", 1),
    ]


def test_is_vendored_path_ignores_a_file_named_like_an_excluded_dir():
    assert is_vendored_path(".venv/lib/python/site-packages/x.py")
    assert is_vendored_path("vendor/lib/bundled.go")
    assert not is_vendored_path(".env")
    assert not is_vendored_path("app/env.py")
    assert not is_vendored_path("app/services/local_analysis_service.py")
