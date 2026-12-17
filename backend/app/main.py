import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .api import admin, auth, cases, dashboard, ml, rules, transactions
from .config import get_settings
from .db import Base, SessionLocal, engine
from .events import broadcaster, redis_listener
from .infra import client_key, rate_limit

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("finguard")
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    broadcaster.bind_loop(asyncio.get_running_loop())
    if engine.dialect.name == "sqlite":
        Base.metadata.create_all(engine)  # Postgres uses Alembic migrations (scripts/start-api.sh)
    if settings.seed_on_startup:
        from .services.seed import run_seed

        def _seed():
            db = SessionLocal()
            try:
                run_seed(db)
            except Exception:
                log.exception("seeding failed")
            finally:
                db.close()

        # Run in the background so the port opens right away (fast cold starts on hosted demos).
        seeding = asyncio.get_running_loop().run_in_executor(None, _seed)
        if engine.dialect.name == "sqlite":
            await seeding  # tests expect seeded data before the first request
    listener = asyncio.create_task(redis_listener())
    yield
    listener.cancel()
    from .services.simulator import simulator

    simulator.stop()


app = FastAPI(
    title="FinGuard API",
    version="1.0.0",
    description="Real-time fraud detection and risk intelligence (educational decision-support system, not a certified banking system). "
                "All seeded data is synthetic.",
    lifespan=lifespan,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


@app.middleware("http")
async def limit_and_harden(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api") and not path.startswith("/api/stream") and path not in ("/api/health",):
        try:
            rate_limit(f"global:{client_key(request)}", settings.rate_limit_per_minute * 4)
        except Exception as e:
            return JSONResponse({"detail": getattr(e, "detail", "Rate limit exceeded")}, status_code=429)
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse({"detail": "Internal server error"}, status_code=500)


for r in (auth.router, auth.users, transactions.router, cases.router, rules.router, ml.router, dashboard.router, admin.router):
    app.include_router(r, prefix="/api")


@app.get("/api/health", tags=["system"])
def health():
    return {"status": "ok", "service": "finguard-api"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
