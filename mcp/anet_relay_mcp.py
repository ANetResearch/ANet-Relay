"""ANet Relay MCP server (03 §10.7): stdio, JSON-RPC 2.0, standard library only.

    python mcp/anet_relay_mcp.py [--name mcp] [--base http://127.0.0.1:8765]

The server opens one agent session when it starts (named by ``--name``) and renews the lease in the
background; the session closes when the client closes stdin. Tools cover reading the fleet, claiming
aircraft and the high-level skills. There is deliberately no stick tool: a language model cannot fly
a 50 Hz control loop. Protocol messages go to stdout, one JSON object per line; logs go to stderr.
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from relay_mcp_common import (
    CONTROL_FRAME,
    CONVENTION,
    FRAME,
    HOME,
    SETTLE_S,
    SPEED,
    VID,
    WAIT,
    McpServer,
    RelayClient,
    RelayError,
    Tool,
    log,
    run_main,
)

TUNING = {
    "type": "object",
    "description": "throttle sticks of the stick-flown steps: climb 0.55-1 (lift-off and climb, default 0.72), "
    "hover 0.35-0.65 (holds the height, default 0.5); climb stays 0.05 above hover",
    "properties": {
        "climb": {"type": "number", "minimum": 0.55, "maximum": 1.0},
        "hover": {"type": "number", "minimum": 0.35, "maximum": 0.65},
    },
    "additionalProperties": False,
}

_ARS_KEY = {
    "type": "object",
    "properties": {
        "t": {"type": "number", "minimum": 0, "description": "seconds"},
        "v": {
            "type": "number",
            "description": "throttle 0..1; roll / pitch / yaw -1..1 (right, forward, clockwise +)",
        },
        "ease": {"type": "string", "enum": ["hold", "ramp"]},
        "label": {"type": "string", "maxLength": 40},
    },
    "required": ["t", "v"],
}
ARS_TRIM = {
    "type": "object",
    "description": "added to every frame (stick units); a forward drift takes a negative pitch",
    "properties": {
        "roll": {"type": "number", "minimum": -0.3, "maximum": 0.3},
        "pitch": {"type": "number", "minimum": -0.3, "maximum": 0.3},
        "yaw": {"type": "number", "minimum": -0.3, "maximum": 0.3},
        "throttle": {"type": "number", "minimum": -0.2, "maximum": 0.2},
    },
    "additionalProperties": False,
}
# 10 §2: an .ars stick timeline; each key starts a block that holds (or ramps to the next key)
ARS = {
    "type": "object",
    "description": 'an .ars timeline: {"format": "ars", "version": 1, "mode", "tracks": {throttle, pitch, '
    'roll, yaw: [{t, v, ease?, label?}]}, "trim"?, "duration_s"?, "end"?: disarm | hold}',
    "properties": {
        "format": {"type": "string", "enum": ["ars"]},
        "version": {"type": "integer", "enum": [1]},
        "name": {"type": "string", "maxLength": 80},
        "mode": {"type": "string", "enum": ["stabilize", "althold", "poshold", "acro"]},
        "duration_s": {"type": "number", "maximum": 600},
        "trim": ARS_TRIM,
        "tracks": {
            "type": "object",
            "properties": {
                k: {"type": "array", "items": _ARS_KEY} for k in ("throttle", "pitch", "roll", "yaw")
            },
            "additionalProperties": False,
        },
        "end": {"type": "string", "enum": ["disarm", "hold"]},
    },
    "required": ["format", "version", "mode", "tracks"],
}

GIMBAL_ACTIONS = (
    "rate", "stop", "angle", "center", "follow", "lock", "motors", "zoom", "zoom_rate", "digital_zoom", "lens",
    "palette", "photo", "record", "track", "track_stop", "laser", "focus", "enhance", "osd", "low_light", "scan",
    "scan_stop", "geo_track", "look_at",
)  # fmt: skip
GIMBAL_LENSES = ("visible1", "visible2", "ir1", "ir2")
GIMBAL_PARAMS = (
    "yaw_dps", "pitch_dps", "yaw_deg", "pitch_deg", "space", "on", "level", "rate", "lens", "pip", "palette", "x",
    "y", "z", "frame", "algorithm", "mode", "position", "speed_dps", "lat", "lon", "alt",
)  # fmt: skip

PROFILE_ID = {"type": "string", "description": "twin profile id from relay_twin_profiles_list, e.g. tp-1a2b3c4d"}
PACK_ID = {"type": "string", "description": "runtime pack id from relay_autopilots_list, e.g. ardupilot-copter-4.7.2"}

SERVER_NAME = "anet-relay"

INSTRUCTIONS = (
    "ANet Relay controls quadcopters (real and simulated) on the local network: the ANetDU7 (2.5 kg, with a "
    "gimbal pod) and small aircraft. "
    "Numbers are metres and degrees in a control frame: " + CONVENTION + " relay_vehicle and relay_fleet report "
    "`nav`, the pose in the control_frame. Prefer the named directions (forward, right, left, up, down) in "
    "relay_move. goto and the pose use the local frame of the aircraft (east-north-up in flu). "
    "Workflow: relay_fleet to see aircraft, relay_claim one, then relay_takeoff, relay_hold, relay_move, "
    "relay_yaw and relay_land, or relay_plan for a whole sequence. relay_move and relay_yaw work without a "
    "position estimate (moves are then open-loop estimates); relay_goto needs one. "
    "A person can take over (possess) any aircraft at any time; control calls then fail with "
    "possessed_by_human and the claim resumes automatically when they hand it back (event relay_handback). "
    "Real aircraft need confirm='ARM' to arm and must pass preflight checks. goto targets must stay inside "
    "the safety volume reported by relay_fleet. Use relay_stop only in an emergency: it cuts the motors. "
    "relay_sticks_for pushes the sticks for a few seconds (a language model cannot fly a 50 Hz loop); "
    "relay_refly repeats an earlier recorded flight; relay_plan with builtin du7_box flies the ANetDU7 box test, du7_square10 its outdoor 10 m square "
    "(relay_plans_builtin lists the ready-made plans). The ANetDU7 flies relay_takeoff, relay_move and "
    "relay_goto on speed-limited body velocity at 0.5 m/s by default; pass speed to change it. "
    "relay_gimbal_status, relay_gimbal_control and relay_gimbal_captures drive the gimbal pod of the aircraft "
    "you claimed (angle, zoom, lens, photo, record, look_at); pod angles are the pod's own (yaw right +, "
    "pitch up +, looking down is negative) and do not follow the control frame. "
    "Firmware twins run the official PX4 or ArduPilot firmware (the real aircraft's version and parameters) "
    "against Relay's physics: relay_firmware_identify a real aircraft, relay_twin_profile_capture its "
    "parameters, relay_twin_start a twin and fly it like any simulator. Capturing a profile and starting a "
    "twin are app operations: they need the agents_app_control setting and fail with app_control_disabled "
    "(403) while it is off."
)
# 06 §5 (WP-1): at agent_flight_level "sticks" (the default) agent sessions fly with sticks only.
# Relay refuses everything else with 403 sticks_only; this server also lists only the tools that still
# work. The level is read from GET /settings on every tools/list: an operator change shows on the next one.
STICKS_TOOL_NAMES = frozenset(
    {
        "relay_fleet",
        "relay_vehicle",
        "relay_topology",
        "relay_events",
        "relay_claim",
        "relay_release_claim",
        "relay_arm",
        "relay_disarm",
        "relay_mode",
        "relay_land",
        "relay_stop",
        "relay_course_start",
        "relay_sticks_for",
        # 10 §2: timelines are sticks; at this level Relay accepts them in stabilize only
        "relay_timeline_run",
        "relay_timeline_edit",
        "relay_timeline_stop",
        "relay_timeline_record",
        "relay_timeline_from_record",
        # 11 §12: firmware twins are simulators; reading and starting them flies nothing
        "relay_autopilots_list",
        "relay_firmware_identify",
        "relay_twin_profiles_list",
        "relay_twin_profile_get",
        "relay_twin_profile_capture",
        "relay_twin_start",
        "relay_twin_status",
        "relay_sim_frame",
        "relay_frames",  # 15 §3: reading the airframe library flies nothing
        # 12 §5.2: the pod is not a flight action; the session that controls the aircraft may use it at any level
        "relay_gimbal_status",
        "relay_gimbal_control",
        "relay_gimbal_captures",
    }
)
STICKS_INSTRUCTIONS = (
    "ANet Relay controls small quadcopters (real and simulated) on the local network. "
    "The operator has set the agent flight level to sticks: agents fly like a person with a radio. "
    "Workflow: relay_fleet to see aircraft, relay_claim one, relay_mode to a manual mode (STABILIZE, ACRO; "
    "PX4 MANUAL, STABILIZED), relay_arm, then relay_sticks_for to push the sticks for a few seconds. "
    "Takeoff, hold, move, yaw, goto, plans and re-fly are refused with sticks_only at this level; "
    "relay_land stays available as a safety action and relay_stop cuts the motors in an emergency. "
    "The gimbal tools (relay_gimbal_status, relay_gimbal_control, relay_gimbal_captures) work at every level "
    "for the aircraft you claimed; their angles are the pod's own (yaw right +, pitch up +). "
    "For closed-loop flight, write and deploy an onboard program with the anet-relay-app server's program "
    "tools (program_guide, program_create, program_test, program_deploy). "
    "A person can take over (possess) any aircraft at any time; control calls then fail with "
    "possessed_by_human. Real aircraft need confirm='ARM' to arm and must pass preflight checks. "
    "Firmware twins (relay_twin_start) fly the official firmware against Relay's physics like any simulator; "
    "relay_twin_start and relay_twin_profile_capture need the agents_app_control setting "
    "(app_control_disabled, 403, while it is off)."
)


def _tool(
    name: str,
    description: str,
    properties: dict | None = None,
    required: list[str] | None = None,
    read_only: bool = False,
    destructive: bool = False,
) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties or {},
            "required": required or [],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": read_only, "destructiveHint": destructive, "openWorldHint": True},
    }


TOOLS = [
    _tool(
        "relay_fleet",
        "List every aircraft with link, mode, position, `nav` (pose in the control frame), model (anet-du7 or "
        "micro), a gimbal summary, battery, controller and claim, plus the safety volume and open agent sessions.",
        read_only=True,
    ),
    _tool(
        "relay_vehicle",
        "Full state of one aircraft, including preflight results, course progress, `model`, `nav` (position, "
        "velocity, body velocity, yaw and yaw rate in the control frame) and `gimbal` (the pod's view: null "
        "without one).",
        {"vehicle": VID},
        ["vehicle"],
        read_only=True,
    ),
    _tool(
        "relay_topology",
        "Network topology: station, aircraft, bridges, sessions, and distances between "
        "aircraft that share a frame.",
        read_only=True,
    ),
    _tool(
        "relay_events",
        "Recent events (possession, hand-back, skills, rings, alerts). Pass `after` = the last "
        "seq you saw to get only newer events.",
        {
            "after": {"type": "integer", "minimum": 0, "description": "omit for the most recent events"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
            "vehicle": VID,
        },
        read_only=True,
    ),
    _tool(
        "relay_claim",
        "Claim an aircraft for this agent session. Needed before any control tool.",
        {"vehicle": VID},
        ["vehicle"],
    ),
    _tool(
        "relay_release_claim", "Release this session's claim on an aircraft.", {"vehicle": VID}, ["vehicle"]
    ),
    _tool(
        "relay_arm",
        "Arm the motors. Real aircraft need confirm='ARM' and passing preflight checks.",
        {"vehicle": VID, "confirm": {"type": "string", "enum": ["ARM"]}},
        ["vehicle"],
    ),
    _tool(
        "relay_disarm",
        "Disarm the motors (refused by most autopilots while flying; use relay_land).",
        {"vehicle": VID},
        ["vehicle"],
    ),
    _tool(
        "relay_mode",
        "Set the flight mode by name (see `modes` in relay_vehicle).",
        {"vehicle": VID, "name": {"type": "string", "description": "e.g. LOITER, ALT_HOLD, POSCTL"}},
        ["vehicle", "name"],
    ),
    _tool(
        "relay_takeoff",
        "Take off to `alt` metres above the ground (arms simulators automatically) and hold. The ANetDU7 (PX4 with "
        "a position estimate) arms in POSCTL, switches to OFFBOARD and climbs on speed-limited body velocity, "
        "0.5 m/s unless `speed` says otherwise; its monitors (tilt over 20 degrees, position jump or loss, "
        "overspeed, mode taken by the pilot) fail the skill and request a landing.",
        {
            "vehicle": VID,
            "alt": {"type": "number", "minimum": 0.2, "maximum": 10, "default": 1.0},
            "speed": SPEED,
            "settle_s": SETTLE_S,
            "confirm": {
                "type": "string",
                "enum": ["ARM"],
                "description": "required for real aircraft on the ground",
            },
            "wait": WAIT,
        },
        ["vehicle"],
    ),
    _tool("relay_land", "Land in place and disarm.", {"vehicle": VID, "wait": WAIT}, ["vehicle"]),
    _tool(
        "relay_hold",
        "Hold the current altitude (and position when estimated). With `seconds`, hover that long.",
        {"vehicle": VID, "seconds": {"type": "number", "minimum": 0, "maximum": 120, "default": 0}},
        ["vehicle"],
    ),
    _tool(
        "relay_move",
        "Move relative to the aircraft's nose, in metres. Name the direction: forward (negative: back), right "
        "(negative: left), left, up (negative: down), down; these mean the same in every frame and are the "
        "safe way to say it. Or give x, y, z, body offsets in `frame` (flu: forward, LEFT, up; frd: forward, "
        "RIGHT, down; relay: forward, right, up); not both. " + CONVENTION + " Closed loop with a position "
        "estimate; otherwise a timed tilt whose horizontal distance is an estimate (at most 2 m). With a "
        "position estimate and `speed` (the ANetDU7 default is 0.5 m/s) it flies on speed-limited body "
        "velocity and finishes after `settle_s` within 0.2 m.",
        {
            "vehicle": VID,
            "forward": {"type": "number", "minimum": -30, "maximum": 30},
            "right": {"type": "number", "minimum": -30, "maximum": 30},
            "left": {"type": "number", "minimum": -30, "maximum": 30},
            "up": {"type": "number", "minimum": -2, "maximum": 2},
            "down": {"type": "number", "minimum": -2, "maximum": 2},
            "x": {"type": "number", "minimum": -30, "maximum": 30, "description": "body x (forward) in `frame`"},
            "y": {
                "type": "number",
                "minimum": -30,
                "maximum": 30,
                "description": "body y in `frame`: flu LEFT, frd and relay right",
            },
            "z": {
                "type": "number",
                "minimum": -2,
                "maximum": 2,
                "description": "body z in `frame`: flu and relay up, frd DOWN",
            },
            "frame": CONTROL_FRAME,
            "speed": SPEED,
            "settle_s": SETTLE_S,
            "wait": WAIT,
        },
        ["vehicle"],
    ),
    _tool(
        "relay_yaw",
        "Turn in place by `deg` degrees relative to the current heading. The sign follows `frame`: flu "
        "(default) positive is counter-clockwise (left), frd and relay positive is clockwise (right). "
        + CONVENTION,
        {
            "vehicle": VID,
            "deg": {"type": "number", "minimum": -360, "maximum": 360},
            "frame": CONTROL_FRAME,
            "wait": WAIT,
        },
        ["vehicle", "deg"],
    ),
    _tool(
        "relay_plan",
        "Fly a sequence of steps and wait for it to finish, or a ready-made plan with `builtin` (du7_box: take "
        "off to 2 m, 1 m forward and back, 1 m left and back, land, at 0.5 m/s; du7_square10: outdoors, take "
        "off to 10 m, a 10 m square forward-left-back-right, land, 2.5 m/s level and 0.5 m/s vertical, needs "
        "a safety volume of at least 22 x 22 x 10.5 m; list them with "
        "relay_plans_builtin), or a plan saved by the operator with `saved`. Give exactly one of steps, builtin, saved. Actions: takeoff {alt, speed?}, hover "
        "{seconds}, move {forward, right, left, up, down | x, y, z; speed?, frame?}, yaw {deg, frame?}, goto "
        "{x, y, z, yaw?; speed?, frame?}, land. Example: takeoff 1 m, hover 3 s, move forward 1, move forward "
        "-1, yaw 45, land. A step's numbers follow its own `frame`, omitted: the server's control_frame "
        "(flu by default: left and counter-clockwise are positive; frd and relay: right and clockwise). "
        "Prefer the named directions in move. A failed step stops the sequence and the aircraft holds.",
        {
            "vehicle": VID,
            "steps": {
                "type": "array",
                "minItems": 1,
                "maxItems": 24,
                "items": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["takeoff", "hover", "move", "yaw", "goto", "land"],
                        },
                        "alt": {"type": "number"},
                        "seconds": {"type": "number"},
                        "forward": {"type": "number"},
                        "right": {"type": "number"},
                        "left": {"type": "number"},
                        "up": {"type": "number"},
                        "down": {"type": "number"},
                        "x": {"type": "number", "description": "move: body x; goto: local x, in `frame`"},
                        "y": {"type": "number", "description": "move: body y; goto: local y, in `frame`"},
                        "z": {"type": "number", "description": "move: body z; goto: local z, in `frame`"},
                        "deg": {"type": "number", "description": "yaw: degrees; flu counter-clockwise +"},
                        "yaw": {"type": "number", "description": "goto: heading in `frame`"},
                        "frame": CONTROL_FRAME,
                        "speed": SPEED,
                        "settle_s": SETTLE_S,
                    },
                    "required": ["action"],
                    "additionalProperties": False,
                },
            },
            "builtin": {
                "type": "string",
                "enum": ["du7_box", "du7_square10"],
                "description": "a ready-made plan instead of steps (relay_plans_builtin)",
            },
            "saved": {
                "type": "string",
                "description": "id of a plan saved in the Timeline workspace, instead of steps "
                "(relay_plans_builtin lists them under `saved`)",
            },
            "confirm": {"type": "string", "enum": ["ARM"], "description": "real aircraft on the ground"},
            "tuning": TUNING,
        },
        ["vehicle"],
    ),
    _tool(
        "relay_plans_builtin",
        "The ready-made plans relay_plan can fly with `builtin`: id, title, description and steps (du7_box is "
        "the ANetDU7 box test of its onboard test node, du7_square10 the 10 m square of the outdoor one), and under "
        "`saved` the plans the operator saved from the Timeline workspace (fly one with relay_plan {saved: id}).",
        read_only=True,
    ),
    _tool(
        "relay_plan_tune",
        "Change the throttle tuning of the aircraft's sequence while it flies; the step in flight takes it at "
        "once. Aircraft without a position estimate fly sequences on the throttle stick in altitude hold: raise "
        "climb when it does not lift off, hover when it sinks while hovering.",
        {"vehicle": VID, "tuning": TUNING},
        ["vehicle", "tuning"],
    ),
    _tool(
        "relay_timeline_run",
        "Fly an .ars stick timeline: four tracks of blocks (throttle, pitch, roll, yaw) on one time line "
        "in its mode; arms first on the ground (real aircraft: confirm ARM). The same file flies a "
        "simulator and a real aircraft. Waits for the end unless wait is false.",
        {
            "vehicle": VID,
            "sequence": ARS,
            "confirm": {"type": "string", "enum": ["ARM"], "description": "real aircraft on the ground"},
            "start_at": {"type": "number", "minimum": 0},
            "speed": {"type": "number", "minimum": 0.25, "maximum": 2},
            "wait": WAIT,
        },
        ["vehicle", "sequence"],
    ),
    _tool(
        "relay_timeline_edit",
        "Change the flying timeline at once: new tracks (blocks not yet flown change, the time line "
        "keeps its place) and / or the trim.",
        {"vehicle": VID, "sequence": ARS, "trim": ARS_TRIM},
        ["vehicle"],
    ),
    _tool(
        "relay_timeline_stop",
        "Stop the timeline without cutting anything; in the air an altitude-hold timeline hands over "
        "to a hold.",
        {"vehicle": VID},
        ["vehicle"],
    ),
    _tool(
        "relay_timeline_record",
        "start / stop recording the sticks sent to the aircraft while armed; stop returns an .ars timeline.",
        {
            "vehicle": VID,
            "action": {"type": "string", "enum": ["start", "stop"]},
            "name": {"type": "string", "maxLength": 80},
        },
        ["vehicle", "action"],
    ),
    _tool(
        "relay_timeline_from_record",
        "A flight record's sticks (arming to disarming) as an .ars timeline.",
        {"session_id": {"type": "integer", "minimum": 1}},
        ["session_id"],
        read_only=True,
    ),
    _tool(
        "relay_goto",
        "Fly to the local point x, y, z (metres) in the aircraft's position frame, optionally turning to the "
        "heading `yaw` first. " + CONVENTION + " In flu: x east, y north, z up, yaw degrees counter-clockwise "
        "from east; in frd: x north, y east, z DOWN, yaw a compass heading; ring courses report east-north-up "
        "centres and compass headings, so pass frame relay when you follow them. The target must be inside "
        "the safety volume around the aircraft's origin. `speed` (the ANetDU7 default is 0.5 m/s) flies on "
        "speed-limited body velocity; `settle_s` is how long it must stay within 0.2 m.",
        {
            "vehicle": VID,
            "x": {"type": "number"},
            "y": {"type": "number"},
            "z": {"type": "number"},
            "yaw": {
                "type": "number",
                "description": "heading in degrees in `frame`: flu 0 along +x (east), counter-clockwise; "
                "frd and relay: compass, 0 north, clockwise",
            },
            "frame": CONTROL_FRAME,
            "speed": SPEED,
            "settle_s": SETTLE_S,
            "wait": WAIT,
        },
        ["vehicle", "x", "y", "z"],
    ),
    _tool(
        "relay_stop",
        "EMERGENCY STOP: throttle to zero and disarm immediately. The aircraft falls if airborne.",
        {"vehicle": VID},
        ["vehicle"],
        destructive=True,
    ),
    _tool(
        "relay_course_start",
        "Start a training course (ring gates) on an aircraft. Returns the rings placed in "
        "the aircraft's frame (centre c east-north-up, compass heading yaw_deg of the ring normal, radius r); "
        "fly through them in order with relay_goto and frame relay, which reads those numbers as they are.",
        {
            "vehicle": VID,
            "course_id": {
                "type": "string",
                "default": "cage-loop",
                "description": "cage-loop, slalom, climb or a custom course id",
            },
        },
        ["vehicle"],
    ),
    _tool(
        "relay_sticks_for",
        "Hold a stick position for `seconds` (at most 10), then centre the sticks. The aircraft must be "
        "armed in a manual mode. roll/pitch/yaw in [-1, 1] (roll right, pitch forward and yaw "
        "clockwise are positive), throttle in [0, 1] (0.5 holds altitude in "
        "altitude-hold modes). A person taking over cancels it.",
        {
            "vehicle": VID,
            "roll": {"type": "number", "minimum": -1, "maximum": 1, "default": 0},
            "pitch": {"type": "number", "minimum": -1, "maximum": 1, "default": 0},
            "yaw": {"type": "number", "minimum": -1, "maximum": 1, "default": 0},
            "throttle": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5},
            "seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 10},
            "wait": WAIT,
        },
        ["vehicle", "seconds"],
    ),
    _tool(
        "relay_refly",
        "Fly again from an earlier recording (session_id from the records list). mode auto picks the "
        "recommended source: plan (the recorded action sequence), path (the recorded track as waypoints, "
        "translated to the aircraft's current origin) or sticks (the recorded stick inputs on the original "
        "time axis, scaled by speed). Real aircraft on the ground need confirm='ARM'. A person taking over "
        "cancels it.",
        {
            "vehicle": VID,
            "session_id": {"type": "integer", "minimum": 1, "description": "record id"},
            "mode": {"type": "string", "enum": ["auto", "plan", "path", "sticks"], "default": "auto"},
            "speed": {"type": "number", "minimum": 0.25, "maximum": 2, "description": "sticks mode only"},
            "confirm": {"type": "string", "enum": ["ARM"], "description": "real aircraft on the ground"},
            "wait": WAIT,
        },
        ["vehicle", "session_id"],
    ),
    # 11 §12: firmware twins (official SITL firmware against Relay's physics)
    _tool(
        "relay_autopilots_list",
        "Installed autopilot runtime packs of this platform (official PX4 and ArduPilot SITL builds bundled "
        "with Relay or imported): id, family, version, git, size, license, origin, usable and running twins.",
        read_only=True,
    ),
    _tool(
        "relay_firmware_identify",
        "Firmware identity of an aircraft (family, version, git, board; from AUTOPILOT_VERSION), its "
        "parameter progress, whether a twin can fly its frame, and the matching runtime packs with the "
        "recommended one and the match level (exact, version, series, nearest, none).",
        {"vehicle": VID},
        ["vehicle"],
        read_only=True,
    ),
    _tool(
        "relay_twin_profiles_list",
        "Saved twin profiles: firmware identity, pack, match level, frame, home and how many parameters "
        "apply to the twin.",
        read_only=True,
    ),
    _tool(
        "relay_twin_profile_get",
        "One twin profile with every parameter and the excluded hardware-specific ones with their reasons.",
        {"profile": PROFILE_ID},
        ["profile"],
        read_only=True,
    ),
    _tool(
        "relay_twin_profile_capture",
        "Capture a twin profile from a connected real aircraft (firmware identity and the whole parameter "
        "table; hardware-specific parameters are left out). Fails with params_incomplete until every "
        "parameter is read, real_only for a simulator. `profile` recaptures into an existing profile (its "
        "name, frame and home stay). App operation: needs agents_app_control, else app_control_disabled (403).",
        {
            "vehicle": VID,
            "name": {"type": "string", "maxLength": 64},
            "frame": FRAME,
            "profile": PROFILE_ID,
        },
        ["vehicle"],
    ),
    _tool(
        "relay_twin_start",
        "Start firmware twins: the official PX4 or ArduPilot firmware runs against Relay's physics and "
        "appears as simulators (sim-N) that fly with every flight tool. From a twin profile (the real "
        "aircraft's version and parameters) or a pack with its default parameters; neither means the newest "
        "ArduPilot pack. Returns once each firmware sends its first heartbeat (up to 15 s); errors "
        "twin_start_failed, twin_limit, pack_missing, frame_unsupported. App operation: needs "
        "agents_app_control, else app_control_disabled (403).",
        {
            "profile": PROFILE_ID,
            "pack": PACK_ID,
            "frame": FRAME,
            "home": HOME,
            "count": {"type": "integer", "minimum": 1, "maximum": 8, "default": 1},
        },
    ),
    _tool(
        "relay_twin_status",
        "A firmware twin's process state, pack, match level, profile, parameters applied and excluded, "
        "frame, home, restarts, exit code and last output, and lockstep figures (steps, stalls).",
        {"vehicle": VID},
        ["vehicle"],
        read_only=True,
    ),
    _tool(
        "relay_sim_frame",
        "Change the physics frame of a disarmed simulator or firmware twin on the ground: a preset "
        "(anet-du7, micro-120, small-250, large-450) and any of mass, wheelbase, propeller, cells, capacity, or "
        "`library` (a frame of relay_frames). A twin "
        "recomputes the motor thrust from its parameters. Fails with armed while armed or airborne.",
        {"vehicle": VID, **FRAME["properties"]},
        ["vehicle"],
    ),
    # 15 §3: the airframe library
    _tool(
        "relay_frames",
        "The airframe library: FPV frames collected from the Wren Frame Archive. Without `id` the list, filtered "
        "by q (name, tag, designer), layout (true-x, wide-x, deadcat, x8, hex, rocket), prop_min / prop_max "
        "(inches), stack or motor (mounting pattern, mm) and open_only (the designer published the files): "
        "wheelbase_mm, prop_in, mounting patterns, camera width, internal height, measured (arm and plate "
        "thickness, carbon weight, motor span and track), designer, source (status, url, licence) and sim_frame. "
        "With `id` one frame in full: every part with its size, the motor positions in body axes. To fly one in "
        "the simulator pass frame {library: id} to relay_twin_start or relay_sim_frame (weight and pack are those "
        "of a typical build, an estimate).",
        {
            "id": {"type": "string", "description": "one frame in full, e.g. mark4"},
            "q": {"type": "string"},
            "layout": {"type": "string", "enum": ["true-x", "wide-x", "deadcat", "x8", "hex", "rocket"]},
            "prop_min": {"type": "number"},
            "prop_max": {"type": "number"},
            "stack": {"type": "number", "description": "stack mounting pattern, mm (20, 25.5, 30.5)"},
            "motor": {"type": "number", "description": "motor mounting pattern, mm (9, 12, 16, 19)"},
            "open_only": {"type": "boolean"},
        },
        read_only=True,
    ),
    # 12 §5: the gimbal pod; the session that controls the aircraft may use it at every flight level
    _tool(
        "relay_gimbal_status",
        "The gimbal pod of an aircraft: kind (sim | dyt), link, yaw_deg (right +), pitch_deg (up +, looking down "
        "is negative), roll_deg, mode, lens (visible1 zoom, visible2 wide, ir1, ir2), pip, zoom and zoom_range, "
        "fov_deg [horizontal, vertical], palette, tracking, laser range, recording, photos, motors and age_s. "
        "gimbal_missing (404) when the aircraft has none. Angles are the pod's own and do not follow the "
        "control frame.",
        {"vehicle": VID},
        ["vehicle"],
        read_only=True,
    ),
    _tool(
        "relay_gimbal_control",
        "Run one gimbal pod action on an aircraft you claimed (or the operator possesses); works at every flight "
        "level. Angles are the pod's own: yaw right +, pitch up + (looking down is negative), independent of "
        "the control frame. Actions and their parameters: rate {yaw_dps, pitch_dps: +-100, until stop}; stop; "
        "angle {yaw_deg +-180, pitch_deg -120..90, space: frame (default, relative to the nose) | earth "
        "(compass azimuth, elevation)}; center; follow {on}; lock {on}; motors {on}; zoom {level} on the "
        "current lens (visible1 1-30, ir1 1-8, the other two fixed: gimbal_unsupported); zoom_rate {rate "
        "-100..100, 0 stops}; digital_zoom {on}; lens {lens, pip? the small picture}; palette {palette: "
        "white_hot | black_hot | pseudo}; photo; record {on}; track {x, y pixels from the centre of the "
        "1280 x 720 picture, algorithm?}; track_stop; laser {on}; focus {mode: auto | manual, position "
        "4090..49152}; enhance, osd, low_light {on}; scan {yaw_deg, pitch_deg, speed_dps 0.2..51}; scan_stop; "
        "geo_track {lat, lon, alt} or {mode: center | exit}; look_at {x, y, z, frame?}: a local point in the "
        "control frame (flu east-north-up, frd north-east-down) the pod then points at. Returns the pod's view "
        "right after. Errors: gimbal_missing, gimbal_offline, gimbal_unsupported, gimbal_busy, invalid_request.",
        {
            "vehicle": VID,
            "action": {"type": "string", "enum": list(GIMBAL_ACTIONS)},
            "yaw_dps": {"type": "number", "minimum": -100, "maximum": 100, "description": "rate: right +"},
            "pitch_dps": {"type": "number", "minimum": -100, "maximum": 100, "description": "rate: up +"},
            "yaw_deg": {"type": "number", "minimum": -180, "maximum": 180, "description": "angle, scan: right +"},
            "pitch_deg": {"type": "number", "minimum": -120, "maximum": 90, "description": "angle, scan: up +"},
            "space": {"type": "string", "enum": ["frame", "earth"], "description": "angle (default frame)"},
            "on": {"type": "boolean", "description": "follow, lock, motors, digital_zoom, record, laser, ..."},
            "level": {"type": "number", "exclusiveMinimum": 0, "description": "zoom: times, current lens"},
            "rate": {"type": "number", "minimum": -100, "maximum": 100, "description": "zoom_rate"},
            "lens": {"type": "string", "enum": list(GIMBAL_LENSES), "description": "lens: the main picture"},
            "pip": {"type": "string", "enum": list(GIMBAL_LENSES), "description": "lens: the small picture"},
            "palette": {"type": "string", "enum": ["white_hot", "black_hot", "pseudo"]},
            "x": {"type": "number", "description": "track: pixel, right +; look_at: local x"},
            "y": {"type": "number", "description": "track: pixel, down +; look_at: local y"},
            "z": {"type": "number", "description": "look_at: local z"},
            "frame": {"type": "string", "enum": ["flu", "frd"], "description": "look_at: frame of x, y, z"},
            "algorithm": {"type": "string", "enum": ["auto", "person", "vehicle", "building"]},
            "mode": {"type": "string", "enum": ["auto", "manual", "center", "exit"], "description": "focus; geo_track"},
            "position": {"type": "integer", "minimum": 4090, "maximum": 49152, "description": "focus manual"},
            "speed_dps": {"type": "number", "minimum": 0.2, "maximum": 51, "description": "scan"},
            "lat": {"type": "number", "minimum": -90, "maximum": 90},
            "lon": {"type": "number", "minimum": -180, "maximum": 180},
            "alt": {"type": "number", "minimum": -6000, "maximum": 6000, "description": "geo_track, m above sea level"},
        },
        ["vehicle", "action"],
    ),
    _tool(
        "relay_gimbal_captures",
        "Photos and recording starts and stops of the aircraft's pod, newest last: seq, kind (photo | "
        "record_start | record_stop), time, the aircraft's `nav` pose, the gimbal angles, lens, zoom, laser "
        "range and the target the pod solved.",
        {"vehicle": VID, "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100}},
        ["vehicle"],
        read_only=True,
    ),
]
TOOL_NAMES = {t["name"] for t in TOOLS}

COMPACT_KEYS = (
    "id",
    "kind",
    "label",
    "autopilot",
    "armed",
    "mode",
    "landed",
    "crashed",
    "position",
    "altitude_m",
    "heading_deg",
    "model",
    "nav",
    "controller",
    "claim",
    "possession",
    "skill",
    "plan",
    "capabilities",
    "preflight",
)


def _compact(v: dict) -> dict:
    out = {k: v.get(k) for k in COMPACT_KEYS}
    out["link"] = v["link"]["state"]
    gimbal = v.get("gimbal")
    out["gimbal"] = gimbal and {  # 12 §5: the summary; relay_gimbal_status has the whole view
        k: gimbal.get(k) for k in ("kind", "link", "yaw_deg", "pitch_deg", "lens", "zoom", "recording", "photos")
    }
    out["battery"] = {k: v["battery"].get(k) for k in ("voltage", "remaining_pct", "level")}
    if v.get("course"):
        c = v["course"]
        out["course"] = {k: c.get(k) for k in ("course_id", "state", "next", "total", "elapsed_s", "best_s")}
    return out


def _dispatch(r: RelayClient, name: str, a: dict) -> Any:
    vid = a.get("vehicle")
    wait = bool(a.get("wait", True))
    if name == "relay_fleet":
        fleet = r.fleet()
        return {
            "safety_volume": fleet["safety_volume"],
            "sessions": fleet["sessions"],
            "this_session": r.session_id,
            "vehicles": [_compact(v) for v in fleet["vehicles"]],
            "alerts": [x for x in fleet["alerts"] if not x["acked"]],
        }
    if name == "relay_vehicle":
        return r.vehicle(vid)
    if name == "relay_timeline_from_record":
        return {"sequence": r.timeline_from_record(int(a["session_id"]))}
    if name == "relay_topology":
        return r.topology()
    if name == "relay_events":
        limit = int(a.get("limit", 50))
        after = a.get("after")
        # Without a cursor return the newest events; with one, the next page after it.
        batch = r.events(after=int(after or 0), limit=limit, vehicle=vid, tail=after is None)
        return {
            "last_seq": batch["last_seq"],
            "events": [
                {k: e[k] for k in ("seq", "t", "kind", "vehicle", "text_en", "data")} for e in batch["events"]
            ],
        }
    if name == "relay_claim":
        return r.claim(vid)
    if name == "relay_release_claim":
        return r.unclaim(vid)
    if name == "relay_arm":
        return r.arm(vid, confirm=a.get("confirm"))
    if name == "relay_disarm":
        return r.disarm(vid)
    if name == "relay_mode":
        return r.mode(vid, a["name"])
    if name == "relay_takeoff":
        return {
            "skill": r.takeoff(
                vid,
                alt=float(a.get("alt", 1.0)),
                wait=wait,
                confirm=a.get("confirm"),
                speed=a.get("speed"),
                settle_s=a.get("settle_s"),
            )
        }
    if name == "relay_land":
        return {"skill": r.land(vid, wait=wait)}
    if name == "relay_hold":
        return {"skill": r.hold(vid, seconds=float(a.get("seconds") or 0.0), wait=True)}
    if name == "relay_move":
        forward, right, up = (float(a.get(k) or 0.0) for k in ("forward", "right", "up"))
        extra = {k: a.get(k) for k in ("left", "down", "x", "y", "z", "frame", "speed", "settle_s")}
        return {"skill": r.move(vid, forward, right, up, wait=wait, **extra)}
    if name == "relay_yaw":
        return {"skill": r.yaw(vid, float(a["deg"]), wait=wait, frame=a.get("frame"))}
    if name == "relay_plans_builtin":
        saved: list[dict] = []
        with contextlib.suppress(Exception):  # an older backend has no saved plans
            saved = r.plans_saved()
        return {"plans": r.plans_builtin(), "saved": saved}
    if name == "relay_plan":
        if sum(a.get(k) is not None for k in ("steps", "builtin", "saved")) != 1:
            raise ValueError("give steps or builtin or saved, exactly one")
        return {
            "plan": r.plan(
                vid,
                a.get("steps"),
                name=r.session_name,
                confirm=a.get("confirm"),
                tuning=a.get("tuning"),
                builtin=a.get("builtin"),
                saved=a.get("saved"),
            )
        }
    if name == "relay_plan_tune":
        t = a.get("tuning") or {}
        return r.plan_tune(vid, climb=t.get("climb"), hover=t.get("hover"))
    if name == "relay_timeline_run":
        skill = r.timeline_run(
            vid,
            a["sequence"],
            confirm=a.get("confirm"),
            start_at=float(a.get("start_at") or 0.0),
            speed=float(a.get("speed") or 1.0),
            wait=wait,
        )
        return {"skill": skill}
    if name == "relay_timeline_edit":
        return r.timeline_edit(vid, sequence=a.get("sequence"), trim=a.get("trim"))
    if name == "relay_timeline_stop":
        return r.timeline_stop(vid)
    if name == "relay_timeline_record":
        return r.timeline_record(vid, a["action"], name=a.get("name"))
    if name == "relay_goto":
        return {
            "skill": r.goto(
                vid,
                float(a["x"]),
                float(a["y"]),
                float(a["z"]),
                yaw=a.get("yaw"),
                wait=wait,
                frame=a.get("frame"),
                speed=a.get("speed"),
                settle_s=a.get("settle_s"),
            )
        }
    if name == "relay_stop":
        return r.stop(vid)
    if name == "relay_course_start":
        return r.course_start(vid, a.get("course_id") or "cage-loop")
    if name == "relay_sticks_for":
        return {
            "skill": r.sticks_for(
                vid,
                roll=float(a.get("roll") or 0.0),
                pitch=float(a.get("pitch") or 0.0),
                yaw=float(a.get("yaw") or 0.0),
                throttle=float(a.get("throttle", 0.5)),
                seconds=float(a["seconds"]),
                wait=wait,
            )
        }
    if name == "relay_refly":
        return r.refly(
            vid,
            int(a["session_id"]),
            mode=a.get("mode") or "auto",
            speed=a.get("speed"),
            confirm=a.get("confirm"),
            wait=wait,
        )
    if name == "relay_autopilots_list":
        return r.autopilots()
    if name == "relay_firmware_identify":
        return r.firmware(vid)
    if name == "relay_twin_profiles_list":
        return {"profiles": r.twin_profiles()}
    if name == "relay_twin_profile_get":
        return r.twin_profile(a["profile"])
    if name == "relay_twin_profile_capture":
        return r.capture_twin_profile(vid, name=a.get("name"), frame=a.get("frame"), profile=a.get("profile"))
    if name == "relay_twin_start":
        added = r.start_twin(
            profile=a.get("profile"),
            pack=a.get("pack"),
            frame=a.get("frame"),
            home=a.get("home"),
            count=int(a.get("count") or 1),
        )
        return {"added": added}
    if name == "relay_twin_status":
        return r.twin(vid)
    if name == "relay_sim_frame":
        return r.set_frame(vid, **{k: a.get(k) for k in FRAME["properties"]})
    if name == "relay_frames":
        if a.get("id"):
            return r.library_frame(str(a["id"]))
        keys = ("q", "layout", "prop_min", "prop_max", "stack", "motor", "open_only")
        return r.library_frames(**{k: a[k] for k in keys if a.get(k) is not None})
    if name == "relay_gimbal_status":
        return r.gimbal(vid)
    if name == "relay_gimbal_control":
        return r.gimbal_do(vid, a["action"], **{k: a.get(k) for k in GIMBAL_PARAMS})
    if name == "relay_gimbal_captures":
        return r.gimbal_captures(vid, limit=int(a["limit"]) if a.get("limit") else None)
    raise KeyError(name)


def _tools() -> list[Tool]:
    return [
        Tool(
            t["name"],
            t["description"],
            t["inputSchema"]["properties"],
            t["inputSchema"]["required"],
            (lambda r, a, n=t["name"]: _dispatch(r, n, a)),
            t["annotations"]["readOnlyHint"],
            t["annotations"]["destructiveHint"],
        )
        for t in TOOLS
    ]


class Server(McpServer):
    def __init__(self, base: str, name: str, out=None, operator_token: str | None = None) -> None:
        super().__init__(
            base,
            name,
            server_name=SERVER_NAME,
            title="ANet Relay",
            instructions=INSTRUCTIONS,
            tools=_tools(),
            operator_token=operator_token,
            out=out,
        )
        self.level: str | None = None  # last level read from Relay

    def flight_level(self) -> str:
        """``sticks`` or ``full`` from GET /settings; a Relay without the setting flies everything (``full``);
        when Relay cannot be reached, the last level read (``sticks``, the default, before the first read)."""
        try:
            settings = self.relay.settings()
        except (RelayError, OSError) as exc:
            log(SERVER_NAME, f"could not read the agent flight level: {exc}")
            return self.level or "sticks"
        level = settings.get("agent_flight_level") if isinstance(settings, dict) else None
        self.level = level if level in ("sticks", "full") else "full"
        return self.level

    def list_tools(self) -> list[dict]:
        if self.flight_level() == "full":
            return self.listing
        return [t for t in self.listing if t["name"] in STICKS_TOOL_NAMES]

    def current_instructions(self) -> str:
        return STICKS_INSTRUCTIONS if self.flight_level() == "sticks" else INSTRUCTIONS


def main(argv: list[str] | None = None) -> int:
    return run_main("anet-relay-mcp", "ANet Relay MCP server (stdio)", "mcp", Server, argv)


if __name__ == "__main__":
    raise SystemExit(main())
