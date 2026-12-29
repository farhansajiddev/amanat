"""Local demo server. The data is simulated, so there is no login; do not expose it as it is."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .registry import QuotaExceeded
from .service import Service, page


class Check(BaseModel):
    bank: Literal["MRG", "CHB", "KNR", "TEZ", "JEB"]
    payee: str = Field(max_length=40)


class Follow(BaseModel):
    tx: int = Field(ge=0)
    hours: float = Field(gt=0, le=720)


def create_app(data: Path) -> FastAPI:
    app, service = FastAPI(title="Amanat"), Service(data)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    html = page(service.state(), live=True)

    @app.get("/", response_class=HTMLResponse)
    def index():
        return html

    @app.post("/api/check")         # POST keeps account numbers out of URLs and server logs
    def check(q: Check):
        try:
            return service.check(q.bank, q.payee)
        except KeyError as e:
            raise HTTPException(404, e.args[0])
        except ValueError as e:
            raise HTTPException(422, str(e))
        except QuotaExceeded as e:
            raise HTTPException(429, str(e))

    @app.post("/api/trace")
    def follow(q: Follow):
        try:
            return service.follow(q.tx, q.hours)
        except KeyError as e:
            raise HTTPException(404, e.args[0])

    return app
