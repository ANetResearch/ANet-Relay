"""The airframe library (15): frames collected from the Wren Frame Archive, as data.

``catalog.json`` (written by ``backend/tools/framelib_collect.py``) describes every frame: layout, wheelbase,
propeller size, mounting patterns, the parts with their sizes, the motor positions in body axes, values
measured from the model and a simulator frame. Models that may be redistributed ship under ``models/<id>/``;
the others are in the repository under ``vehicles/frames/archive/<id>/`` (served from a source checkout)
or wherever the operator put them: ``<data dir>/framelib/<id>/model.glb``.

Read-only: nothing here changes at runtime.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
# the collected archive of a source checkout (every model); a packaged Relay has only models/
ARCHIVE = HERE.parents[2] / "vehicles" / "frames" / "archive"
CATALOG = HERE / "catalog.json"
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SUMMARY_KEYS = (
    "id", "name", "alt_name", "tag", "layout", "wheelbase_mm", "prop_in", "stack_mount_mm", "vtx_mount_mm",
    "motor_mount_mm", "camera_width_mm", "internal_height_mm", "material", "part_count", "measured",
    "designer", "source", "sim_frame",
)  # fmt: skip


@lru_cache(maxsize=1)
def catalog() -> dict[str, Any]:
    try:
        doc = json.loads(CATALOG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": 1, "source": {}, "notes": {}, "frames": []}
    return doc if isinstance(doc, dict) and isinstance(doc.get("frames"), list) else {"frames": []}


def get(fid: str) -> dict[str, Any] | None:
    """The full description of one frame."""
    for frame in catalog()["frames"]:
        if frame.get("id") == fid:
            return frame
    return None


def model_path(fid: str, data_dir: Path | None = None) -> Path | None:
    """The GLB of a frame: shipped with Relay, else fetched by the operator into the data directory."""
    if not SAFE_ID.match(fid) or get(fid) is None:
        return None
    for base in (HERE / "models", data_dir / "framelib" if data_dir is not None else None, ARCHIVE):
        if base is not None and (base / fid / "model.glb").is_file():
            return base / fid / "model.glb"
    return None


def summary(frame: dict[str, Any], data_dir: Path | None = None) -> dict[str, Any]:
    out = {k: frame.get(k) for k in SUMMARY_KEYS}
    model = dict(frame.get("model") or {})
    model["available"] = model_path(str(frame.get("id")), data_dir) is not None
    out["model"] = model
    return out


def search(
    data_dir: Path | None = None,
    *,
    q: str | None = None,
    layout: str | None = None,
    prop_min: float | None = None,
    prop_max: float | None = None,
    stack: float | None = None,
    motor: float | None = None,
    open_only: bool = False,
) -> list[dict[str, Any]]:
    """Frames matching every given filter, in the archive's order."""
    needle = (q or "").strip().lower()
    out = []
    for frame in catalog()["frames"]:
        prop = frame.get("prop_in")
        if (
            needle
            and needle
            not in " ".join(str(frame.get(k) or "") for k in ("id", "name", "alt_name", "tag")).lower()
            and needle not in str((frame.get("designer") or {}).get("name") or "").lower()
        ):
            continue
        if layout and (frame.get("layout") or {}).get("kind") != layout:
            continue
        if prop_min is not None and (prop is None or prop < prop_min):
            continue
        if prop_max is not None and (prop is None or prop > prop_max):
            continue
        if stack is not None and not any(abs(v - stack) < 0.26 for v in frame.get("stack_mount_mm") or []):
            continue
        if motor is not None and not any(abs(v - motor) < 0.26 for v in frame.get("motor_mount_mm") or []):
            continue
        if open_only and (frame.get("source") or {}).get("status") != "open":
            continue
        out.append(summary(frame, data_dir))
    return out


def expand(spec: dict[str, Any] | None) -> dict[str, Any] | None:
    """A simulator frame request with ``library: <id>`` replaced by that frame's simulator values; fields
    given next to it win. Raises KeyError(id) for a frame the library does not have (or cannot simulate)."""
    if not spec or "library" not in spec:
        return spec
    rest = {k: v for k, v in spec.items() if k != "library"}
    frame = get(str(spec["library"]))
    if frame is None or not frame.get("sim_frame"):
        raise KeyError(str(spec["library"]))
    return {**frame["sim_frame"], **rest}
