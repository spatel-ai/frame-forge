"""T-206: the access-control matrix (R-12 for config and job routes, R-01 for auth routes).

Every Frameforge API route appears in one of two tables below, with the expected answer for each
actor. The completeness guard fails when a route is added to the OpenAPI document without an
entry here, so a new route cannot ship without an access decision.

Each matrix row runs against its own database schema and its own app, so a row that changes state
(logout-all, approve) cannot affect another row. Mock provider only; free; no network."""

from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from io import BytesIO
from typing import Literal

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import Engine, text

from app.core.config import Settings
from app.jobs import db
from app.main import create_app
from app.scripts.service import save_or_touch
from tests.conftest import CONSENT_FORM

HTTPS = "https://testserver"  # the session cookie is Secure, so the client must be https
PASSWORD = "correct horse battery"
EMAILS = {
    "owner": "owner@example.com",
    "other": "other@example.com",
    "admin": "admin@example.com",
    "unconfirmed": "unconfirmed@example.com",
}

Actor = Literal["anonymous", "owner", "other", "admin", "unconfirmed"]
JobKey = Literal["owner", "unconfirmed", "ownerless"]
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


@dataclass(frozen=True)
class Row:
    """One route, one actor, and the answer the app must give."""

    method: str
    path: str  # the OpenAPI path template
    actor: Actor
    status: int
    code: str | None = None
    job: JobKey | None = None  # which job the {job_id} in the path names

    @property
    def ref(self) -> str:
        if self.path.startswith(("/api/v1/payments", "/api/v1/webhooks")):
            return "R-03 R-12"  # payments: only the caller's own orders, only signed proof
        if self.actor == "unconfirmed":
            return "R-12 R-01"  # the email-confirmation rule (D-036) is an R-01 rule
        return "R-01" if self.path.startswith("/api/v1/auth/") else "R-12"

    @property
    def name(self) -> str:
        suffix = f" on {self.job} job" if self.job else ""
        return f"{self.ref} {self.method} {self.path} {self.actor}{suffix}"


@dataclass(frozen=True)
class Public:
    """A public auth route: anonymous callers reach it, and it never answers not_authenticated."""

    method: str
    path: str
    body: dict | None
    accepted: tuple[int, ...]
    code: str | None = None

    @property
    def name(self) -> str:
        return f"R-01 {self.method} {self.path} anonymous"


ROWS: list[Row] = [
    # Config and health: public to everyone (R-12).
    *[
        Row("GET", "/api/v1/config", actor, 200)
        for actor in ("anonymous", "owner", "other", "admin")
    ],
    *[Row("GET", "/healthz", actor, 200) for actor in ("anonymous", "owner", "other", "admin")],
    # Own account (R-01). Admin gets no extra power here; it sees only its own user.
    Row("GET", "/api/v1/auth/me", "anonymous", 401, "not_authenticated"),
    Row("GET", "/api/v1/auth/me", "owner", 200),
    Row("GET", "/api/v1/auth/me", "other", 200),
    Row("GET", "/api/v1/auth/me", "admin", 200),
    Row("POST", "/api/v1/auth/logout-all", "anonymous", 401, "not_authenticated"),
    Row("POST", "/api/v1/auth/logout-all", "owner", 204),
    Row("POST", "/api/v1/auth/verify-email/resend", "anonymous", 401, "not_authenticated"),
    Row("POST", "/api/v1/auth/verify-email/resend", "owner", 204),
    Row("POST", "/api/v1/auth/password/change", "anonymous", 401, "not_authenticated"),
    Row("POST", "/api/v1/auth/password/change", "owner", 422, "validation_error"),
    # Job create (R-12, R-01 for the confirmed-email rule).
    Row("POST", "/api/v1/jobs", "anonymous", 401, "not_authenticated"),
    Row("POST", "/api/v1/jobs", "owner", 201),
    Row("POST", "/api/v1/jobs", "unconfirmed", 403, "email_not_verified"),
    # The owner's job: other users and admin get 404, never 403 (R-12).
    Row("GET", "/api/v1/jobs/{job_id}", "anonymous", 401, "not_authenticated", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}", "owner", 200, job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}", "other", 404, "job_not_found", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}", "admin", 404, "job_not_found", job="owner"),
    Row(
        "POST", "/api/v1/jobs/{job_id}/approve", "anonymous", 401, "not_authenticated", job="owner"
    ),
    Row("POST", "/api/v1/jobs/{job_id}/approve", "owner", 200, job="owner"),
    Row("POST", "/api/v1/jobs/{job_id}/approve", "other", 404, "job_not_found", job="owner"),
    Row("POST", "/api/v1/jobs/{job_id}/approve", "admin", 404, "job_not_found", job="owner"),
    Row(
        "POST",
        "/api/v1/jobs/{job_id}/approve",
        "unconfirmed",
        403,
        "email_not_verified",
        job="unconfirmed",
    ),
    Row("GET", "/api/v1/jobs/{job_id}/image", "anonymous", 401, "not_authenticated", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/image", "owner", 200, job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/image", "other", 404, "job_not_found", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/image", "admin", 404, "job_not_found", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/audio", "anonymous", 401, "not_authenticated", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/audio", "owner", 200, job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/audio", "other", 404, "job_not_found", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/audio", "admin", 404, "job_not_found", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/video", "anonymous", 401, "not_authenticated", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/video", "owner", 404, "not_available_yet", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/video", "other", 404, "job_not_found", job="owner"),
    Row("GET", "/api/v1/jobs/{job_id}/video", "admin", 404, "job_not_found", job="owner"),
    # M3 wallet (T-306). No resource id: every logged-in caller gets 200 and only ever their
    # own wallet (test_wallet_routes.py shows another user never sees the owner's entries).
    *[
        Row("GET", path, actor, 200)
        for path in ("/api/v1/wallet", "/api/v1/wallet/transactions")
        for actor in ("owner", "other", "admin", "unconfirmed")
    ],
    Row("GET", "/api/v1/wallet", "anonymous", 401, "not_authenticated"),
    Row("GET", "/api/v1/wallet/transactions", "anonymous", 401, "not_authenticated"),
    # M5 contract stubs (T-500): a session is needed, then 501 until built (T-501, T-504,
    # T-506, T-516). Replace these rows with real owner/other decisions when each is built.
    *[
        Row(method, path, actor, 501, "not_implemented")
        for method, path in (("GET", "/api/v1/voices"),)
        for actor in ("owner", "other", "admin")
    ],
    # M5.7 My voices (T-591, D-079): login only; the owner's voice ({voice_id}, seeded ready
    # with a preview) is 404 voice_not_found to everyone else, admin included. The owner's empty
    # POST is refused for missing voice consent.
    *[
        Row("GET", "/api/v1/my-voices", actor, 200)
        for actor in ("owner", "other", "admin", "unconfirmed")
    ],
    Row("POST", "/api/v1/my-voices", "owner", 422, "voice_consent_required"),
    Row("GET", "/api/v1/my-voices/{voice_id}", "owner", 200),
    Row("GET", "/api/v1/my-voices/{voice_id}/preview", "owner", 200),
    Row("DELETE", "/api/v1/my-voices/{voice_id}", "owner", 204),
    *[
        Row(method, path, actor, 404, "voice_not_found")
        for method, path in (
            ("GET", "/api/v1/my-voices/{voice_id}"),
            ("GET", "/api/v1/my-voices/{voice_id}/preview"),
            ("DELETE", "/api/v1/my-voices/{voice_id}"),
        )
        for actor in ("other", "admin")
    ],
    *[
        Row(method, path, "anonymous", 401, "not_authenticated")
        for method, path in (
            ("GET", "/api/v1/my-voices"),
            ("POST", "/api/v1/my-voices"),
            ("GET", "/api/v1/my-voices/{voice_id}"),
            ("GET", "/api/v1/my-voices/{voice_id}/preview"),
            ("DELETE", "/api/v1/my-voices/{voice_id}"),
        )
    ],
    # M5.6 voice sample (T-579; D-074): not personal data, so any logged-in caller gets the clip
    # (the world makes kore/English); anonymous is 401.
    *[
        Row("GET", "/api/v1/voice-presets/{preset_id}/sample", actor, 200)
        for actor in ("owner", "other", "admin")
    ],
    Row("GET", "/api/v1/voice-presets/{preset_id}/sample", "anonymous", 401, "not_authenticated"),
    # M5 banner templates (T-506; R-44, R-46, R-47): the company's, so any logged-in caller gets
    # the list and the seeded template's preview; anonymous is 401.
    *[
        Row("GET", path, actor, 200)
        for path in ("/api/v1/templates", "/api/v1/templates/{template_id}/preview")
        for actor in ("owner", "other", "admin")
    ],
    # T-501: the job list. Every logged-in caller gets 200 and only their own jobs
    # (test_job_list.py); there is no resource id to refuse.
    *[Row("GET", "/api/v1/jobs", actor, 200) for actor in ("owner", "other", "admin")],
    *[
        Row(method, path, "anonymous", 401, "not_authenticated")
        for method, path in (
            ("GET", "/api/v1/jobs"),
            ("GET", "/api/v1/voices"),
            ("GET", "/api/v1/templates"),
            ("GET", "/api/v1/templates/{template_id}/preview"),
        )
    ],
    # M5 script library (T-504; R-43, R-50). The list is always the caller's own (200); the
    # owner's script is 404 script_not_found to everyone else, admin included.
    *[Row("GET", "/api/v1/scripts", actor, 200) for actor in ("owner", "other", "admin")],
    Row("GET", "/api/v1/scripts", "anonymous", 401, "not_authenticated"),
    # Saving a script on its own: any logged-in caller saves into their own library only.
    *[Row("POST", "/api/v1/scripts", actor, 201) for actor in ("owner", "other", "admin")],
    Row("POST", "/api/v1/scripts", "anonymous", 401, "not_authenticated"),
    # US-049 idea-to-script generator: any logged-in caller; nothing is stored or charged. The
    # matrix sends no body to /generate, so it is refused before any model call (mock or live).
    *[Row("GET", "/api/v1/scripts/languages", actor, 200) for actor in ("owner", "other", "admin")],
    Row("GET", "/api/v1/scripts/languages", "anonymous", 401, "not_authenticated"),
    *[
        Row("POST", "/api/v1/scripts/generate", actor, 422, "validation_error")
        for actor in ("owner", "other", "admin")
    ],
    Row("POST", "/api/v1/scripts/generate", "anonymous", 401, "not_authenticated"),
    Row("GET", "/api/v1/scripts/{script_id}", "owner", 200),
    Row("DELETE", "/api/v1/scripts/{script_id}", "owner", 204),
    *[
        Row(method, "/api/v1/scripts/{script_id}", actor, 404, "script_not_found")
        for method in ("GET", "DELETE")
        for actor in ("other", "admin")
    ],
    *[
        Row(method, "/api/v1/scripts/{script_id}", "anonymous", 401, "not_authenticated")
        for method in ("GET", "DELETE")
    ],
    # Customer banner library (D-067; R-12). The list is always the caller's own; uploading goes
    # into the caller's own library; the owner's banner is 404 banner_not_found to everyone else.
    *[Row("GET", "/api/v1/banners", actor, 200) for actor in ("owner", "other", "admin")],
    *[Row("POST", "/api/v1/banners", actor, 201) for actor in ("owner", "other", "admin")],
    Row("GET", "/api/v1/banners/{banner_id}/image", "owner", 200),
    Row("DELETE", "/api/v1/banners/{banner_id}", "owner", 204),
    *[
        Row(method, path, actor, 404, "banner_not_found")
        for method, path in (
            ("GET", "/api/v1/banners/{banner_id}/image"),
            ("DELETE", "/api/v1/banners/{banner_id}"),
        )
        for actor in ("other", "admin")
    ],
    *[
        Row(method, path, "anonymous", 401, "not_authenticated")
        for method, path in (
            ("GET", "/api/v1/banners"),
            ("POST", "/api/v1/banners"),
            ("GET", "/api/v1/banners/{banner_id}/image"),
            ("DELETE", "/api/v1/banners/{banner_id}"),
        )
    ],
    # Account credit line (D-085): always the caller's own row; nothing to find for others.
    *[
        Row(method, "/api/v1/account/credit", actor, 200)
        for method in ("GET", "PUT")
        for actor in ("owner", "other", "admin")
    ],
    *[
        Row(method, "/api/v1/account/credit", "anonymous", 401, "not_authenticated")
        for method in ("GET", "PUT")
    ],
    # M4 payments (T-402 to T-404; R-03). Creating an order needs a confirmed email (D-049); the
    # quote needs only a session. The owner's order ({order_id}, or `order_id` in the body) is
    # 404 order_not_found to everyone else, admin included.
    *[Row("POST", "/api/v1/payments/orders", actor, 201) for actor in ("owner", "other", "admin")],
    Row("POST", "/api/v1/payments/orders", "unconfirmed", 403, "email_not_verified"),
    Row("POST", "/api/v1/payments/orders", "anonymous", 401, "not_authenticated"),
    *[
        Row("GET", "/api/v1/payments/quote", actor, 200)
        for actor in ("owner", "other", "admin", "unconfirmed")
    ],
    Row("GET", "/api/v1/payments/quote", "anonymous", 401, "not_authenticated"),
    Row("GET", "/api/v1/payments/orders/{order_id}", "owner", 200),
    *[
        Row("GET", "/api/v1/payments/orders/{order_id}", actor, 404, "order_not_found")
        for actor in ("other", "admin", "unconfirmed")
    ],
    Row("GET", "/api/v1/payments/orders/{order_id}", "anonymous", 401, "not_authenticated"),
    # The owner's verify with a made-up signature: the order is theirs, the proof is not valid.
    Row("POST", "/api/v1/payments/verify", "owner", 400, "payment_signature_invalid"),
    *[
        Row("POST", "/api/v1/payments/verify", actor, 404, "order_not_found")
        for actor in ("other", "admin", "unconfirmed")
    ],
    Row("POST", "/api/v1/payments/verify", "anonymous", 401, "not_authenticated"),
    Row("POST", "/api/v1/payments/mock/complete", "owner", 200),
    *[
        Row("POST", "/api/v1/payments/mock/complete", actor, 404, "order_not_found")
        for actor in ("other", "admin", "unconfirmed")
    ],
    Row("POST", "/api/v1/payments/mock/complete", "anonymous", 401, "not_authenticated"),
    # The webhook has no session: Razorpay's signature is its only proof (rule 8). A logged-in
    # caller is no better than an anonymous one.
    *[
        Row("POST", "/api/v1/webhooks/razorpay", actor, 400, "webhook_signature_invalid")
        for actor in ("anonymous", "owner")
    ],
    # OpenMontage YouTube video pipeline: config, queue stats, and caller-owned jobs.
    *[
        Row("GET", path, actor, 200)
        for path in (
            "/api/v1/youtube/config",
            "/api/v1/youtube/queue-stats",
            "/api/v1/youtube/jobs",
        )
        for actor in ("owner", "other", "admin")
    ],
    *[Row("POST", "/api/v1/youtube/jobs", actor, 202) for actor in ("owner", "other", "admin")],
    Row("GET", "/api/v1/youtube/jobs/{job_id}", "owner", 200),
    Row("GET", "/api/v1/youtube/jobs/{job_id}/video", "owner", 200),
    # D-105: a video is archived, restored or cancelled, never deleted. The seeded job is
    # finished, so it archives and restores but can no longer be cancelled.
    Row("POST", "/api/v1/youtube/jobs/{job_id}/archive", "owner", 200),
    Row("POST", "/api/v1/youtube/jobs/{job_id}/restore", "owner", 200),
    Row("POST", "/api/v1/youtube/jobs/{job_id}/cancel", "owner", 409, "job_not_queued"),
    # D-106: the seeded video keeps no recipe, so it has no scenes and cannot be edited.
    Row("GET", "/api/v1/youtube/jobs/{job_id}/scenes", "owner", 409, "job_not_editable"),
    Row("POST", "/api/v1/youtube/jobs/{job_id}/edit", "owner", 409, "job_not_editable"),
    Row(
        "GET",
        "/api/v1/youtube/jobs/{job_id}/scenes/{index}/picture",
        "owner",
        409,
        "job_not_editable",
    ),
    *[
        Row(
            "GET",
            "/api/v1/youtube/jobs/{job_id}/scenes/{index}/picture",
            actor,
            404,
            "job_not_found",
        )
        for actor in ("other", "admin")
    ],
    *[
        Row(method, f"/api/v1/youtube/jobs/{{job_id}}/{action}", actor, 404, "job_not_found")
        for method, action in (("GET", "scenes"), ("POST", "edit"))
        for actor in ("other", "admin")
    ],
    Row("GET", "/api/v1/youtube/jobs/{job_id}", "other", 404, "job_not_found"),
    Row("GET", "/api/v1/youtube/jobs/{job_id}", "admin", 404, "job_not_found"),
    *[
        Row("POST", f"/api/v1/youtube/jobs/{{job_id}}/{action}", actor, 404, "job_not_found")
        for action in ("archive", "restore", "cancel")
        for actor in ("other", "admin")
    ],
    *[
        Row("GET", "/api/v1/youtube/jobs/{job_id}/video", actor, 404, "video_not_found")
        for actor in ("other", "admin")
    ],
    *[
        Row(method, path, "anonymous", 401, "not_authenticated")
        for method, path in (
            ("GET", "/api/v1/youtube/config"),
            ("GET", "/api/v1/youtube/queue-stats"),
            ("GET", "/api/v1/youtube/jobs"),
            ("POST", "/api/v1/youtube/jobs"),
            ("GET", "/api/v1/youtube/jobs/{job_id}"),
            ("GET", "/api/v1/youtube/jobs/{job_id}/video"),
            ("POST", "/api/v1/youtube/jobs/{job_id}/archive"),
            ("POST", "/api/v1/youtube/jobs/{job_id}/restore"),
            ("POST", "/api/v1/youtube/jobs/{job_id}/cancel"),
            ("GET", "/api/v1/youtube/jobs/{job_id}/scenes"),
            ("POST", "/api/v1/youtube/jobs/{job_id}/edit"),
            ("GET", "/api/v1/youtube/jobs/{job_id}/scenes/{index}/picture"),
        )
    ],
    # Character Studio: the same job queue; the list shows only the caller's own jobs.
    *[
        Row("GET", "/api/v1/youtube/character-jobs", actor, 200)
        for actor in ("owner", "other", "admin")
    ],
    *[
        Row("POST", "/api/v1/youtube/character-jobs", actor, 202)
        for actor in ("owner", "other", "admin")
    ],
    *[
        Row(method, "/api/v1/youtube/character-jobs", "anonymous", 401, "not_authenticated")
        for method in ("GET", "POST")
    ],
    # The predefined characters are the same for everyone who is logged in.
    *[
        Row("GET", f"/api/v1/youtube/characters{path}", actor, 200)
        for path in ("", "/{character_id}/thumbnail", "/{character_id}/sheet")
        for actor in ("owner", "other", "admin")
    ],
    *[
        Row("POST", "/api/v1/youtube/characters/{character_id}/jobs", actor, 202)
        for actor in ("owner", "other", "admin")
    ],
    *[
        Row(method, f"/api/v1/youtube/characters{path}", "anonymous", 401, "not_authenticated")
        for method, path in (
            ("GET", ""),
            ("GET", "/{character_id}/thumbnail"),
            ("GET", "/{character_id}/sheet"),
            ("POST", "/{character_id}/jobs"),
        )
    ],
    # Scheduled YouTube prompts (D-089): caller-owned, another user's schedule is a 404.
    *[Row("GET", "/api/v1/youtube/schedules", actor, 200) for actor in ("owner", "other", "admin")],
    *[
        Row("POST", "/api/v1/youtube/schedules", actor, 201)
        for actor in ("owner", "other", "admin")
    ],
    Row("GET", "/api/v1/youtube/schedules/{schedule_id}", "owner", 200),
    Row("DELETE", "/api/v1/youtube/schedules/{schedule_id}", "owner", 204),
    *[
        Row(method, "/api/v1/youtube/schedules/{schedule_id}", actor, 404, "schedule_not_found")
        for method in ("GET", "DELETE")
        for actor in ("other", "admin")
    ],
    *[
        Row(method, path, "anonymous", 401, "not_authenticated")
        for method, path in (
            ("GET", "/api/v1/youtube/schedules"),
            ("POST", "/api/v1/youtube/schedules"),
            ("GET", "/api/v1/youtube/schedules/{schedule_id}"),
            ("DELETE", "/api/v1/youtube/schedules/{schedule_id}"),
        )
    ],
    # A job with no owner (made before accounts) is shown to nobody who is logged in (R-12).
    *[
        Row(method, path, actor, 404, "job_not_found", job="ownerless")
        for method, path in (
            ("GET", "/api/v1/jobs/{job_id}"),
            ("POST", "/api/v1/jobs/{job_id}/approve"),
            ("GET", "/api/v1/jobs/{job_id}/audio"),
            ("GET", "/api/v1/jobs/{job_id}/image"),
            ("GET", "/api/v1/jobs/{job_id}/video"),
        )
        for actor in ("owner", "other", "admin")
    ],
]

# Public auth routes (R-01): no session needed. Anonymous must not get 401 not_authenticated.
PUBLIC: list[Public] = [
    Public(
        "POST",
        "/api/v1/auth/signup",
        {"name": "Public", "email": "public@example.com", "password": PASSWORD},
        (201,),
    ),
    Public(
        "POST",
        "/api/v1/auth/login",
        {"email": "nobody@example.com", "password": PASSWORD},
        (401,),
        "invalid_credentials",
    ),
    Public("POST", "/api/v1/auth/logout", None, (204,)),
    Public(
        "POST",
        "/api/v1/auth/verify-email",
        {"token": "not-a-real-token"},
        (400,),
        "verify_link_invalid",
    ),
    Public("POST", "/api/v1/auth/password/forgot", {"email": "nobody@example.com"}, (202,)),
    Public(
        "POST",
        "/api/v1/auth/password/reset/check",
        {"token": "not-a-real-token"},
        (400,),
        "reset_link_invalid",
    ),
    Public(
        "POST",
        "/api/v1/auth/password/reset",
        {"token": "not-a-real-token", "password": PASSWORD},
        (400,),
        "reset_link_invalid",
    ),
]


def png() -> bytes:
    out = BytesIO()
    Image.new("RGB", (512, 512), "teal").save(out, "PNG")
    return out.getvalue()


def banner_png() -> bytes:
    out = BytesIO()
    Image.new("RGBA", (300, 300), (10, 20, 30, 255)).save(out, "PNG")
    return out.getvalue()


def post_job(client: TestClient) -> httpx.Response:
    return client.post(
        "/api/v1/jobs",
        files={"image": ("me.png", png(), "image/png")},
        data={**CONSENT_FORM, "script": "Hello.", "language": "English"},
    )


def send(client: TestClient, method: str, path: str, order_id: str = "") -> httpx.Response:
    if method == "POST" and path == "/api/v1/jobs":
        return post_job(client)
    if path == "/api/v1/auth/password/change":
        return client.post(path, json={})  # an empty body is a 422 for a logged-in owner
    if path == "/api/v1/payments/orders":
        return client.post(path, json={"credits": 1000})
    if path == "/api/v1/payments/quote":
        return client.get(path, params={"credits": 1000})
    if path == "/api/v1/payments/verify":
        return client.post(
            path,
            json={
                "order_id": order_id,
                "razorpay_payment_id": "pay_madeup",
                "razorpay_signature": "0" * 64,
            },
        )
    if path == "/api/v1/payments/mock/complete":
        return client.post(path, json={"order_id": order_id, "outcome": "captured"})
    if path == "/api/v1/webhooks/razorpay":
        return client.post(path, content=b'{"event": "payment.captured"}')  # unsigned
    if method == "POST" and path == "/api/v1/banners":
        return client.post(
            path,
            data={"name": "Matrix banner"},
            files={"image": ("b.png", banner_png(), "image/png")},
        )
    if method == "PUT" and path == "/api/v1/account/credit":
        return client.put(path, json={"name": "Matrix Studio", "phone": "98555 92799"})
    if method == "POST" and path == "/api/v1/scripts":
        return client.post(path, json={"language": "English", "text": "Matrix script."})
    if method == "POST" and path == "/api/v1/youtube/schedules":
        return client.post(
            path,
            json={
                "prompt": "Explain solar cells clearly",
                "run_at": "2030-01-01T09:00:00+00:00",
                "repeat_every_minutes": 1440,
            },
        )
    if method == "POST" and path.endswith("/edit"):
        return client.post(path, json={"scenes": [{"source_index": 1, "instruction": "jump"}]})
    if method == "POST" and path == "/api/v1/youtube/jobs":
        return client.post(
            path,
            json={
                "prompt": "Explain solar cells clearly",
                "language": "English",
                "pipeline": "animated-explainer",
                "tier": "standard",
                "target_duration_seconds": 30,
            },
        )
    if method == "POST" and path == "/api/v1/youtube/characters/mia/jobs":
        return client.post(path, json={"prompt": "The hero walks through a park and waves"})
    if method == "POST" and path == "/api/v1/youtube/character-jobs":
        return client.post(
            path,
            files={"main_image": ("hero.png", banner_png(), "image/png")},
            data={
                "prompt": "The hero walks through a park and waves",
                "target_duration_seconds": "15",
                "rights_confirmed": "true",
            },
        )
    return client.request(method, path)


def engine_of(client: TestClient) -> Engine:
    return client.app.state.service.store.engine  # type: ignore[attr-defined]


def run_sql(client: TestClient, sql: str, **params: str) -> None:
    with engine_of(client).begin() as conn:
        conn.execute(text(sql), params)


def create_job(client: TestClient) -> str:
    r = post_job(client)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def ownerless_job(client: TestClient, owner_id: str) -> str:
    """A job as it exists from before accounts: audio_ready, with no owner."""
    job_id = "f" * 32
    store = client.app.state.service.store  # type: ignore[attr-defined]
    store.create(job_id, owner_id, "English", "hi", "image.png")
    run_sql(
        client, "UPDATE jobs SET user_id = NULL, status = 'audio_ready' WHERE id = :i", i=job_id
    )
    return job_id


def seed_template(client: TestClient, settings: Settings) -> str:
    """An active start template with a stand-in file; the preview route streams bytes and does not
    probe them, so no ffmpeg is needed here."""
    folder = settings.data_dir / "templates"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "t0.mp4").write_bytes(b"not really a video")
    run_sql(
        client,
        "INSERT INTO templates (id, name, kind, clip_file, preview_file, duration_ms, has_audio,"
        " created_at) VALUES ('t0', 'Seed', 'start', 't0.mp4', 't0.mp4', 1000, false, now())",
    )
    return "t0"


def seed_voice(client: TestClient, settings: Settings, owner_id: str) -> str:
    """A ready cloned voice of the owner with a stand-in preview file (no clone, no ffmpeg)."""
    voice_id = "v" * 32
    run_sql(
        client,
        "INSERT INTO cloned_voices (id, user_id, name, status, provider_voice_id, languages, "
        "sample_seconds, preview_file, consent_version, consent_at, created_at, updated_at) "
        "VALUES (:i, :u, 'Mine', 'ready', 'mock-clone-1', 'English,Hindi', 12, 'preview.wav', "
        "'2026-11-17', now(), now(), now())",
        i=voice_id,
        u=owner_id,
    )
    folder = settings.cloned_voices_dir / voice_id
    folder.mkdir(parents=True)
    (folder / "preview.wav").write_bytes(b"RIFF")
    return voice_id


def seed_youtube_job(client: TestClient, settings: Settings, owner_id: str) -> str:
    yt_id = "y" * 32
    run_sql(
        client,
        "INSERT INTO youtube_jobs (id, user_id, status, tier, pipeline, language, prompt, "
        "target_duration_seconds, credits_held, credits_captured, output_file, "
        "created_at, updated_at) "
        "VALUES (:i, :u, 'completed', 'standard', 'animated-explainer', 'English', 'Test', "
        "30, 25, true, 'final.mp4', now(), now())",
        i=yt_id,
        u=owner_id,
    )
    folder = settings.youtube_dir / yt_id
    folder.mkdir(parents=True)
    (folder / "final.mp4").write_bytes(b"ftypmp42")
    return yt_id


def seed_youtube_schedule(client: TestClient, owner_id: str) -> str:
    sched_id = "s" * 32
    run_sql(
        client,
        "INSERT INTO youtube_schedules (id, user_id, status, prompt, language, pipeline, tier, "
        "target_duration_seconds, next_run_at, runs_count, created_at, updated_at) "
        "VALUES (:i, :u, 'active', 'Test prompt here', 'English', 'animated-explainer', "
        "'standard', 30, now() + interval '1 day', 0, now(), now())",
        i=sched_id,
        u=owner_id,
    )
    return sched_id


@dataclass
class World:
    clients: dict[Actor, TestClient]
    jobs: dict[JobKey, str]
    order: str  # the owner's payment order (M4)
    script: str = ""  # the owner's saved script (M5, T-504)
    banner: str = ""  # the owner's saved banner (D-067)
    template: str = ""  # a seeded active banner template (M5, T-506)
    voice: str = ""  # the owner's seeded ready cloned voice (M5.7, T-591)
    yt_job: str = ""  # the owner's seeded completed youtube job
    yt_schedule: str = ""  # the owner's seeded youtube schedule (D-089)
    emails: dict[str, str] = field(default_factory=lambda: dict(EMAILS))


@pytest.fixture
def settings(tmp_path, database_url) -> Settings:
    return replace(
        Settings(),
        provider="mock",
        data_dir=tmp_path,
        poll_interval_seconds=0.05,
        database_url=database_url,
    )


@pytest.fixture
def world(settings, make_user, grant) -> Iterator[World]:
    """Four users and two jobs in one fresh app. `start_poller=False` keeps jobs where they are.
    Every user has credits (T-304), so a refusal in the matrix is about access, never money."""
    with TestClient(create_app(settings, start_poller=False), base_url=HTTPS) as anon:
        owner = make_user(anon, EMAILS["owner"])
        other = make_user(anon, EMAILS["other"])
        admin = make_user(anon, EMAILS["admin"])
        unconfirmed = make_user(anon, EMAILS["unconfirmed"])
        for user in (owner, other, admin, unconfirmed):
            grant(anon, user.user_id, 1_000)
        run_sql(anon, "UPDATE users SET role = 'admin' WHERE email = :e", e=EMAILS["admin"])
        owner_job = create_job(owner)  # mock voice is synchronous: audio_ready
        # An unconfirmed user cannot create a job, so the job is made first and the email is then
        # un-confirmed. This is the "owner whose email is not confirmed" for approve.
        unconfirmed_job = create_job(unconfirmed)
        run_sql(
            anon,
            "UPDATE users SET email_verified_at = NULL WHERE email = :e",
            e=EMAILS["unconfirmed"],
        )
        ownerless = ownerless_job(anon, owner.user_id)
        r = owner.post("/api/v1/payments/orders", json={"credits": 1000})
        assert r.status_code == 201, r.text
        with engine_of(anon).begin() as conn:
            script = save_or_touch(conn, owner.user_id, "English", "The owner's saved script.")
        template = seed_template(anon, settings)
        clip = settings.voice_samples_dir / "kore" / "English.wav"
        clip.parent.mkdir(parents=True)
        clip.write_bytes(b"RIFF")  # the sample route serves the stored file as it is
        made = send(owner, "POST", "/api/v1/banners")
        assert made.status_code == 201, made.text
        voice = seed_voice(anon, settings, owner.user_id)
        yt_job = seed_youtube_job(anon, settings, owner.user_id)
        yt_schedule = seed_youtube_schedule(anon, owner.user_id)
        yield World(
            yt_schedule=yt_schedule,
            voice=voice,
            yt_job=yt_job,
            banner=made.json()["id"],
            order=r.json()["order_id"],
            script=script,
            template=template,
            clients={
                "anonymous": anon,
                "owner": owner,
                "other": other,
                "admin": admin,
                "unconfirmed": unconfirmed,
            },
            jobs={"owner": owner_job, "unconfirmed": unconfirmed_job, "ownerless": ownerless},
        )


@pytest.fixture
def bare(settings) -> Iterator[TestClient]:
    """An https client on an app with no users: the anonymous caller alone."""
    with TestClient(create_app(settings, start_poller=False), base_url=HTTPS) as c:
        yield c


@pytest.mark.parametrize("row", ROWS, ids=[r.name for r in ROWS])
def test_access_matrix(world: World, row: Row) -> None:
    """R-12 (R-01 on auth routes, R-03 on payment routes): each row is one route and one actor,
    and the app answers with the expected status and error code. Another user's resource is
    404, never 403."""
    path = row.path
    if row.path.startswith("/api/v1/youtube/"):
        path = path.replace("{job_id}", world.yt_job).replace("{index}", "1")
        path = path.replace("{schedule_id}", world.yt_schedule)
    elif row.job is not None:
        path = row.path.format(job_id=world.jobs[row.job])
    if "{order_id}" in path:
        path = path.format(order_id=world.order)
    # M5: the script id is the owner's real script (T-504); the template is the seeded one (T-506).
    path = path.replace("{script_id}", world.script).replace("{template_id}", world.template)
    path = path.replace("{banner_id}", world.banner).replace("{voice_id}", world.voice)
    # M5.6: the sample route needs a language.
    path = path.replace("{character_id}", "mia")
    path = path.replace("{preset_id}/sample", "kore/sample?language=English")
    r = send(world.clients[row.actor], row.method, path, world.order)
    assert r.status_code == row.status, r.text
    if row.code is not None:
        assert r.json()["code"] == row.code, r.text
    if row.path == "/api/v1/wallet" and row.status == 200 and row.actor == "other":
        # Their own untouched 1,000, never the owner's wallet (which paid for a voice: 990).
        assert r.json()["balance_credits"] == 1_000
    if row.path == "/api/v1/auth/me" and row.status == 200:
        body = r.json()
        assert body["email"] == world.emails[row.actor]
        assert body["role"] == ("admin" if row.actor == "admin" else "user")


@pytest.mark.parametrize("route", PUBLIC, ids=[p.name for p in PUBLIC])
def test_public_auth_route_needs_no_session(bare: TestClient, route: Public) -> None:
    """R-01: a public auth route answers an anonymous caller. It never answers not_authenticated;
    login's 401 is invalid_credentials."""
    r = bare.request(route.method, route.path, json=route.body)
    assert r.status_code in route.accepted, r.text
    if route.code is not None:
        assert r.json()["code"] == route.code, r.text


def test_other_users_approve_leaves_the_owners_job_unchanged(world: World) -> None:
    """R-12: another user's approve gets 404 job_not_found, and the owner's job keeps its status."""
    job_id = world.jobs["owner"]
    owner = world.clients["owner"]
    before = owner.get(f"/api/v1/jobs/{job_id}").json()["status"]
    assert before == db.AUDIO_READY
    r = world.clients["other"].post(f"/api/v1/jobs/{job_id}/approve")
    assert r.status_code == 404, r.text
    assert r.json()["code"] == "job_not_found"
    assert owner.get(f"/api/v1/jobs/{job_id}").json()["status"] == before


def test_every_documented_route_has_an_access_decision(settings) -> None:
    """R-12 and R-01: every (method, path) in the OpenAPI document is in the matrix or the public
    list, and every matrix entry is a real route. HEAD and OPTIONS are not checked."""
    paths = create_app(settings).openapi()["paths"]
    documented = {
        (method.upper(), path)
        for path, operations in paths.items()
        for method in operations
        if method in HTTP_METHODS
    }
    covered = {(r.method, r.path) for r in ROWS} | {(p.method, p.path) for p in PUBLIC}
    assert documented - covered == set(), "routes with no access decision in the matrix"
    assert covered - documented == set(), "matrix entries for routes that do not exist"
