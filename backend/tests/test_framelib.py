"""The airframe library (15): the catalogue, its simulator frames, the API and the collector's parsing."""

from __future__ import annotations

import functools
import http.server
import importlib.util
import json
import math
import struct
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from relay import framelib
from relay.api.app import create_app
from relay.fleet import FleetService
from relay.history import History
from relay.sim.frame import PRESETS
from relay.twin import profile as tprofile

ROOT = Path(__file__).resolve().parents[2]


def collector():
    spec = importlib.util.spec_from_file_location(
        "framelib_collect", ROOT / "backend/tools/framelib_collect.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_catalogue_is_complete_and_consistent():
    frames = framelib.catalog()["frames"]
    assert len(frames) >= 35 and len({f["id"] for f in frames}) == len(frames)
    for f in frames:
        assert framelib.SAFE_ID.match(f["id"]) and f["name"]
        assert f["prop_in"] and f["layout"]["kind"] in ("true-x", "wide-x", "deadcat", "x8", "hex", "rocket")
        assert f["source"]["status"] in ("open", "closed", "unknown")
        # the stated wheelbase is the largest motor-to-motor distance of the model (hand-entered values
        # in the archive differ from the model by up to a few millimetres)
        if f["wheelbase_mm"] and f["measured"].get("motor_span_mm"):
            assert abs(f["wheelbase_mm"] - f["measured"]["motor_span_mm"]) < 10.0, f["id"]
        # a model ships only under a licence that allows it
        shipped = (framelib.HERE / "models" / f["id"] / "model.glb").is_file()
        assert shipped == bool(f["model"]["file"]), f["id"]
        if shipped:
            assert f["source"]["licence"] in ("CC0-1.0", "CC-BY-4.0") and f["designer"]["name"]


def test_every_frame_flies_in_the_simulator():
    for f in framelib.catalog()["frames"]:
        model = tprofile.frame_model(tprofile.normalise_frame(f["sim_frame"]), {}, "relay")
        assert 1.5 <= model.thrust_to_weight <= 8.0, (f["id"], model.thrust_to_weight)
        assert abs(model.wheelbase_m * 1000 - (f["wheelbase_mm"] or f["measured"]["motor_span_mm"])) < 0.1


def test_collector_preset_thrust_matches_the_simulator():
    tool = collector()
    for name, thrust in tool.PRESET_THRUST_N.items():
        assert abs(PRESETS[name].rotor_thrust_n * 4 - thrust) < 0.02


def test_collector_parses_values_and_geometry():
    tool = collector()
    assert tool._numbers("20\\30.5") == [20.0, 30.5] and tool._numbers("20-23") == [20.0, 23.0]
    assert tool._numbers("待补充") == [] and tool._numbers(187) == [187.0]
    assert tool._layout("宽X(104°)", 4) == {"kind": "wide-x", "angle_deg": 104.0, "rotors": 4}
    assert (
        tool._safe_rel("../x") is None and tool._safe_rel("/etc/x") is None and tool._safe_rel("photos/a.jpg")
    )
    info = {
        "rotationCenter": {"motorCenters": [[100, 0, 80], [-100, 0, 80], [-100, 0, -80], [100, 0, -80]]},
        "bodyOrientation": {"up": [0, 1, 0], "front": [0, 0, -1]},
    }
    motors = tool._motors(info)
    assert len(motors) == 4 and {m["up"] for m in motors} == {0.0}
    assert sorted(m["forward"] for m in motors) == [-80.0, -80.0, 80.0, 80.0]
    geo = tool._geometry(motors)
    assert geo["motor_span_mm"] == round(math.hypot(200, 160), 1) and geo["front_track_mm"] == 200.0
    assert abs(geo["front_arm_angle_deg"] - 2 * math.degrees(math.atan2(100, 80))) < 0.1


def test_collector_measures_the_volume_of_a_glb(tmp_path):
    # a 10 x 20 x 30 mm box: 6 cm^3
    x, y, z = 10.0, 20.0, 30.0
    v = [(0, 0, 0), (x, 0, 0), (x, y, 0), (0, y, 0), (0, 0, z), (x, 0, z), (x, y, z), (0, y, z)]
    tris = [
        0,
        2,
        1,
        0,
        3,
        2,
        4,
        5,
        6,
        4,
        6,
        7,
        0,
        1,
        5,
        0,
        5,
        4,
        1,
        2,
        6,
        1,
        6,
        5,
        2,
        3,
        7,
        2,
        7,
        6,
        3,
        0,
        4,
        3,
        4,
        7,
    ]
    blob = b"".join(struct.pack("<3f", *p) for p in v) + struct.pack(f"<{len(tris)}H", *tris)
    doc = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": 96},
            {"buffer": 0, "byteOffset": 96, "byteLength": 72},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 8, "type": "VEC3"},
            {"bufferView": 1, "componentType": 5123, "count": 36, "type": "SCALAR"},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "nodes": [{"mesh": 0, "name": "box"}],
    }
    text = json.dumps(doc).encode()
    text += b" " * (-len(text) % 4)
    body = struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(blob), b"BIN\0") + blob
    path = tmp_path / "box.glb"
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)
    assert collector().glb_volumes(path) == {"box": pytest.approx(6.0, abs=1e-4)}
    assert collector().glb_volumes(
        tmp_path / "box.glb".replace("box", "box")
    ) and not collector().glb_volumes(ROOT / "LICENSE")


def test_the_archive_holds_every_model():
    for f in framelib.catalog()["frames"]:
        glb = framelib.ARCHIVE / f["id"] / "model.glb"
        assert glb.is_file() and glb.read_bytes()[:4] == b"glTF" and glb.stat().st_size == f["model"]["bytes"]
        assert framelib.model_path(f["id"]) is not None


def test_expand_and_search():
    assert framelib.expand(None) is None and framelib.expand({"preset": "small-250"}) == {
        "preset": "small-250"
    }
    spec = framelib.expand({"library": "mark4", "mass_kg": 0.9})
    assert spec["wheelbase_m"] == 0.24 and spec["mass_kg"] == 0.9 and "library" not in spec
    with pytest.raises(KeyError):
        framelib.expand({"library": "no-such-frame"})
    assert {f["id"] for f in framelib.search(layout="hex")} == {"osprey-7in"}
    assert all(f["prop_in"] >= 7 for f in framelib.search(prop_min=7))
    assert all(30.5 in f["stack_mount_mm"] for f in framelib.search(stack=30.5)) and framelib.search(
        stack=30.5
    )
    assert [f["id"] for f in framelib.search(q="pragma")] == ["pragma-5"]
    assert all(f["source"]["status"] == "open" for f in framelib.search(open_only=True))


def test_library_api_and_a_simulator_from_a_frame(tmp_path, monkeypatch):
    monkeypatch.setattr(framelib, "ARCHIVE", tmp_path / "no-archive")  # as in a packaged Relay
    svc = FleetService(None, tmp_path, listen=False, history=History(None), operator_token="op-token")
    op = {"X-Relay-Operator": "op-token"}
    with TestClient(create_app(svc), base_url="http://127.0.0.1") as client:
        query = {"prop_min": 5, "prop_max": 5.2, "layout": "wide-x"}
        listing = client.get("/api/v1/library/frames", params=query).json()
        assert listing["count"] == len(listing["frames"]) > 5 and "parts" not in listing["frames"][0]
        one = client.get("/api/v1/library/frames/pragma-5").json()
        assert one["parts"] and one["motors_mm"] and one["model"]["available"] is True
        assert one["source"]["licence"] == "CC0-1.0"
        glb = client.get("/api/v1/library/frames/pragma-5/model")
        assert glb.status_code == 200 and glb.content[:4] == b"glTF"
        assert client.get("/api/v1/library/frames/mark4").json()["model"]["available"] is False
        assert client.get("/api/v1/library/frames/mark4/model").status_code == 404
        assert client.get("/api/v1/library/frames/nope").status_code == 404
        # fetched by the operator into the data directory: served from there
        (tmp_path / "framelib" / "mark4").mkdir(parents=True)
        (tmp_path / "framelib" / "mark4" / "model.glb").write_bytes(b"glTF....")
        assert client.get("/api/v1/library/frames/mark4/model").content == b"glTF...."
        added = client.post("/api/v1/sims", json={"count": 1, "frame": {"library": "mark4"}}, headers=op)
        assert added.status_code < 300, added.text
        vid = added.json()["added"][0]
        vid = vid["id"] if isinstance(vid, dict) else vid
        got = client.put(f"/api/v1/sims/{vid}/frame", json={"capacity_mah": 1500}, headers=op).json()["frame"]
        assert abs(got["wheelbase_m"] - 0.24) < 1e-6 and abs(got["mass_kg"] - 0.68) < 1e-6, got
        url = f"/api/v1/sims/{vid}/frame"
        got = client.put(url, json={"library": "bug-knight-2"}, headers=op).json()["frame"]
        assert abs(got["wheelbase_m"] - 0.0965) < 1e-6 and got["preset"] == "micro-120", got
        bad = client.post("/api/v1/sims", json={"count": 1, "frame": {"library": "nope"}}, headers=op)
        assert bad.status_code == 400 and "nope" in bad.text


def test_models_download_one_at_a_time(tmp_path, monkeypatch):
    """15 §8: a light package has a few models; the others are downloaded, checked and can be removed."""
    archive = framelib.ARCHIVE
    packaged = tmp_path / "resources" / "framelib"
    (packaged / "mark5").mkdir(parents=True)
    (packaged / "mark5" / "model.glb").write_bytes((archive / "mark5" / "model.glb").read_bytes())
    wrong = tmp_path / "wrong"
    (wrong / "chimera").mkdir(parents=True)
    (wrong / "chimera" / "model.glb").write_bytes(b"glTF" + b"0" * 64)
    servers = []
    for folder in (archive, wrong):
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(folder))
        handler.log_message = lambda *a, **k: None
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
    good, bad = (f"http://127.0.0.1:{s.server_address[1]}" for s in servers)
    monkeypatch.setattr(framelib, "ARCHIVE", tmp_path / "no-archive")
    monkeypatch.setenv("RELAY_FRAMELIB_DIR", str(packaged))
    monkeypatch.setenv("RELAY_FRAMELIB_URL", good)
    data = tmp_path / "data"
    svc = FleetService(None, data, listen=False, history=History(None), operator_token="op-token")
    op = {"X-Relay-Operator": "op-token"}
    try:
        with TestClient(create_app(svc), base_url="http://127.0.0.1") as client:
            base = "/api/v1/library/frames"
            listing = client.get(base).json()
            origin = {f["id"]: f["model"]["origin"] for f in listing["frames"]}
            assert origin["mark5"] == origin["pragma-5"] == "packaged" and origin["mark4"] is None
            assert listing["models"] == {"available": 3, "downloaded": 0}
            assert client.post(f"{base}/mark4/model/fetch").status_code in (401, 403)
            got = client.post(f"{base}/mark4/model/fetch", headers=op)
            assert got.status_code == 200 and got.json()["model"]["origin"] == "downloaded", got.text
            glb = client.get(f"{base}/mark4/model").content
            assert glb == (archive / "mark4" / "model.glb").read_bytes()
            assert client.get(base).json()["models"] == {"available": 4, "downloaded": 1}
            # a packaged model is not downloaded again, and is not removed
            again = client.post(f"{base}/mark5/model/fetch", headers=op).json()
            assert again["model"]["origin"] == "packaged"
            assert client.delete(f"{base}/mark5/model", headers=op).json()["removed"] is False
            # a file that does not match the catalogue is refused and nothing is kept
            monkeypatch.setenv("RELAY_FRAMELIB_URL", bad)
            refused = client.post(f"{base}/chimera/model/fetch", headers=op)
            assert refused.status_code == 502 and refused.json()["error"]["code"] == "model_unavailable"
            assert "checksum" in refused.text and not (data / "framelib" / "chimera").exists()
            missing = client.post(f"{base}/mark4/model/fetch", headers=op)  # already here: no request
            assert missing.status_code == 200
            assert client.post(f"{base}/vk7-lr7/model/fetch", headers=op).status_code == 502  # 404 upstream
            assert client.post(f"{base}/nope/model/fetch", headers=op).status_code == 404
            gone = client.delete(f"{base}/mark4/model", headers=op).json()
            assert gone["removed"] is True and gone["model"]["available"] is False
            assert client.get(f"{base}/mark4/model").status_code == 404
    finally:
        for srv in servers:
            srv.shutdown()


def test_model_addresses_follow_the_version(monkeypatch):
    monkeypatch.delenv("RELAY_FRAMELIB_URL", raising=False)
    from relay.config import VERSION

    urls = framelib.model_urls("mark4")
    assert urls[0].endswith(f"/v{VERSION}/vehicles/frames/archive/mark4/model.glb") and "/main/" in urls[1]
    assert all(len(f["model"]["sha256"]) == 64 for f in framelib.catalog()["frames"])
