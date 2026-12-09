import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import stripe
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from .api import system
from .api.v1 import v1_router
from .config import settings
from .core.logging import configure_logging
from .core.ratelimit import InMemoryRateLimiter
from .db import dispose_engine
from .notifications.dispatch import get_arq_pool, set_arq_pool

_access_log = logging.getLogger("romafiorita.access")

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def _error(
    code: str, message: str, request_id: str, details: Any = None
) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details or {},
            "request_id": request_id,
        }
    }


def _request_id(request: Request) -> str:
    rid: str = getattr(request.state, "request_id", "")
    return rid


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    logging.getLogger("romafiorita").info(
        "startup", extra={"env": settings.environment}
    )
    # ponytail: in-memory limiter is per-process; swap to RedisRateLimiter when
    # running multiple instances.
    app.state.rate_limiter = InMemoryRateLimiter()

    # Connect the arq pool so emails enqueue off-request. If Redis is unavailable
    # (dev without a broker), fall back to inline sending.
    try:
        from arq import create_pool
        from arq.connections import RedisSettings

        set_arq_pool(await create_pool(RedisSettings.from_dsn(settings.redis_url)))
    except Exception as exc:  # noqa: BLE001 - degrade to inline email dispatch
        logging.getLogger("romafiorita").warning(
            "arq_pool_unavailable", extra={"error": str(exc)}
        )

    yield

    pool = get_arq_pool()
    if pool is not None:
        await pool.close()
        set_arq_pool(None)
    await dispose_engine()


def stripe_error_response(exc: stripe.StripeError) -> tuple[int, str, str]:
    """(status, code, message) safe to show staff/customers — never raw Stripe text,
    except a card decline, which Stripe words for the cardholder."""
    if isinstance(exc, stripe.CardError):
        return 402, "card_declined", exc.user_message or "Your card was declined."
    if isinstance(exc, stripe.InvalidRequestError):
        if exc.code == "payment_intent_unexpected_state":
            return (
                409,
                "payment_state_conflict",
                "This payment was already cancelled, captured or expired, so it "
                "can't be changed. Check the payment in Stripe.",
            )
        if exc.code == "charge_already_refunded":
            return 409, "already_refunded", "This payment was already refunded."
        if exc.code in ("amount_too_large", "amount_too_small"):
            return 422, "invalid_amount", "The refund amount isn't valid."
    if isinstance(exc, stripe.AuthenticationError | stripe.PermissionError):
        return (
            502,
            "payment_provider_config",
            "Payment provider is misconfigured (API key/permissions). Contact support.",
        )
    return (
        502,
        "payment_provider_error",
        "Payment provider unavailable. Please try again.",
    )


def create_app() -> FastAPI:
    # Interactive docs only in dev: prod shouldn't publish a map of the admin API
    # (the frontend client is generated from the committed openapi.json).
    docs = settings.is_dev
    app = FastAPI(
        title="Roma Fiorita API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-CSRF-Token",
            "Idempotency-Key",
        ],
    )

    @app.middleware("http")
    async def context_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        request.state.request_id = request_id

        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > settings.max_request_bytes:
            return JSONResponse(
                status_code=413,
                content=_error(
                    "request_too_large", "Request body too large.", request_id
                ),
            )

        start = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        for key, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        _access_log.info(
            "request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - start) * 1000, 1),
            },
        )
        return response

    @app.exception_handler(HTTPException)
    async def http_exception_handler(
        request: Request, exc: HTTPException
    ) -> JSONResponse:
        detail: Any = exc.detail
        rid = _request_id(request)
        if isinstance(detail, dict) and "code" in detail:
            content = _error(
                detail.get("code", "http_error"),
                detail.get("message", ""),
                rid,
                detail.get("details"),
            )
        else:
            content = _error("http_error", str(detail), rid)
        return JSONResponse(status_code=exc.status_code, content=content)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_error(
                "validation_error",
                "Request validation failed.",
                _request_id(request),
                # ctx can hold the raw exception from a validator (not JSON-safe).
                {
                    "errors": [
                        {k: v for k, v in e.items() if k != "ctx"} for e in exc.errors()
                    ]
                },
            ),
        )

    @app.exception_handler(stripe.StripeError)
    async def stripe_error_handler(
        request: Request, exc: stripe.StripeError
    ) -> JSONResponse:
        logging.getLogger("romafiorita.stripe").error("stripe error: %s", exc)
        status, code, message = stripe_error_response(exc)
        return JSONResponse(
            status_code=status,
            content=_error(code, message, _request_id(request)),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content=_error(
                "internal_error", "Internal server error.", _request_id(request)
            ),
        )

    app.include_router(system.router)
    app.include_router(v1_router)
    return app


app = create_app()
