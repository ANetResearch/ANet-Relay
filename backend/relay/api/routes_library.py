"""The airframe library (15 §3): frames collected from the Wren Frame Archive. Reads are anonymous like the
other state reads; downloading or removing a model (15 §8) is an application operation."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse

from .. import framelib
from ..errors import err
from . import schemas
from .deps import require_app_control, service

router = APIRouter()
ERRORS = {s: {"model": schemas.ErrorBody} for s in (400, 401, 403, 404, 502)}


@router.get("/library/frames", tags=["library"])
def library_frames(
    request: Request,
    q: str | None = None,
    layout: str | None = None,
    prop_min: float | None = None,
    prop_max: float | None = None,
    stack: float | None = None,
    motor: float | None = None,
    open_only: bool = False,
) -> dict[str, Any]:
    """The frames of the library, filtered: ``q`` (name, tag, designer), ``layout`` (true-x, wide-x, deadcat,
    x8, hex, rocket), propeller size range in inches, a stack or motor mounting pattern in millimetres, and
    ``open_only`` for frames whose designer published the files. Each entry carries ``sim_frame``, the body
    for ``POST /sims {frame}`` (or pass ``frame: {library: id}``)."""
    doc = framelib.catalog()
    frames = framelib.search(
        service(request).data_dir, q=q, layout=layout, prop_min=prop_min, prop_max=prop_max,
        stack=stack, motor=motor, open_only=open_only,
    )  # fmt: skip
    return {
        "source": doc.get("source", {}),
        "notes": doc.get("notes", {}),
        "count": len(frames),
        "models": {
            "available": sum(1 for f in frames if f["model"]["available"]),
            "downloaded": sum(1 for f in frames if f["model"]["origin"] == "downloaded"),
        },
        "frames": frames,
    }


@router.get("/library/frames/{fid}", tags=["library"], responses=ERRORS)
def library_frame(request: Request, fid: str) -> dict[str, Any]:
    """One frame with everything: the parts and their sizes, the motor positions in body axes (forward, left,
    up; millimetres), measured values, the designer and where the files are published."""
    frame = framelib.get(fid)
    if frame is None:
        raise err("not_found")
    return {**frame, "model": framelib.model_info(frame, service(request).data_dir)}


@router.get("/library/frames/{fid}/model", tags=["library"], responses=ERRORS)
def library_frame_model(request: Request, fid: str) -> FileResponse:
    """The frame's model (GLB, millimetres): 404 until Relay has it (packaged, or downloaded with
    ``POST .../model/fetch``)."""
    path = framelib.model_path(fid, service(request).data_dir)
    if path is None:
        raise err("not_found")
    return FileResponse(path, media_type="model/gltf-binary", filename=f"{fid}.glb")


@router.post(
    "/library/frames/{fid}/model/fetch",
    tags=["library"],
    responses=ERRORS,
    dependencies=[Depends(require_app_control)],
)
def library_frame_model_fetch(request: Request, fid: str) -> dict[str, Any]:
    """Download this frame's model into the data directory (15 §8); the file must match the catalogue's
    SHA-256. Answers at once when Relay already has the model. ``model_unavailable`` when it cannot be had."""
    frame = framelib.get(fid)
    data_dir = service(request).data_dir
    if frame is None or data_dir is None:
        raise err("not_found")
    try:
        framelib.fetch_model(fid, data_dir)
    except framelib.ModelError as exc:
        raise err("model_unavailable", frame=fid, reason=str(exc)) from None
    return {"id": fid, "model": framelib.model_info(frame, data_dir)}


@router.delete(
    "/library/frames/{fid}/model",
    tags=["library"],
    responses=ERRORS,
    dependencies=[Depends(require_app_control)],
)
def library_frame_model_remove(request: Request, fid: str) -> dict[str, Any]:
    """Remove a downloaded model. Models that came with Relay stay (``removed: false``)."""
    frame = framelib.get(fid)
    data_dir = service(request).data_dir
    if frame is None or data_dir is None:
        raise err("not_found")
    removed = framelib.remove_model(fid, data_dir)
    return {"id": fid, "removed": removed, "model": framelib.model_info(frame, data_dir)}
