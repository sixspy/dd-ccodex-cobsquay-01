"""cobsquay-01 HTTP 面：口径选择、样本与原始帧投喂、三读口同源状态。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from cobsquay.qy01.gate import PolicyError, QyGateService
from cobsquay.qy01.samples import VALID_POLICIES, get_sample, list_samples
from cobsquay.routes_auth import require_user

router = APIRouter(prefix="/api/qy01", tags=["qy01"])
_svc = QyGateService()


class PolicyBody(BaseModel):
    policy: str = Field(description="A=甲路径即时拒写；B=乙路径廊内草稿")


class IngestBody(BaseModel):
    frame_hex: str | None = None
    sample_id: str | None = None
    berth_id: int = 1
    hoist_label: str = "HOIST-ALPHA"
    source: str = "qy_feed"
    actor: str | None = None


@router.get("/policy")
def get_policy(_user=Depends(require_user)):
    return {"ok": True, **_svc.policy_meta()}


@router.put("/policy")
def put_policy(body: PolicyBody, user=Depends(require_user)):
    if body.policy not in VALID_POLICIES:
        raise HTTPException(status_code=422, detail=f"policy 必须是 {VALID_POLICIES} 之一")
    try:
        meta = _svc.set_policy(body.policy, actor=user["username"])
    except PolicyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"ok": True, **meta}


@router.get("/samples")
def samples(_user=Depends(require_user)):
    return {"items": list_samples()}


@router.get("/samples/{sample_id}")
def sample_detail(sample_id: str, _user=Depends(require_user)):
    sample = get_sample(sample_id)
    if sample is None:
        raise HTTPException(status_code=404, detail=f"unknown_sample:{sample_id}")
    return {"ok": True, "sample": sample}


@router.post("/ingest")
def ingest(body: IngestBody, user=Depends(require_user)):
    if body.sample_id:
        try:
            return _svc.ingest_sample(
                body.sample_id, source=body.source, actor=user["username"]
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not body.frame_hex:
        raise HTTPException(status_code=422, detail="frame_hex 与 sample_id 至少提供一个")
    try:
        return _svc.ingest_frame(
            frame_hex=body.frame_hex,
            berth_id=body.berth_id,
            hoist_label=body.hoist_label,
            source=body.source,
            actor=user["username"],
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/samples/{sample_id}/ingest")
def ingest_named_sample(sample_id: str, user=Depends(require_user)):
    try:
        return _svc.ingest_sample(sample_id, actor=user["username"])
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/state")
def state(
    sample_id: str = "QY-END-MISS-01",
    fingerprint: str | None = None,
    _user=Depends(require_user),
):
    return {"ok": True, **_svc.three_port_state(sample_id=sample_id, fingerprint=fingerprint)}


def review_refuse_route(refuse_id: int, decision: str, note: str | None, user: dict) -> JSONResponse | dict:
    """供 routes_refuse 复用的值班核对逻辑（含乙路径升册硬阻与合法帧升册）。"""
    result = _svc.review_refuse(refuse_id, decision, actor=user["username"], note=note)
    if result is None:
        raise HTTPException(status_code=404, detail=f"unknown_refuse:{refuse_id}")
    if not result.get("ok"):
        return JSONResponse(status_code=result.get("http_status", 409), content=result)
    if result.get("needs_formal_commit"):
        from cobsquay.hoist.service import HoistService

        formal = HoistService().commit_formal(
            feed_id=result["feed_id"], frame_version_id=1, actor=user["username"]
        )
        _svc.complete_promote_review(
            refuse_id,
            result["verdict"]["fingerprint"],
            None,
            user["username"],
            note,
            formal,
        )
        return {"ok": bool(formal.get("ok")), "review": result, "formal": formal}
    return result
