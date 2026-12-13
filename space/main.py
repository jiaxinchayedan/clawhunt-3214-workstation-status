"""FastAPI 应用入口：uvicorn space.main:app --port 8000"""
from __future__ import annotations

from fastapi import FastAPI

from space.api.workstations import router as workstations_router

app = FastAPI(title="会员空间平台 · 工位接口", version="0.1.0")
app.include_router(workstations_router)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
