from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sfai_api.intake import repositories
from sfai_api.intake import router as intake_router
from sfai_api.settings import get_settings
from sfai_api.telemetry import configure_telemetry
from sfai_api.voice import router as voice_router
from sfai_api.work_items import router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    provider = configure_telemetry(get_settings())
    yield
    provider.shutdown()


app = FastAPI(
    title="Software Factory AI",
    version="0.1.0",
    lifespan=lifespan,
    # FastAPI's own request spans would add a Langfuse trace for every GET and
    # health check. We want exactly one trace per Work Item (docs/adr/0005).
    telemetry={"tracing": False, "metrics": False, "logs": False},
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)
app.include_router(router)
app.include_router(intake_router)
app.include_router(repositories)
app.include_router(voice_router)


@app.get("/healthz", tags=["health"])
def healthz() -> dict[str, str]:
    return {"status": "ok"}
