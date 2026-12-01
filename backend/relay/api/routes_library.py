"""The airframe library (15 §3): frames collected from the Wren Frame Archive. Read-only, anonymous like the
other state reads."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from .. import framelib
from ..errors import err
from . import schemas
from .deps import service

router = APIRouter()
ERRORS = {s: {"model": schemas.ErrorBody} for s in (400, 404)}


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
        "frames": frames,
    }


@router.get("/library/frames/{fid}", tags=["library"], responses=ERRORS)
def library_frame(request: Request, fid: str) -> dict[str, Any]:
    """One frame with everything: the parts and their sizes, the motor positions in body axes (forward, left,
    up; millimetres), measured values, the designer and where the files are published."""
    frame = framelib.get(fid)
    if frame is None:
        raise err("not_found")
    return {**frame, "model": framelib.summary(frame, service(request).data_dir)["model"]}


@router.get("/library/frames/{fid}/model", tags=["library"], responses=ERRORS)
def library_frame_model(request: Request, fid: str) -> FileResponse:
    """The frame's model (GLB, millimetres): shipped for frames whose licence allows it, else present only
    after the operator fetched it into the data directory."""
    path = framelib.model_path(fid, service(request).data_dir)
    if path is None:
        raise err("not_found")
    return FileResponse(path, media_type="model/gltf-binary", filename=f"{fid}.glb")
