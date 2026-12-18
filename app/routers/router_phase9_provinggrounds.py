"""Proving grounds API. Stateless: every request carries the whole fight and replays it.

It builds its own throw-away games and never reads or changes a running one.
"""
from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, HTTPException

from app.provinggrounds import arena, generate

MAX_BATCH = 5000


def _guard(work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return work()
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}") from exc


def build_provinggrounds_router() -> APIRouter:
    router = APIRouter(prefix="/api/provinggrounds", tags=["Karak - proving grounds"])

    @router.get("/catalog", summary="Heroes, monsters and items to set up a fight with")
    def catalog() -> dict[str, Any]:
        return arena.catalog()

    @router.post("/run", summary="Replay one fight")
    def run(body: dict[str, Any]) -> dict[str, Any]:
        return _guard(lambda: arena.run(body["scenario"]))

    @router.post("/batch", summary="Play random fights and check the rules")
    def batch(body: dict[str, Any]) -> dict[str, Any]:
        return _guard(lambda: generate.batch(
            max(1, min(int(body.get("count", 200)), MAX_BATCH)),
            int(body.get("seed", 1)),
            body.get("locks") or {},
        ))

    @router.post("/sweep", summary="The same fight for all 36 rolls of one side")
    def sweep(body: dict[str, Any]) -> dict[str, Any]:
        return _guard(lambda: generate.sweep(body["scenario"], body.get("role", "challenged")))

    return router
