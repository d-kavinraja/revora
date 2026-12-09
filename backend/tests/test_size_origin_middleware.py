"""Tests for the size-limit and origin-check middleware gates."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.testclient import TestClient

from app.middleware.size_limit import OriginCheckMiddleware, RequestSizeLimitMiddleware


def build_app() -> FastAPI:
    app = FastAPI()
    app.state.cors_origins = ["frontend.example.com"]
    app.add_middleware(
        RequestSizeLimitMiddleware, max_upload_size=10 * 1024 * 1024
    )
    app.add_middleware(OriginCheckMiddleware)

    @app.post("/api/v1/webhooks/github")
    async def webhook(request: Request):
        return JSONResponse({"ok": True})

    @app.post("/api/v1/auth/login")
    async def login(request: Request):
        return JSONResponse({"ok": True})

    return app


client = TestClient(build_app())


def test_webhook_oversize_payload_is_413():
    """The webhook gate still rejects a payload above the upload cap."""
    resp = client.post(
        "/api/v1/webhooks/github",
        content=b"x",
        headers={
            "content-type": "application/json",
            "content-length": str(11 * 1024 * 1024),
        },
    )
    assert resp.status_code == 413


def test_webhook_normal_payload_passes_size_gate():
    resp = client.post(
        "/api/v1/webhooks/github",
        content=b"{}",
        headers={"content-type": "application/json"},
    )
    assert resp.status_code == 200


def test_cross_origin_unsafe_request_is_403():
    resp = client.post(
        "/api/v1/auth/login",
        content=b"{}",
        headers={
            "content-type": "application/json",
            "origin": "https://evil.example.org",
        },
    )
    assert resp.status_code == 403


def test_allowlisted_origin_passes():
    resp = client.post(
        "/api/v1/auth/login",
        content=b"{}",
        headers={
            "content-type": "application/json",
            "origin": "https://frontend.example.com",
        },
    )
    assert resp.status_code == 200


def test_same_origin_host_passes():
    resp = client.post(
        "/api/v1/auth/login",
        content=b"{}",
        headers={
            "content-type": "application/json",
            "origin": "https://testserver",
        },
    )
    assert resp.status_code == 200


def test_webhook_origin_exempt():
    """GitHub's foreign Origin must not block HMAC-authenticated webhooks."""
    resp = client.post(
        "/api/v1/webhooks/github",
        content=b"{}",
        headers={
            "content-type": "application/json",
            "origin": "https://github.com",
        },
    )
    assert resp.status_code == 200
