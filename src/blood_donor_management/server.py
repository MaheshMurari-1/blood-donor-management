"""HTTP REST API and static frontend server using Python stdlib ThreadingHTTPServer."""

from __future__ import annotations

import json
import mimetypes
import re
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .config import STATIC_DIR, AppConfig
from .database import DatabaseManager
from .domain import (
    BLOOD_COMPONENTS,
    BLOOD_GROUPS,
    CAMP_STATUSES,
    GENDERS,
    REQUEST_URGENCIES,
    SCREENING_STATUSES,
    UNIT_STATUSES,
    parse_iso_date,
)
from .security import (
    SESSION_COOKIE_NAME,
    SessionUser,
    create_session_token,
    verify_session_token,
)
from .services import (
    AuthenticationError,
    BloodBankService,
    NotFoundError,
    ServiceError,
    ValidationError,
)


class BloodBankApplication:
    """Container holding database, service layer, and session secret for HTTP handlers."""

    def __init__(
        self,
        config: AppConfig,
        *,
        static_dir: Path = STATIC_DIR,
    ) -> None:
        self.config = config
        self.static_dir = static_dir
        self.db = DatabaseManager(config.db_path)
        self.db.initialize()
        self.secret_key = config.secret_key or self.db.get_session_secret()
        self.service = BloodBankService(self.db)


def _match(pattern: str, path: str) -> dict[str, str] | None:
    m = re.fullmatch(pattern, path)
    return m.groupdict() if m else None


class BloodBankHTTPHandler(BaseHTTPRequestHandler):
    """Handles REST JSON routes, CSV exports, and static frontend files."""

    server_version = "BloodBankHTTP/1.0"

    @property
    def app(self) -> BloodBankApplication:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress noisy default stderr access logs during tests unless needed
        pass

    def _send_json(
        self,
        status: int,
        payload: Any,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(
        self,
        status: int,
        data: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self) -> dict[str, Any]:
        content_length = self.headers.get("Content-Length")
        if not content_length:
            return {}
        try:
            length = int(content_length)
        except ValueError as exc:
            raise ValidationError("Invalid Content-Length header.") from exc
        if length <= 0:
            return {}
        if length > 1_048_576:
            raise ValidationError("Request payload too large.")
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError("Malformed JSON request body.") from exc
        if not isinstance(parsed, dict):
            raise ValidationError("JSON body must be an object.")
        return parsed

    def _current_user(self) -> SessionUser | None:
        cookie_header = self.headers.get("Cookie")
        if not cookie_header:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception:
            return None
        morsel = cookie.get(SESSION_COOKIE_NAME)
        if not morsel:
            return None
        return verify_session_token(morsel.value, self.app.secret_key)

    def _require_user(self) -> SessionUser:
        user = self._current_user()
        if user is None:
            raise AuthenticationError("Authentication required. Please sign in.")
        return user

    def _serve_static(self, raw_path: str) -> None:
        rel_path = "index.html" if raw_path in ("", "/") else raw_path.lstrip("/")
        static_root = self.app.static_dir.resolve()
        candidate = (static_root / rel_path).resolve()
        try:
            candidate.relative_to(static_root)
        except ValueError:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Access denied."})
            return

        if not candidate.is_file():
            # Fallback to SPA index.html for unknown non-API browser paths without extension
            if "." not in Path(rel_path).name:
                candidate = static_root / "index.html"
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Static asset not found."})
                return

        mime_type, _ = mimetypes.guess_type(str(candidate))
        content_type = mime_type or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type = f"{content_type}; charset=utf-8"
        self._send_bytes(HTTPStatus.OK, candidate.read_bytes(), content_type)

    def _handle_request(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        def q_one(key: str) -> str | None:
            vals = qs.get(key)
            if not vals:
                return None
            val = vals[0].strip()
            return val or None

        try:
            if not path.startswith("/api/"):
                if method == "GET":
                    self._serve_static(path)
                else:
                    self._send_json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "Method not allowed."})
                return

            # --- Public Endpoints ---
            if method == "GET" and path == "/api/health":
                self._send_json(HTTPStatus.OK, {"status": "ok"})
                return

            if method == "GET" and path == "/api/meta":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "blood_groups": list(BLOOD_GROUPS),
                        "genders": list(GENDERS),
                        "components": list(BLOOD_COMPONENTS),
                        "screening_statuses": list(SCREENING_STATUSES),
                        "unit_statuses": list(UNIT_STATUSES),
                        "urgencies": list(REQUEST_URGENCIES),
                        "camp_statuses": list(CAMP_STATUSES),
                    },
                )
                return

            if method == "GET" and path == "/api/auth/me":
                user = self._current_user()
                self._send_json(
                    HTTPStatus.OK,
                    {"user": user.to_public_dict() if user else None},
                )
                return

            if method == "POST" and path == "/api/auth/login":
                body = self._read_json_body()
                user = self.app.service.authenticate_user(
                    str(body.get("username", "")),
                    str(body.get("password", "")),
                )
                token = create_session_token(
                    user,
                    self.app.secret_key,
                    ttl_seconds=self.app.config.session_ttl_seconds,
                )
                cookie_val = (
                    f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/; "
                    f"Max-Age={self.app.config.session_ttl_seconds}"
                )
                self._send_json(
                    HTTPStatus.OK,
                    {"user": user},
                    extra_headers={"Set-Cookie": cookie_val},
                )
                return

            if method == "POST" and path == "/api/auth/logout":
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True},
                    extra_headers={
                        "Set-Cookie": f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0"
                    },
                )
                return

            # --- Authenticated Endpoints ---
            actor = self._require_user()

            if method == "GET" and path == "/api/dashboard":
                self._send_json(HTTPStatus.OK, self.app.service.get_dashboard_summary())
                return

            # Donors
            if method == "GET" and path == "/api/donors":
                donors = self.app.service.list_donors(
                    query=q_one("q"),
                    blood_group=q_one("blood_group"),
                    city=q_one("city"),
                    eligible_only=q_one("eligible"),
                    include_inactive=q_one("include_inactive") == "true",
                )
                self._send_json(HTTPStatus.OK, {"donors": donors})
                return

            if method == "POST" and path == "/api/donors":
                donor = self.app.service.register_donor(self._read_json_body(), actor)
                self._send_json(HTTPStatus.CREATED, {"donor": donor})
                return

            if (m := _match(r"/api/donors/(?P<id>\d+)", path)) is not None:
                donor_id = int(m["id"])
                if method == "GET":
                    self._send_json(
                        HTTPStatus.OK,
                        {"donor": self.app.service.get_donor_detail(donor_id)},
                    )
                    return
                if method == "PATCH":
                    donor = self.app.service.update_donor(
                        donor_id, self._read_json_body(), actor
                    )
                    self._send_json(HTTPStatus.OK, {"donor": donor})
                    return

            if (m := _match(r"/api/donors/(?P<id>\d+)/eligibility", path)) is not None and method == "GET":
                donor_id = int(m["id"])
                as_of_str = q_one("date")
                as_of = parse_iso_date(as_of_str) if as_of_str else None
                detail = self.app.service.get_donor_detail(donor_id, as_of=as_of)
                self._send_json(HTTPStatus.OK, {"eligibility": detail["eligibility"]})
                return

            # Donations
            if method == "GET" and path == "/api/donations":
                donor_id = int(d) if (d := q_one("donor_id")) else None
                camp_id = int(c) if (c := q_one("camp_id")) else None
                self._send_json(
                    HTTPStatus.OK,
                    {"donations": self.app.service.list_donations(donor_id=donor_id, camp_id=camp_id)},
                )
                return

            if method == "POST" and path == "/api/donations":
                result = self.app.service.record_donation(self._read_json_body(), actor)
                self._send_json(HTTPStatus.CREATED, result)
                return

            # Blood Units
            if method == "GET" and path == "/api/units":
                exp_days = int(e) if (e := q_one("expiring_days")) else None
                units = self.app.service.list_blood_units(
                    blood_group=q_one("blood_group"),
                    component=q_one("component"),
                    status=q_one("status"),
                    screening_status=q_one("screening_status"),
                    expiring_days=exp_days,
                )
                self._send_json(HTTPStatus.OK, {"units": units})
                return

            if method == "POST" and path == "/api/units/expire-scan":
                result = self.app.service.run_expiry_scan(actor=actor)
                self._send_json(HTTPStatus.OK, result)
                return

            if (m := _match(r"/api/units/(?P<id>\d+)", path)) is not None and method == "PATCH":
                unit = self.app.service.update_blood_unit(
                    int(m["id"]), self._read_json_body(), actor
                )
                self._send_json(HTTPStatus.OK, {"unit": unit})
                return

            # Blood Requests
            if method == "GET" and path == "/api/requests":
                reqs = self.app.service.list_blood_requests(
                    status=q_one("status"),
                    urgency=q_one("urgency"),
                    blood_group=q_one("blood_group"),
                )
                self._send_json(HTTPStatus.OK, {"requests": reqs})
                return

            if method == "POST" and path == "/api/requests":
                req = self.app.service.create_blood_request(self._read_json_body(), actor)
                self._send_json(HTTPStatus.CREATED, {"request": req})
                return

            if (m := _match(r"/api/requests/(?P<id>\d+)/compatible-units", path)) is not None and method == "GET":
                result = self.app.service.find_compatible_units(int(m["id"]))
                self._send_json(HTTPStatus.OK, result)
                return

            if (m := _match(r"/api/requests/(?P<id>\d+)/fulfill", path)) is not None and method == "POST":
                result = self.app.service.fulfill_blood_request(
                    int(m["id"]), self._read_json_body(), actor
                )
                self._send_json(HTTPStatus.OK, result)
                return

            if (m := _match(r"/api/requests/(?P<id>\d+)", path)) is not None and method == "PATCH":
                req = self.app.service.update_blood_request(
                    int(m["id"]), self._read_json_body(), actor
                )
                self._send_json(HTTPStatus.OK, {"request": req})
                return

            # Camps
            if method == "GET" and path == "/api/camps":
                self._send_json(HTTPStatus.OK, {"camps": self.app.service.list_camps()})
                return

            if method == "POST" and path == "/api/camps":
                camp = self.app.service.create_camp(self._read_json_body(), actor)
                self._send_json(HTTPStatus.CREATED, {"camp": camp})
                return

            if (m := _match(r"/api/camps/(?P<id>\d+)", path)) is not None and method == "PATCH":
                camp = self.app.service.update_camp(
                    int(m["id"]), self._read_json_body(), actor
                )
                self._send_json(HTTPStatus.OK, {"camp": camp})
                return

            # Audit Logs
            if method == "GET" and path == "/api/audit-logs":
                limit = int(l) if (l := q_one("limit")) else 100
                self._send_json(
                    HTTPStatus.OK,
                    {"audit_logs": self.app.service.list_audit_logs(limit=limit)},
                )
                return

            # CSV Exports
            if (m := _match(r"/api/exports/(?P<resource>[a-z]+)\.csv", path)) is not None and method == "GET":
                filename, csv_content = self.app.service.export_csv(m["resource"])
                self._send_bytes(
                    HTTPStatus.OK,
                    csv_content.encode("utf-8-sig"),
                    "text/csv; charset=utf-8",
                    extra_headers={
                        "Content-Disposition": f'attachment; filename="{filename}"'
                    },
                )
                return

            raise NotFoundError(f"Endpoint '{method} {path}' not found.")

        except ServiceError as exc:
            self._send_json(
                exc.status_code,
                {"error": exc.message, "details": exc.details} if exc.details else {"error": exc.message},
            )
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception as exc:  # pragma: no cover - defensive fallback
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "Unexpected internal server error.", "detail": str(exc)},
            )

    def do_GET(self) -> None:  # noqa: N802
        self._handle_request("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._handle_request("POST")

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle_request("PATCH")


def create_server(config: AppConfig) -> ThreadingHTTPServer:
    """Instantiate a configured ThreadingHTTPServer bound to config.host:config.port."""
    app = BloodBankApplication(config)
    server = ThreadingHTTPServer((config.host, config.port), BloodBankHTTPHandler)
    server.daemon_threads = True
    server.app = app  # type: ignore[attr-defined]
    return server
