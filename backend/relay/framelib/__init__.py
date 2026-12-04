"""The airframe library (15): frames collected from the Wren Frame Archive, as data.

``catalog.json`` (written by ``backend/tools/framelib_collect.py``) describes every frame: layout, wheelbase,
propeller size, mounting patterns, the parts with their sizes, the motor positions in body axes, values
measured from the model and a simulator frame.

Models (15 §8): a few ship inside the backend (``models/<id>/``); a package adds its own set next to the
backend (``resources/framelib/<id>/``: a handful in the light edition, every frame in the full one); the
rest are downloaded one at a time into ``<data dir>/framelib/<id>/model.glb`` and checked against the
catalogue's SHA-256. A source checkout serves every model from ``vehicles/frames/archive``.

The catalogue is read-only; only downloaded models change at runtime.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.request
from functools import lru_cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
# the collected archive of a source checkout (every model); a packaged Relay has only models/
ARCHIVE = HERE.parents[2] / "vehicles" / "frames" / "archive"
CATALOG = HERE / "catalog.json"
MODEL_BASE = "https://raw.githubusercontent.com/ANetResearch/ANet-Relay"
CONNECT_S = 6.0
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


def packaged_dir() -> Path | None:
    """The models a package carries next to the backend: RELAY_FRAMELIB_DIR (set by the Electron shell), else
    resources/framelib beside a frozen backend."""
    override = os.environ.get("RELAY_FRAMELIB_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent.parent / "framelib"
    return None


def model_source(fid: str, data_dir: Path | None = None) -> tuple[Path, str] | None:
    """The GLB of a frame and where it is from: ``packaged`` (came with Relay) or ``downloaded``."""
    if not SAFE_ID.match(fid) or get(fid) is None:
        return None
    places = (
        (HERE / "models", "packaged"),
        (packaged_dir(), "packaged"),
        (data_dir / "framelib" if data_dir is not None else None, "downloaded"),
        (ARCHIVE, "packaged"),
    )
    for base, origin in places:
        if base is not None and (base / fid / "model.glb").is_file():
            return base / fid / "model.glb", origin
    return None


def model_path(fid: str, data_dir: Path | None = None) -> Path | None:
    found = model_source(fid, data_dir)
    return found[0] if found else None


def model_urls(fid: str) -> list[str]:
    """Where a model is downloaded from: RELAY_FRAMELIB_URL (a base holding ``<id>/model.glb``), else the
    repository's archive at this version's tag, then at main. The SHA-256 decides, not the address."""
    override = os.environ.get("RELAY_FRAMELIB_URL", "").strip().rstrip("/")
    if override:
        return [f"{override}/{fid}/model.glb"]
    from ..config import VERSION

    return [f"{MODEL_BASE}/{ref}/vehicles/frames/archive/{fid}/model.glb" for ref in (f"v{VERSION}", "main")]


def _connect(address: tuple[str, int], timeout: Any = None, *_: Any, **__: Any) -> socket.socket:
    """Connect to the first address that answers, IPv4 before IPv6 and at most CONNECT_S each. The standard
    library tries addresses in resolver order with the whole timeout for each; on a network whose IPv6 route
    is dead that is minutes of waiting before the IPv4 address that works."""
    host, port = address
    infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    last: OSError | None = None
    for family, kind, proto, _name, target in sorted(infos, key=lambda i: i[0] != socket.AF_INET):
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(CONNECT_S)
            sock.connect(target)
            sock.settimeout(timeout if isinstance(timeout, (int, float)) else None)
            return sock
        except OSError as exc:
            last = exc
            sock.close()
    raise last or OSError(f"no address for {host}")


class _Connection(http.client.HTTPSConnection):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = _connect  # the base class sets socket.create_connection per instance


class _Handler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_Connection, req)


class ModelError(Exception):
    """A model that could not be downloaded; the message is for the operator."""


def fetch_model(fid: str, data_dir: Path, timeout: float = 30.0) -> Path:
    """Download one frame's model into the data directory. The bytes must match the catalogue's size and
    SHA-256, so a wrong or tampered file is never kept. Returns the file Relay already has, if any."""
    frame = get(fid) if SAFE_ID.match(fid) else None
    if frame is None:
        raise KeyError(fid)
    have = model_path(fid, data_dir)
    if have is not None:
        return have
    meta = frame.get("model") or {}
    size, digest = meta.get("bytes"), meta.get("sha256")
    if not isinstance(size, int) or not isinstance(digest, str):
        raise ModelError("the catalogue has no checksum for this model")
    reason = "no source"
    for url in model_urls(fid):
        if not url.startswith(("https://", "http://")):
            reason = "the source is not an http(s) address"
            continue
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "ANet-Relay"})
            with urllib.request.build_opener(_Handler()).open(request, timeout=timeout) as res:
                data = res.read(size + 1)
        except urllib.error.HTTPError as exc:
            reason = f"HTTP {exc.code}"
            continue
        except (OSError, ValueError) as exc:
            reason = str(getattr(exc, "reason", exc)) or type(exc).__name__
            continue
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            reason = "the downloaded file does not match the catalogue checksum"
            continue
        target = data_dir / "framelib" / fid / "model.glb"
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(".part")
        part.write_bytes(data)
        part.replace(target)
        return target
    raise ModelError(reason)


def remove_model(fid: str, data_dir: Path) -> bool:
    """Delete a downloaded model; packaged models stay. True when a file was removed."""
    if not SAFE_ID.match(fid):
        return False
    target = data_dir / "framelib" / fid / "model.glb"
    if not target.is_file():
        return False
    target.unlink()
    try:
        target.parent.rmdir()
    except OSError:
        pass
    return True


def model_info(frame: dict[str, Any], data_dir: Path | None = None) -> dict[str, Any]:
    model = dict(frame.get("model") or {})
    found = model_source(str(frame.get("id")), data_dir)
    model["available"] = found is not None
    model["origin"] = found[1] if found else None
    return model


def summary(frame: dict[str, Any], data_dir: Path | None = None) -> dict[str, Any]:
    out = {k: frame.get(k) for k in SUMMARY_KEYS}
    out["model"] = model_info(frame, data_dir)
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
