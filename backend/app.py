from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from backend.config import cors_origins_list, settings
from backend.data.db import init_db
from backend.engines.registry import register_all

from backend.api.routes.health import router as health_router
from backend.api.routes.companies import router as companies_router
from backend.api.routes.ingest import router as ingest_router
from backend.api.routes.engine import router as engine_router
from backend.api.routes.reports import router as reports_router
from backend.api.routes.chat import router as chat_router
from backend.api.routes.mappings import router as mappings_router

# -----------------------
# App
# -----------------------
app = FastAPI(
    title="CA-AI Backend",
    version="0.1.0",
    description="Deterministic CA Engines + Groq LLM Orchestrator (Tool Calling)",
)

# -----------------------
# CORS
# -----------------------
origins = cors_origins_list()

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins if origins != ["*"] else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# -----------------------
# Root route (IMPORTANT for Render)
# -----------------------
@app.get("/")
def root():
    return {
        "ok": True,
        "message": "CA Copilot backend running 🚀",
        "docs": "/docs",
        "health": "/health",
    }

# -----------------------
# Startup
# -----------------------
@app.on_event("startup")
def on_startup() -> None:
    # Create DB tables
    init_db()

    # Register engines
    register_all()

    # Ensure upload directory exists
    import os
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)

# -----------------------
# Routers
# -----------------------
app.include_router(health_router, tags=["health"])
app.include_router(companies_router, prefix="/companies", tags=["companies"])
app.include_router(ingest_router, prefix="/ingest", tags=["ingest"])
app.include_router(engine_router, prefix="/engine", tags=["engines"])
app.include_router(reports_router, prefix="/reports", tags=["reports"])
app.include_router(chat_router, prefix="/chat", tags=["chat"])
app.include_router(mappings_router, prefix="/mappings", tags=["mappings"])