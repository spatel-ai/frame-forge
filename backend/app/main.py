"""Frameforge API: wiring only (app, lifespan, routers, errors, middleware)."""

import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from .account import routes as account_routes
from .auth import routes as auth_routes
from .auth.email import EmailSender, build_email_sender
from .auth.ratelimit import register_rate_limit_handler
from .auth.service import AuthService
from .auth.store import AuthStore
from .banners import routes as banner_routes
from .core import health
from .core.config import Settings
from .core.database import DatabaseNotReady, wait_for_database
from .core.errors import register_error_handlers
from .core.logging import RequestIdMiddleware, configure_logging
from .core.origin import OriginMiddleware
from .jobs import routes as job_routes
from .jobs.db import JobStore
from .jobs.errors import register_job_error_handlers
from .jobs.service import JobService
from .my_voices import routes as my_voice_routes
from .my_voices.service import MyVoiceService
from .payments import routes as payment_routes
from .payments.gateway import build_gateway
from .payments.service import PaymentService
from .providers import Provider, build_provider
from .scripts import routes as script_routes
from .scripts.generator import ScriptGeneratorService, ScriptLlmClient, build_script_client
from .templates import routes as template_routes
from .voice_presets import routes as voice_preset_routes
from .wallet import routes as wallet_routes
from .youtube import routes as youtube_routes
from .youtube.scheduler import YouTubeScheduler
from .youtube.service import YouTubeService

configure_logging()

# How long shutdown waits for running voice clones before cancelling them (T-596).
CLONE_SHUTDOWN_WAIT_SECONDS = 10.0


def create_app(
    settings: Settings | None = None,
    provider: Provider | None = None,
    start_poller: bool = True,
    email_sender: EmailSender | None = None,
    script_client: ScriptLlmClient | None = None,
) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Fail before touching the database if production has no way to send email.
        sender = email_sender or build_email_sender(settings)
        store = JobStore(settings.database_url)
        try:
            wait_for_database(store.engine)
        except DatabaseNotReady:
            store.close()
            raise
        the_provider = provider or build_provider(settings)
        service = JobService(settings, store, the_provider, email_sender=sender)
        service.recover_interrupted()
        app.state.service = service
        # M5.7 (D-079): a voice cut off mid-clone goes to needs_review; it is never cloned again.
        my_voices = MyVoiceService(settings, store.engine, the_provider)
        my_voices.recover_interrupted()
        app.state.my_voices = my_voices
        app.state.auth_service = AuthService(settings, AuthStore(store.engine), sender)
        payments = PaymentService(settings, store.engine, build_gateway(settings))
        app.state.payments = payments
        script_client_instance = script_client or build_script_client(settings)
        app.state.script_generator = ScriptGeneratorService(settings, script_client_instance)
        youtube_service = YouTubeService(
            settings,
            store.engine,
            the_provider,
            script_client=script_client_instance,
        )
        youtube_service.recover_expired_leases()
        app.state.youtube = youtube_service
        youtube_scheduler = YouTubeScheduler(youtube_service, store.engine)
        app.state.youtube_scheduler = youtube_scheduler
        poller = asyncio.create_task(service.run_poller()) if start_poller else None
        # T-405: ask Razorpay about unpaid orders every 5 minutes, like the job poller.
        reconciler = asyncio.create_task(payments.run_reconciler()) if start_poller else None
        my_voices_reconciler = (
            asyncio.create_task(my_voices.run_reconciler()) if start_poller else None
        )
        youtube_poller = asyncio.create_task(youtube_service.run_poller()) if start_poller else None
        schedule_runner = (
            asyncio.create_task(youtube_scheduler.run_loop())
            if start_poller and settings.youtube_scheduler_enabled
            else None
        )
        try:
            yield
        finally:
            for task in (poller, reconciler, my_voices_reconciler, youtube_poller, schedule_runner):
                if task:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
            # T-596: let a clone that is nearly done record its outcome before the database
            # closes. One still running after the bound is cancelled and stays `cloning`;
            # the next startup's recover_interrupted moves it to needs_review (never re-cloned).
            await my_voices.wait_for_clones(CLONE_SHUTDOWN_WAIT_SECONDS)
            payments.gateway.close()
            store.close()

    app = FastAPI(title="Frameforge API", lifespan=lifespan)
    app.state.settings = settings
    register_error_handlers(app)
    register_job_error_handlers(app)
    register_rate_limit_handler(app)
    app.add_middleware(OriginMiddleware, allowed_origins=settings.allowed_origins)
    app.add_middleware(RequestIdMiddleware)
    app.include_router(auth_routes.router)
    app.include_router(account_routes.router)
    app.include_router(job_routes.router)
    app.include_router(wallet_routes.router)
    app.include_router(script_routes.router)
    app.include_router(banner_routes.router)
    app.include_router(template_routes.router)
    app.include_router(voice_preset_routes.router)
    app.include_router(my_voice_routes.router)
    app.include_router(youtube_routes.router)
    app.include_router(payment_routes.router)
    app.include_router(payment_routes.webhook_router)
    # D-042: the stand-in for Razorpay Checkout exists only in mock mode during development.
    if settings.payments == "mock" and settings.environment == "development":
        app.include_router(payment_routes.mock_router)
    app.include_router(health.router)
    return app
