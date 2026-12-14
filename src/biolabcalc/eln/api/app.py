"""
Module: biolabcalc.eln.api.app
Component: FastAPI & Standalone ASGI Application Factory
Architectural Role: ASGI application factory mounting all REST routes (campaigns, timepoints, files,
fplc, nanodrop, gels, inventory, sequences, sops, search), WebSocket real-time connections,
CORS middleware, error handling, and in-process testing harness.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import urllib.parse
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from .auth import AuthorizationError, UserSession, get_auth_service
from .router import Route, Router
from .routes import ALL_ROUTERS
from .websocket_manager import get_websocket_manager, validate_websocket_origin

try:
    from ... import __version__ as _PACKAGE_VERSION
except ImportError:
    _PACKAGE_VERSION = "1.6.0"

logger = logging.getLogger("biolabcalc.eln.api")


class _ASGIWebSocketAdapter:
    """Adapter exposing send_json()/send_text() over an ASGI websocket send callable."""

    def __init__(self, send: Callable) -> None:
        self._send = send

    async def send_json(self, data: Dict[str, Any]) -> None:
        await self._send({"type": "websocket.send", "text": json.dumps(data, default=str)})

    async def send_text(self, text: str) -> None:
        await self._send({"type": "websocket.send", "text": text})


class ASGIApplication:
    """
    Standard ASGI 3.0 application supporting REST routing, JSON serializing, and WebSocket messaging.

    Architectural Role: Pure-Python ASGI 3.0 compliant dispatcher capable of executing standalone
    or running inside uvicorn, hypercorn, or in-memory TestClient.
    """

    def __init__(
        self,
        title: str = "BioLabCalc ELN & LIMS Pipeline API",
        version: Optional[str] = None,
        static_dir: Optional[str] = None,
        templates_dir: Optional[str] = None,
    ) -> None:
        """
        Initialize ASGI application.

        Parameter title (str): API title.
        Parameter version (Optional[str]): Semantic version (defaults to biolabcalc.__version__).
        Parameter static_dir (Optional[str]): Optional static directory to serve assets from.
        Parameter templates_dir (Optional[str]): Optional templates directory containing index.html.
        """
        self.title = title
        self.version = version or _PACKAGE_VERSION
        self.static_dir = static_dir
        self.templates_dir = templates_dir
        self.router = Router()
        self.auth_service = get_auth_service()
        self.ws_manager = get_websocket_manager()

        # Mount all route handlers
        for sub_router in ALL_ROUTERS:
            self.router.include_router(sub_router)

        # Cleanly expose /api/v1/<resource> aliases for /api/<resource> routes (and vice-versa)
        existing_routes = {(r.method, r.path_pattern) for r in self.router.routes}
        for r in list(self.router.routes):
            if r.path_pattern.startswith("/api/") and not r.path_pattern.startswith("/api/v1/"):
                v1_path = "/api/v1/" + r.path_pattern[len("/api/"):]
                if (r.method, v1_path) not in existing_routes:
                    self.router.routes.append(Route(method=r.method, path_pattern=v1_path, handler=r.handler))
                    existing_routes.add((r.method, v1_path))
            elif r.path_pattern.startswith("/api/v1/"):
                legacy_path = "/api/" + r.path_pattern[len("/api/v1/"):]
                if (r.method, legacy_path) not in existing_routes:
                    self.router.routes.append(Route(method=r.method, path_pattern=legacy_path, handler=r.handler))
                    existing_routes.add((r.method, legacy_path))

        # Root index endpoint
        @self.router.get("/")
        def root_index(current_user: Optional[UserSession] = None) -> Dict[str, Any]:
            return {
                "status": "online",
                "service": self.title,
                "version": self.version,
                "description": "BioLabCalc Electronic Lab Notebook (ELN) & Multi-Modal LIMS Pipeline API",
                "endpoints": {
                    "health": "/health",
                    "campaigns": "/api/campaigns",
                    "sequences": "/api/sequences",
                    "inventory": "/api/inventory",
                    "nanodrop": "/api/nanodrop",
                    "gels": "/api/gels",
                    "fplc": "/api/fplc",
                    "timepoints": "/api/timepoints",
                    "sops": "/api/sops",
                    "search": "/api/search",
                    "files": "/api/files",
                },
                "ui": "/",
            }

        # Healthcheck endpoint
        @self.router.get("/health")
        def health_check(current_user: Optional[UserSession] = None) -> Dict[str, Any]:
            return {
                "status": "healthy",
                "service": self.title,
                "version": self.version,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }

    async def __call__(self, scope: Dict[str, Any], receive: Callable, send: Callable) -> None:
        """
        ASGI 3.0 entry point.

        Parameter scope (Dict[str, Any]): ASGI connection scope.
        Parameter receive (Callable): Inbound event receiver.
        Parameter send (Callable): Outbound event transmitter.
        """
        scope_type = scope.get("type")
        if scope_type == "http":
            await self._handle_http(scope, receive, send)
        elif scope_type == "websocket":
            await self._handle_websocket(scope, receive, send)
        elif scope_type == "lifespan":
            await self._handle_lifespan(scope, receive, send)
        else:
            raise ValueError(f"Unsupported ASGI scope type: '{scope_type}'")

    def dispatch_sync(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Execute synchronous in-process request dispatch without requiring an active event loop.

        Parameter method (str): HTTP method verb.
        Parameter path (str): Target path including optional query string.
        Parameter payload (Optional[Dict[str, Any]]): JSON body dictionary.
        Parameter headers (Optional[Dict[str, str]]): HTTP headers dictionary.
        Return Type: Dict[str, Any]
        """
        parsed = urllib.parse.urlparse(path)
        path_only = parsed.path
        query_params = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        req_headers = {k.lower(): v for k, v in (headers or {}).items()}

        if method.upper() == "OPTIONS":
            return {"status_code": 204, "json": {}, "body": b""}

        auth_header = req_headers.get("authorization")
        try:
            current_user = self.auth_service.authenticate_token(auth_header)
        except AuthorizationError as ae:
            err = {"status": "error", "message": str(ae)}
            return {"status_code": 401, "json": err, "body": json.dumps(err).encode("utf-8")}

        matched_route: Optional[Tuple[Callable, Dict[str, str]]] = None
        for r in self.router.routes:
            path_params = r.match(method, path_only)
            if path_params is not None:
                matched_route = (r.handler, path_params)
                break

        if not matched_route:
            return {
                "status_code": 404,
                "json": {"status": "error", "message": f"Endpoint '{method} {path_only}' not found."},
                "body": b'{"status": "error"}',
            }

        handler, path_params = matched_route

        sig = inspect.signature(handler)
        kwargs: Dict[str, Any] = {}
        for param_name, param in sig.parameters.items():
            if param_name in path_params:
                kwargs[param_name] = path_params[param_name]
            elif param_name == "payload":
                kwargs["payload"] = payload or {}
            elif param_name == "current_user":
                kwargs["current_user"] = current_user
            elif param_name in query_params:
                kwargs[param_name] = query_params[param_name]
            elif param.default is not inspect.Parameter.empty:
                kwargs[param_name] = param.default

        try:
            if inspect.iscoroutinefunction(handler):
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    loop = None
                if loop and loop.is_running():
                    import concurrent.futures
                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                        result = pool.submit(lambda: asyncio.run(handler(**kwargs))).result()
                else:
                    result = asyncio.run(handler(**kwargs))
            else:
                result = handler(**kwargs)

            status_code = 200
            if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], int):
                data, status_code = result
            else:
                data = result

            if isinstance(data, dict) and data.get("_binary"):
                raw_bytes = data.get("content") or b""
                if isinstance(raw_bytes, bytearray):
                    raw_bytes = bytes(raw_bytes)
                ctype = str(data.get("content_type") or "application/octet-stream")
                fname = data.get("filename")
                resp_headers = {"content-type": ctype}
                if fname:
                    safe_name = os.path.basename(str(fname)).replace('"', "")
                    resp_headers["content-disposition"] = f'attachment; filename="{safe_name}"'
                return {
                    "status_code": status_code,
                    "json": None,
                    "body": raw_bytes,
                    "_binary": True,
                    "content_type": ctype,
                    "filename": fname,
                    "headers": resp_headers,
                }

            body_bytes = json.dumps(data, default=str).encode("utf-8")
            return {"status_code": status_code, "json": data, "body": body_bytes}

        except AuthorizationError as ae:
            err = {"status": "error", "message": str(ae)}
            return {"status_code": 403, "json": err, "body": json.dumps(err).encode("utf-8")}
        except KeyError as ke:
            ke_msg = str(ke)
            lower_msg = ke_msg.lower()
            if "not found" in lower_msg or "does not exist" in lower_msg:
                err = {"status": "error", "message": ke_msg}
                return {"status_code": 404, "json": err, "body": json.dumps(err).encode("utf-8")}
            err = {"status": "error", "message": f"Missing required field: {ke_msg}"}
            return {"status_code": 400, "json": err, "body": json.dumps(err).encode("utf-8")}
        except ValueError as ve:
            err = {"status": "error", "message": str(ve)}
            return {"status_code": 400, "json": err, "body": json.dumps(err).encode("utf-8")}
        except Exception as ex:
            err = {"status": "error", "message": f"Internal server error: {ex}"}
            return {"status_code": 500, "json": err, "body": json.dumps(err).encode("utf-8")}
    async def _handle_http(self, scope: Dict[str, Any], receive: Callable, send: Callable) -> None:
        """Dispatch HTTP request."""
        method = scope.get("method", "GET").upper()
        path = scope.get("path", "/")
        query_string = scope.get("query_string", b"").decode("utf-8")
        full_path = path + ("?" + query_string if query_string else "")

        if method == "OPTIONS":
            await self._send_cors_preflight(send)
            return

        headers_raw = scope.get("headers", [])
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in headers_raw}

        max_body_bytes = 50 * 1024 * 1024 if "/excel/" in path or "/import" in path else 10 * 1024 * 1024
        content_len_hdr = headers.get("content-length")
        if content_len_hdr:
            try:
                if int(content_len_hdr) > max_body_bytes:
                    await self._send_json_response(send, 413, {"status": "error", "message": "Request body too large"})
                    return
            except ValueError:
                pass

        chunks: List[bytes] = []
        total_len = 0
        more_body = True
        while more_body:
            message = await receive()
            chunk = message.get("body", b"")
            if chunk:
                total_len += len(chunk)
                if total_len > max_body_bytes:
                    await self._send_json_response(send, 413, {"status": "error", "message": "Request body too large"})
                    return
                chunks.append(chunk)
            more_body = message.get("more_body", False)
        body_bytes = b"".join(chunks)

        payload: Optional[Dict[str, Any]] = None
        if body_bytes:
            content_type = headers.get("content-type", "")
            if "application/json" in content_type or body_bytes.startswith(b"{"):
                try:
                    payload = json.loads(body_bytes.decode("utf-8"))
                except Exception as e:
                    await self._send_json_response(send, 400, {"status": "error", "message": f"Malformed JSON: {e}"})
                    return

        # Check static files & root SPA (safeguarded against directory traversal)
        if method == "GET":
            import posixpath
            norm_path = posixpath.normpath(path)
            # 1. Root SPA HTML page
            if norm_path in ("/", "/index.html", "."):
                tmpl_dir = self.templates_dir
                if not tmpl_dir and self.static_dir:
                    candidate = os.path.join(os.path.dirname(self.static_dir), "templates")
                    if os.path.isdir(candidate):
                        tmpl_dir = candidate
                if not tmpl_dir:
                    try:
                        from ..web import get_web_dir
                        tmpl_dir = os.path.join(get_web_dir(), "templates")
                    except Exception:
                        pass

                index_path = os.path.join(tmpl_dir, "index.html") if tmpl_dir else None
                accept = headers.get("accept", "")
                wants_json = "application/json" in accept and "text/html" not in accept
                if not wants_json and index_path and os.path.isfile(index_path):
                    await self._serve_static(send, index_path, content_type="text/html; charset=utf-8")
                    return

            # 2. Static assets (/static/... or files inside static_dir)
            if self.static_dir and os.path.isdir(self.static_dir):
                real_static = os.path.realpath(self.static_dir)
                clean_rel = norm_path
                if clean_rel.startswith("/static/"):
                    clean_rel = clean_rel[len("/static/"):]
                elif clean_rel.startswith("static/"):
                    clean_rel = clean_rel[len("static/"):]
                else:
                    clean_rel = clean_rel.lstrip("/")
                rel_parts = [p for p in clean_rel.replace("\\", "/").split("/") if p and p != "."]
                if rel_parts and ".." not in rel_parts:
                    target = os.path.realpath(os.path.join(real_static, *rel_parts))
                    if os.path.commonpath([real_static, target]) == real_static and os.path.isfile(target):
                        await self._serve_static(send, target)
                        return

        res = self.dispatch_sync(method=method, path=full_path, payload=payload, headers=headers)
        if res.get("_binary"):
            await self._send_binary_response(
                send,
                res["status_code"],
                res.get("body", b""),
                content_type=res.get("content_type", "application/octet-stream"),
                filename=res.get("filename"),
            )
            return
        await self._send_json_response(send, res["status_code"], res["json"])

    async def _handle_websocket(self, scope: Dict[str, Any], receive: Callable, send: Callable) -> None:
        """Dispatch WebSocket connection with Origin validation and unique client IDs."""
        headers_raw = scope.get("headers", [])
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in headers_raw}
        if not validate_websocket_origin(headers.get("origin"), headers.get("host")):
            await send({"type": "websocket.close", "code": 4003})
            return

        path = scope.get("path", "/ws")
        base_id = path.rstrip("/").split("/")[-1] if path not in ("/ws", "/ws/", "") else "client"
        client_id = f"{base_id}-{uuid.uuid4().hex}"

        # Accept connection
        await send({"type": "websocket.accept"})
        adapter = _ASGIWebSocketAdapter(send)
        conn = self.ws_manager.connect(client_id=client_id, websocket=adapter)

        try:
            while True:
                msg = await receive()
                msg_type = msg.get("type")
                if msg_type == "websocket.disconnect":
                    break
                elif msg_type == "websocket.receive":
                    text = msg.get("text", "")
                    if text:
                        try:
                            data = json.loads(text)
                            action = data.get("action")
                            topic = data.get("topic")
                            if action == "subscribe" and topic:
                                self.ws_manager.subscribe(client_id, topic)
                                await conn.send_json({"event": "SUBSCRIBED", "topic": topic, "client_id": client_id})
                            elif action == "unsubscribe" and topic:
                                self.ws_manager.unsubscribe(client_id, topic)
                            elif action == "ping":
                                await conn.send_json({"event": "PONG"})
                        except Exception as e:
                            logger.warning(f"Error handling WebSocket message: {e}")
        finally:
            self.ws_manager.disconnect(client_id)

    async def _handle_lifespan(self, scope: Dict[str, Any], receive: Callable, send: Callable) -> None:
        """ASGI lifespan startup/shutdown."""
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                break

    async def _send_cors_preflight(self, send: Callable) -> None:
        """Send 204 response with CORS headers."""
        headers = [
            (b"access-control-allow-origin", b"*"),
            (b"access-control-allow-methods", b"GET, POST, PUT, PATCH, DELETE, OPTIONS"),
            (b"access-control-allow-headers", b"Content-Type, Authorization, X-Requested-With"),
            (b"access-control-max-age", b"86400"),
        ]
        await send({"type": "http.response.start", "status": 204, "headers": headers})
        await send({"type": "http.response.body", "body": b""})

    async def _send_binary_response(
        self,
        send: Callable,
        status_code: int,
        content: bytes,
        content_type: str = "application/octet-stream",
        filename: Optional[str] = None,
    ) -> None:
        """Send raw binary file response (e.g. .xlsx exports) with attachment disposition."""
        headers = [
            (b"content-type", content_type.encode("ascii")),
            (b"content-length", str(len(content)).encode("ascii")),
            (b"x-content-type-options", b"nosniff"),
            (b"access-control-allow-origin", b"*"),
        ]
        if filename:
            safe_name = os.path.basename(str(filename)).replace('"', "")
            headers.append((b"content-disposition", f'attachment; filename="{safe_name}"'.encode("latin1")))
        await send({"type": "http.response.start", "status": status_code, "headers": headers})
        await send({"type": "http.response.body", "body": content})

    async def _send_json_response(self, send: Callable, status_code: int, data: Any) -> None:
        """Send JSON response with CORS headers."""
        body_bytes = json.dumps(data, default=str).encode("utf-8")
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body_bytes)).encode("ascii")),
            (b"access-control-allow-origin", b"*"),
        ]
        await send({"type": "http.response.start", "status": status_code, "headers": headers})
        await send({"type": "http.response.body", "body": body_bytes})

    async def _serve_static(self, send: Callable, filepath: str, content_type: Optional[str] = None) -> None:
        """Serve static file bytes with accurate MIME content-type."""
        if not content_type:
            ext = os.path.splitext(filepath)[1].lower()
            mime_map = {
                ".html": "text/html; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".mjs": "application/javascript; charset=utf-8",
                ".json": "application/json; charset=utf-8",
                ".svg": "image/svg+xml",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".ico": "image/x-icon",
            }
            content_type = mime_map.get(ext, "application/octet-stream")

        with open(filepath, "rb") as f:
            content = f.read()
        is_svg = filepath.lower().endswith(".svg")
        csp = (
            b"default-src 'none'; style-src 'unsafe-inline'"
            if is_svg
            else b"default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'"
        )
        headers = [
            (b"content-type", content_type.encode("ascii")),
            (b"content-length", str(len(content)).encode("ascii")),
            (b"x-content-type-options", b"nosniff"),
            (b"content-security-policy", csp),
            (b"access-control-allow-origin", b"*"),
        ]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": content})


class TestClient:
    """
    Synchronous and asynchronous in-process test client for ASGI application.

    Architectural Role: Executes HTTP requests directly against ASGI application without opening network ports.
    """

    def __init__(self, app: ASGIApplication) -> None:
        """
        Initialize TestClient with ASGI application.

        Parameter app (ASGIApplication): Application instance.
        """
        self.app = app

    async def async_request(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Execute an asynchronous request through the ASGI pipeline.

        Parameter method (str): HTTP method.
        Parameter path (str): Target path.
        Parameter payload (Optional[Dict[str, Any]]): JSON body.
        Parameter headers (Optional[Dict[str, str]]): HTTP headers.
        Return Type: Dict[str, Any]
        """
        logger.debug("Inside async_request for %s %s", method, path)
        req_headers = headers or {}
        body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else b""
        if payload is not None and "content-type" not in [k.lower() for k in req_headers]:
            req_headers["content-type"] = "application/json"

        scope_headers = [(k.lower().encode("latin1"), v.encode("latin1")) for k, v in req_headers.items()]

        # Split path and query
        parsed = urllib.parse.urlparse(path)
        scope = {
            "type": "http",
            "method": method.upper(),
            "path": parsed.path,
            "query_string": parsed.query.encode("utf-8"),
            "headers": scope_headers,
        }

        response_status = 200
        response_body = b""
        response_headers: Dict[str, str] = {}

        async def receive() -> Dict[str, Any]:
            return {"type": "http.request", "body": body_bytes, "more_body": False}

        async def send(message: Dict[str, Any]) -> None:
            nonlocal response_status, response_body, response_headers
            if message["type"] == "http.response.start":
                response_status = message["status"]
                response_headers = {
                    k.decode("latin1").lower(): v.decode("latin1")
                    for k, v in message.get("headers", [])
                }
            elif message["type"] == "http.response.body":
                response_body += message.get("body", b"")

        await self.app(scope, receive, send)

        parsed_json: Optional[Dict[str, Any]] = None
        if response_body:
            try:
                parsed_json = json.loads(response_body.decode("utf-8"))
            except Exception:
                parsed_json = None

        return {
            "status_code": response_status,
            "json": parsed_json,
            "body": response_body,
            "headers": response_headers,
        }

    def request(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        Synchronous request wrapper.

        Parameter method (str): HTTP method.
        Parameter path (str): Path.
        Parameter payload (Optional[Dict[str, Any]]): JSON body.
        Parameter headers (Optional[Dict[str, str]]): HTTP headers.
        Return Type: Dict[str, Any]
        """
        effective_headers = dict(headers) if headers is not None else {"Authorization": "Bearer token-active-researcher"}
        return self.app.dispatch_sync(method, path, payload, effective_headers)

    def get(self, path: str, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """GET shortcut."""
        return self.request("GET", path, headers=headers)

    def post(self, path: str, payload: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """POST shortcut."""
        return self.request("POST", path, payload=payload, headers=headers)

    def put(self, path: str, payload: Optional[Dict[str, Any]] = None, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """PUT shortcut."""
        return self.request("PUT", path, payload=payload, headers=headers)

    def delete(self, path: str, headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """DELETE shortcut."""
        return self.request("DELETE", path, headers=headers)


def create_app(
    title: str = "BioLabCalc ELN & LIMS Pipeline",
    version: Optional[str] = None,
    static_dir: Optional[str] = None,
    templates_dir: Optional[str] = None,
) -> ASGIApplication:
    """
    Factory function creating and configuring the ELN & LIMS ASGI application.

    Parameter title (str): Application title.
    Parameter version (Optional[str]): Application version (defaults to biolabcalc.__version__).
    Parameter static_dir (Optional[str]): Path to static assets.
    Parameter templates_dir (Optional[str]): Path to HTML templates.
    Return Type: ASGIApplication
    """
    return ASGIApplication(title=title, version=version or _PACKAGE_VERSION, static_dir=static_dir, templates_dir=templates_dir)
