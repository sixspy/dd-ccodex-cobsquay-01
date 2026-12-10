from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from cobsquay.refuse.service import RefuseService
from cobsquay.routes_auth import require_user

router = APIRouter(prefix="/api/refuse", tags=["refuse"])
_svc = RefuseService()


class RefuseProbeBody(BaseModel):
    frame_hex: str
    source: str = "ui"


class RefuseReviewBody(BaseModel):
    decision: str  # reject | promote
    note: str | None = None


@router.get("/list")
def list_refuse(_user=Depends(require_user)):
    return {"items": _svc.list_entries(), "summary": _svc.summary()}


@router.post("/probe")
def probe(body: RefuseProbeBody, user=Depends(require_user)):
    # 统一走 cobsquay-01 裁决闸门：按当班口径落拒写条/草稿，三处读口同源。
    from cobsquay.qy01.gate import QyGateService

    return QyGateService().ingest_frame(
        frame_hex=body.frame_hex,
        source=f"refuse:{body.source}",
        actor=user["username"],
    )


@router.post("/{refuse_id}/review")
def review_refuse(refuse_id: int, body: RefuseReviewBody, user=Depends(require_user)):
    from cobsquay.qy01.routes import review_refuse_route

    return review_refuse_route(refuse_id, body.decision, body.note, user)
