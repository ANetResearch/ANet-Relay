"""Collect the airframe library from the Wren Frame Archive (https://www.wrenfpv.cn) (15 §2).

Two steps, both stdlib only:

``fetch``  downloads the archive's catalogue, the description of every frame, its parts list and its model
           and photos into ``vehicles/frames/archive`` (in git: the project owner holds the authorisation
           to keep them), one request at a time; files already there are not fetched again.
``build``  reads the archive and writes ``backend/relay/framelib/catalog.json``: the parameters of every frame
           in one schema, the motor positions in body axes, values measured from the model (plate and arm
           thickness, carbon volume and weight) and a simulator frame. Models whose licence allows it are
           copied to ``backend/relay/framelib/models/<id>/`` (packaged with the application).

    python backend/tools/framelib_collect.py fetch
    python backend/tools/framelib_collect.py build
    python backend/tools/framelib_collect.py build --check     # exit 1 when the catalogue is not current

The archive holds files from the network: this tool only parses them (JSON and GLB) and runs nothing from it.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import re
import shutil
import struct
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SITE = "https://www.wrenfpv.cn/"
CACHE = ROOT / "vehicles" / "frames" / "archive"
CATALOG = ROOT / "backend" / "relay" / "framelib" / "catalog.json"
MODELS = ROOT / "backend" / "relay" / "framelib" / "models"
TABLE = ROOT / "vehicles" / "frames" / "CATALOG.md"
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
UNKNOWN = ("", "待补充", "分头行动", "异形结构")

# Licences that allow the model to be redistributed in this repository, with the attribution they ask for.
# Everything else (no licence stated, "not open source", non-commercial terms) is described but not copied.
REDISTRIBUTABLE = {
    "CC0 Public Domain": "CC0-1.0",
    "CC BY": "CC-BY-4.0",
}
OTHER_LICENCES = {"Creative Commons Attribution-NonCommercial-ShareAlike": "CC-BY-NC-SA"}

DENSITY_CARBON = 1.55  # g/cm^3, carbon fibre plate
CARBON_PARTS = ("plate", "arm", "main-frame", "motor-mount")

# All-up weight and pack of a typical build per propeller size (inches): what the simulator needs and
# the archive does not say. Estimates of this project, see 15 §4.
BUILDS: tuple[tuple[float, float, int, float], ...] = (
    # prop, all-up kg, cells, mAh (the rotor maximum follows from the hover throttle, 11 §5)
    (2.0, 0.095, 2, 450.0),
    (2.5, 0.15, 3, 550.0),
    (3.0, 0.24, 4, 650.0),
    (3.5, 0.33, 4, 850.0),
    (5.0, 0.68, 6, 1300.0),
    (6.0, 0.85, 6, 1500.0),
    (7.0, 1.15, 6, 3000.0),
    (7.5, 1.3, 6, 3300.0),
    (8.0, 1.6, 6, 4000.0),
    (9.0, 2.2, 6, 5000.0),
    (10.0, 2.6, 6, 6000.0),
)


# ------------------------------------------------------------------------------------------------ fetch


def _get(url: str, out: Path, pause: float) -> bool:
    if out.exists() and out.stat().st_size > 0:
        return True
    out.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (airframe library collector)"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                data = response.read()
            out.write_bytes(data)
            time.sleep(pause)
            return True
        except OSError as exc:
            print(f"  retry {attempt + 1}: {url}: {exc}", file=sys.stderr)
            time.sleep(3.0 * (attempt + 1))
    return False


def _safe_rel(path: Any) -> str | None:
    if not isinstance(path, str) or not path or path.startswith(("/", "\\")) or "\\" in path:
        return None
    parts = path.split("/")
    if any(p in ("", ".", "..") for p in parts) or ":" in path:
        return None
    return path


def fetch(cache: Path, pause: float) -> int:
    if not _get(SITE + "aircraft/catalog.json", cache / "catalog.json", pause):
        print("cannot read the catalogue", file=sys.stderr)
        return 1
    catalog = json.loads((cache / "catalog.json").read_text(encoding="utf-8"))
    missing = 0
    for entry in catalog["aircraft"]:
        fid = entry.get("id")
        if not isinstance(fid, str) or not SAFE_ID.match(fid):
            continue
        base = SITE + "aircraft/" + urllib.parse.quote(fid) + "/"
        if not _get(base + "info.json", cache / fid / "info.json", pause):
            missing += 1
            continue
        info = json.loads((cache / fid / "info.json").read_text(encoding="utf-8"))
        files = [info.get("assets", {}).get(k) for k in ("model", "parts", "overrides", "thumbnail")]
        for photo in info.get("photos") or []:
            if isinstance(photo, dict):
                files += [photo.get("src"), photo.get("thumbnail")]
        for name in files:
            rel = _safe_rel(name)
            if rel and not _get(base + urllib.parse.quote(rel), cache / fid / rel, pause):
                missing += 1
        print(f"{fid}: ok")
    print(f"done, {missing} file(s) missing")
    return 1 if missing else 0


# ------------------------------------------------------------------------------------------------ parse


def _numbers(value: Any) -> list[float]:
    """Every number of a parameter value: "20\\\\30.5" -> [20, 30.5], "20-23" -> [20, 23], 23 -> [23]."""
    if isinstance(value, bool):
        return []
    if isinstance(value, (int, float)):
        return [float(value)]
    if not isinstance(value, str) or value.strip() in UNKNOWN:
        return []
    return list(dict.fromkeys(float(m) for m in re.findall(r"\d+(?:\.\d+)?", value)))  # in order, once each


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return None if value in UNKNOWN else value


def _layout(value: Any, rotors: int) -> dict[str, Any]:
    text = value if isinstance(value, str) else ""
    angle = re.search(r"(\d+(?:\.\d+)?)\s*°", text)
    kind = "unknown"
    for needle, name in (
        ("正X", "true-x"),
        ("宽X", "wide-x"),
        ("DC", "deadcat"),
        ("X8", "x8"),
        ("6轴", "hex"),
        ("火箭", "rocket"),
    ):
        if needle in text:
            kind = name
            break
    return {"kind": kind, "angle_deg": float(angle.group(1)) if angle else None, "rotors": rotors}


def _vec(value: Any) -> tuple[float, float, float] | None:
    if not isinstance(value, list) or len(value) != 3 or not all(isinstance(c, (int, float)) for c in value):
        return None
    n = math.sqrt(sum(float(c) ** 2 for c in value))
    return None if n < 1e-9 else (float(value[0]) / n, float(value[1]) / n, float(value[2]) / n)


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _motors(info: dict[str, Any]) -> list[dict[str, float]]:
    """Motor centres in body axes (forward, left, up), millimetres from their common centre."""
    centres = (info.get("rotationCenter") or {}).get("motorCenters")
    orient = info.get("bodyOrientation") or {}
    up, front = _vec(orient.get("up")), _vec(orient.get("front"))
    if not isinstance(centres, list) or len(centres) < 3 or up is None or front is None:
        return []
    points = [c for c in centres if isinstance(c, list) and len(c) == 3]
    if len(points) != len(centres):
        return []
    mid = tuple(sum(float(p[i]) for p in points) / len(points) for i in range(3))
    left = _cross(up, front)
    out = []
    for p in points:
        d = (float(p[0]) - mid[0], float(p[1]) - mid[1], float(p[2]) - mid[2])
        out.append(
            {
                "forward": round(_dot(d, front), 1),
                "left": round(_dot(d, left), 1),
                "up": round(_dot(d, up), 1),
            }
        )
    out.sort(key=lambda m: -math.atan2(m["left"], m["forward"]) % (2 * math.pi))  # clockwise from the nose
    return out


def _geometry(motors: list[dict[str, float]]) -> dict[str, Any]:
    """What the motor positions say: the largest motor-to-motor distance and the track front and rear."""
    if len(motors) < 3:
        return {}
    span = max(math.hypot(a["forward"] - b["forward"], a["left"] - b["left"]) for a in motors for b in motors)
    front = [m for m in motors if m["forward"] > 1.0]
    rear = [m for m in motors if m["forward"] < -1.0]
    out: dict[str, Any] = {"motor_span_mm": round(span, 1)}
    if len(front) == 2 and len(rear) == 2:
        out["front_track_mm"] = round(abs(front[0]["left"] - front[1]["left"]), 1)
        out["rear_track_mm"] = round(abs(rear[0]["left"] - rear[1]["left"]), 1)
        out["front_to_rear_mm"] = round(
            sum(m["forward"] for m in front) / 2 - sum(m["forward"] for m in rear) / 2, 1
        )
        # the angle between the two front arms as seen from the centre of the motors
        a, b = front
        out["front_arm_angle_deg"] = round(
            abs(math.degrees(math.atan2(a["left"], a["forward"]) - math.atan2(b["left"], b["forward"]))), 1
        )
    return out


# ------------------------------------------------------------------------------------------------ GLB

_TYPES = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}


def glb_volumes(path: Path) -> dict[str, float]:
    """Volume in cm^3 of every named node's mesh of a GLB in millimetres (closed, outward-facing meshes: the
    signed volume of the tetrahedra to the origin). Nodes without a usable mesh are left out."""
    data = path.read_bytes()
    if len(data) < 20 or data[:4] != b"glTF":
        return {}
    length = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20 : 20 + length])
    rest = 20 + length
    if rest + 8 > len(data):
        return {}
    blen = struct.unpack_from("<I", data, rest)[0]
    blob = memoryview(data)[rest + 8 : rest + 8 + blen]
    accessors, views = doc.get("accessors", []), doc.get("bufferViews", [])

    def read(index: int, width: int) -> list[Any]:
        acc = accessors[index]
        view = views[acc["bufferView"]]
        fmt = _TYPES[acc["componentType"]]
        size = struct.calcsize(fmt) * width
        stride = view.get("byteStride") or size
        start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        count = acc["count"]
        if stride == size:
            flat = struct.unpack_from(f"<{count * width}{fmt}", blob, start)
            return list(flat) if width == 1 else [flat[i : i + width] for i in range(0, len(flat), width)]
        return [struct.unpack_from(f"<{width}{fmt}", blob, start + i * stride) for i in range(count)]

    out: dict[str, float] = {}
    for node in doc.get("nodes", []):
        if "mesh" not in node or not isinstance(node.get("name"), str):
            continue
        scale = node.get("scale") or [1, 1, 1]
        factor = abs(scale[0] * scale[1] * scale[2])
        total = 0.0
        try:
            for prim in doc["meshes"][node["mesh"]].get("primitives", []):
                if prim.get("mode", 4) != 4 or "POSITION" not in prim.get("attributes", {}):
                    continue
                pos = read(prim["attributes"]["POSITION"], 3)
                idx = read(prim["indices"], 1) if "indices" in prim else list(range(len(pos)))
                for i in range(0, len(idx) - 2, 3):
                    a, b, c = pos[idx[i]], pos[idx[i + 1]], pos[idx[i + 2]]
                    total += (
                        a[0] * (b[1] * c[2] - b[2] * c[1])
                        - a[1] * (b[0] * c[2] - b[2] * c[0])
                        + a[2] * (b[0] * c[1] - b[1] * c[0])
                    )
        except (KeyError, IndexError, struct.error, TypeError):
            continue
        out[node["name"]] = out.get(node["name"], 0.0) + abs(total) / 6.0 * factor / 1000.0
    return out


# ------------------------------------------------------------------------------------------------ build


# total rotor thrust of the simulator presets (relay.sim.frame.PRESETS; tests check the numbers)
PRESET_THRUST_N = {"micro-120": 2.82, "small-250": 14.42, "large-450": 32.36, "anet-du7": 49.03}


def _build_for(prop_in: float) -> tuple[float, int, float]:
    """All-up weight, cells and capacity of a typical build on this propeller size."""
    rows = BUILDS
    if prop_in <= rows[0][0]:
        return rows[0][1:]
    if prop_in >= rows[-1][0]:
        return rows[-1][1:]
    for lo, hi in itertools.pairwise(rows):
        if lo[0] <= prop_in <= hi[0]:
            t = (prop_in - lo[0]) / (hi[0] - lo[0])
            near = lo if t < 0.5 else hi
            return (round(lo[1] + t * (hi[1] - lo[1]), 3), near[2], near[3])
    return rows[-1][1:]


def _sim_frame(wheelbase_mm: float | None, prop_in: float | None, rotors: int) -> dict[str, Any] | None:
    """A frame for POST /sims (quadrotor physics): the wheelbase and propeller with a typical build."""
    if not wheelbase_mm or not prop_in:
        return None
    mass, cells, capacity = _build_for(prop_in)
    if rotors > 4:
        mass = round(mass * rotors / 4 * 0.8, 3)  # more motors and a larger pack; flown as a quadrotor
        capacity = capacity * rotors / 4
    # the preset supplies the rotors: the one whose thrust is closest (as a ratio) to three times this weight
    preset = min(
        PRESET_THRUST_N, key=lambda name: abs(math.log(PRESET_THRUST_N[name] / (mass * 9.80665) / 3.0))
    )
    wheelbase = wheelbase_mm / 1000.0
    # the simulator refuses propellers that would overlap on a quad-x of this wheelbase
    limit = wheelbase / math.sqrt(2.0) / 0.0254 * 0.98
    return {
        "preset": preset,
        "mass_kg": mass,
        "wheelbase_m": round(wheelbase, 4),
        "prop_in": round(min(prop_in, limit), 2),
        "cells": cells,
        "capacity_mah": capacity,
    }


def _frame(fid: str, cache: Path) -> dict[str, Any] | None:
    folder = cache / fid
    info = json.loads((folder / "info.json").read_text(encoding="utf-8"))
    if info.get("status") != "published":
        return None
    params = {p.get("key"): p.get("value") for p in info.get("parameters", []) if isinstance(p, dict)}
    assets = info.get("assets") or {}
    motors = _motors(info)
    rotors = len(motors) or 4
    layout = _layout(params.get("structure"), rotors)
    if layout["kind"] == "x8":
        layout["rotors"] = 8
    wheelbase = (_numbers(params.get("wheelbase")) or [None])[0]
    prop = (_numbers(params.get("propSize")) or [None])[0]

    parts: list[dict[str, Any]] = []
    volumes: dict[str, float] = {}
    model = folder / (_safe_rel(assets.get("model")) or "model.glb")
    if model.is_file():
        volumes = glb_volumes(model)
    parts_file = folder / (_safe_rel(assets.get("parts")) or "parts.json")
    if parts_file.is_file():
        for p in json.loads(parts_file.read_text(encoding="utf-8")).get("parts", []):
            size = (p.get("bounds") or {}).get("size")
            if not isinstance(size, list) or len(size) != 3:
                continue
            item: dict[str, Any] = {
                "label": p.get("label") if isinstance(p.get("label"), str) else None,
                "category": p.get("category") if isinstance(p.get("category"), str) else "other",
                "size_mm": [round(float(c), 2) for c in size],
            }
            volume = volumes.get(p.get("node"))
            if volume is not None and 0.0 < volume <= size[0] * size[1] * size[2] / 1000.0 * 1.02:
                item["volume_cm3"] = round(volume, 3)
            parts.append(item)

    def thickness(category: str) -> list[float]:
        # flat stock only: a truss arm or a side plate standing on edge has no thickness to report
        return sorted(
            {
                round(min(p["size_mm"]), 1)
                for p in parts
                if p["category"] == category and 0.3 < min(p["size_mm"]) <= 8.0
            }
        )

    carbon = [p for p in parts if p["category"] in CARBON_PARTS]
    measured: dict[str, Any] = {}
    if thickness("arm"):
        measured["arm_thickness_mm"] = thickness("arm")
    if thickness("plate"):
        measured["plate_thickness_mm"] = thickness("plate")
    if carbon and all("volume_cm3" in p for p in carbon):
        volume = sum(p["volume_cm3"] for p in carbon)
        measured["carbon_volume_cm3"] = round(volume, 1)
        measured["carbon_weight_g"] = round(volume * DENSITY_CARBON)
        measured["carbon_parts"] = len(carbon)
    measured.update(_geometry(motors))
    span = measured.get("motor_span_mm")
    if (
        layout["kind"] == "unknown"
        and len(motors) == 4
        and abs(measured.get("front_arm_angle_deg", 0.0) - 90.0) < 2.0
    ):
        layout = {**layout, "kind": "true-x", "inferred": True}  # from the motor positions

    src = info.get("openSource") or {}
    status = {"已开源": "open", "未开源": "closed"}.get(src.get("status"), "unknown")
    licence_text = _text(src.get("license"))
    licence = REDISTRIBUTABLE.get(licence_text or "") or OTHER_LICENCES.get(licence_text or "")
    redistributable = status == "open" and licence_text in REDISTRIBUTABLE
    construction = info.get("construction") or {}
    return {
        "id": fid,
        "name": info.get("name"),
        "alt_name": _text(info.get("alternateName")),
        "tag": _text(info.get("tag")),
        "layout": layout,
        "wheelbase_mm": wheelbase,
        "prop_in": prop,
        "stack_mount_mm": _numbers(params.get("stackMount")),
        "vtx_mount_mm": _numbers(params.get("vtxMount")),
        "motor_mount_mm": _numbers(params.get("motorMount")),
        "motor_mount_note": params.get("motorMount") if "孔" in str(params.get("motorMount")) else None,
        "camera_width_mm": _numbers(params.get("cameraSize")),
        "internal_height_mm": _numbers(params.get("internalHeight")),
        "material": _text(construction.get("primaryMaterial")),
        "processes": [p for p in construction.get("processes", []) if isinstance(p, str)],
        "engineering": info.get("engineering") if isinstance(info.get("engineering"), dict) else None,
        "part_count": (info.get("structure") or {}).get("partCount"),
        "part_categories": (info.get("structure") or {}).get("categories") or {},
        "parts": parts,
        "motors_mm": motors,
        "measured": measured,
        "designer": {
            "name": _text(src.get("author")),
            "url": _text(src.get("authorUrl")),
            "note": _text(src.get("designerMessage")),
        },
        "source": {
            "status": status,
            "url": _text(src.get("url")),
            "access_code": _text(src.get("accessCode")),
            "licence": licence,
            "licence_text": licence_text,
            "page": SITE + "#" + urllib.parse.quote(fid),
        },
        "model": {
            "redistributable": redistributable,
            "file": f"{fid}/model.glb" if redistributable and model.is_file() else None,
            "bytes": model.stat().st_size if model.is_file() else None,
            "sha256": hashlib.sha256(model.read_bytes()).hexdigest() if model.is_file() else None,
            "units": "mm",
            "up": (info.get("bodyOrientation") or {}).get("up"),
            "front": (info.get("bodyOrientation") or {}).get("front"),
        },
        "sim_frame": _sim_frame(wheelbase or span, prop, layout["rotors"]),
    }


def _join(values: list[float]) -> str:
    return " / ".join(f"{v:g}" for v in values) if values else "?"


def table(frames: list[dict[str, Any]]) -> str:
    """vehicles/frames/CATALOG.md: the library as a table a person can read."""
    status = {"open": "已开源", "closed": "未开源", "unknown": "未说明"}
    lines = [
        "# 机架库清单",
        "",
        "由 `backend/tools/framelib_collect.py build` 生成，不要手工修改。数据来源：",
        f"[Wren Frame Archive]({SITE})。完整数据（零件、电机位置）在 `backend/relay/framelib/catalog.json`。",
        "",
        "| id | 名称 | 布局 | 桨 (寸) | 轴距 (mm) | 飞塔孔位 | 电机孔位 | 机臂厚 | 碳板约重 (g) "
        "| 设计师 | 开源 | 许可 | 模型 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for f in frames:
        layout = f["layout"]["kind"] + (f" {f['layout']['angle_deg']:g}°" if f["layout"]["angle_deg"] else "")
        m = f["measured"]
        src = f["source"]
        link = f"[{status[src['status']]}]({src['url']})" if src["url"] else status[src["status"]]
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{f['id']}`",
                    str(f["name"]),
                    layout,
                    f"{f['prop_in']:g}" if f["prop_in"] else "?",
                    f"{(f['wheelbase_mm'] or m.get('motor_span_mm') or 0):g}",
                    _join(f["stack_mount_mm"]),
                    _join(f["motor_mount_mm"]),
                    _join(m.get("arm_thickness_mm", [])),
                    str(m.get("carbon_weight_g", "?")),
                    f["designer"]["name"] or "?",
                    link,
                    src["licence"] or "未说明",
                    "随应用" if f["model"]["file"] else "仓库 archive/",
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def build(cache: Path, check: bool) -> int:
    index = cache / "catalog.json"
    if not index.is_file():
        print(f"no cache at {cache}: run `fetch` first", file=sys.stderr)
        return 1
    listing = json.loads(index.read_text(encoding="utf-8"))
    frames = []
    for entry in listing.get("aircraft", []):
        fid = entry.get("id")
        if isinstance(fid, str) and SAFE_ID.match(fid) and (cache / fid / "info.json").is_file():
            frame = _frame(fid, cache)
            if frame:
                frames.append(frame)
    doc = {
        "version": 1,
        "source": {"name": "Wren Frame Archive", "url": SITE, "contact": "see the site"},
        "notes": {
            "measured": "from the published model and parts list; carbon weight: plates, arms at 1.55 g/cm3",
            "sim_frame": "wheelbase, propeller from the archive; weight, pack: a typical build (estimate)",
        },
        "frames": frames,
    }
    text = json.dumps(doc, ensure_ascii=False, indent=1) + "\n"
    if check:
        current = CATALOG.is_file() and CATALOG.read_text(encoding="utf-8") == text
        if not current or not TABLE.is_file() or TABLE.read_text(encoding="utf-8") != table(frames):
            print("the airframe catalogue is not current: run `framelib_collect.py build`", file=sys.stderr)
            return 1
        print("airframe catalogue is current")
        return 0
    CATALOG.parent.mkdir(parents=True, exist_ok=True)
    CATALOG.write_text(text, encoding="utf-8")
    TABLE.write_text(table(frames), encoding="utf-8")
    copied = 0
    for frame in frames:
        if frame["model"]["file"]:
            target = MODELS / frame["id"]
            target.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cache / frame["id"] / "model.glb", target / "model.glb")
            copied += 1
    print(
        f"{len(frames)} frames -> {CATALOG.relative_to(ROOT)}; "
        f"{copied} model(s) -> {MODELS.relative_to(ROOT)}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("step", choices=("fetch", "build"))
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--pause", type=float, default=0.7, help="seconds between requests")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    return fetch(args.cache, args.pause) if args.step == "fetch" else build(args.cache, args.check)


if __name__ == "__main__":
    sys.exit(main())
