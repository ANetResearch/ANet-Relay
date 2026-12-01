// Public surface of the API layer. Import types and helpers from '@/api', never from the generated file.
export type { Fleet, Vehicle, Alert, Hello, Health, ErrorBody, FlightHealthView, HealthItem } from './types'
// bench procedures (WP-B)
export type { ProcedureCatalogue, ProcedureEntry, ProcedureRun, ProcedureStep, ProcedurePrompt, ProcedureMetric, ProcedureFinding, ProcedureSuggestion, ProcedureBrief, TestRuns, TestRunSummary } from './types'
export type { ProcedureOptions } from './rest'
export type { RelayEvent, EventKind } from './events'
export { PROCEDURE_EVENTS, isProcedureEvent } from './events'
// LAN arena (05 §7.5, WP-D)
export type { ArenaView, ArenaMatch } from './types'
// WP-2a: simulator airframe defects (06 §4)
export type { SimAirframe, AirframeParams, AirframeRef } from './types'
export type { AirframeBody } from './rest'
// WP-1 / WP-3: onboard programs (06 §2, §3.1)
export type { Program, ProgramSummary, ProgramRevision, Validation as ProgramValidation, ValidationProblem, TestResults as ProgramTestResults, TestResult as ProgramTestResult, ProgramLog, ProgramLogLine, ProgramRunView } from './types'
export { api, request, setTransport, httpTransport, RelayApiError, toApiError } from './rest'
export type { RestTransport, Method, Auth, StickFrame, PossessInput, Ok, SkillName, PlanAction, PlanStep, PlanTuning } from './rest'
export { env, readEnv, setEnv, normalizeApiBase, streamUrlFor } from './env'
export type { RelayEnv, RelayBridge, BackendState, BackendStateName, MenuAction, MenuEvent, FixtureName, CopilotApi, CopilotConfig, CopilotThinking, CopilotUsage, CopilotRunOutcome, CopilotConfigInput, CopilotEvent, CopilotKeyStorage, CopilotToolScope, CopilotWindowAction, CopilotWindowState, RelayCopilotBridge, RelayAppBridge, AppWindowAction, AppWindowState, AppScreenshot } from './env'
export { RelayStream, parseMessage, backoffDelay, STICKS_MIN_INTERVAL_MS } from './ws'
export type { StreamState, StreamHandlers, SocketLike, SocketFactory, UiCommandMessage } from './ws'
export { stream, installStream, sendSticks, cancelSticks, sendJson } from './stream'
export type { StickSink } from './stream'
// 11: firmware twins (packs, identity, profiles, twin details, frames)
export type { AutopilotPacks, AutopilotPack, VehicleFirmware, FirmwareIdentity, FirmwareMatch, FirmwareCandidate, FirmwareInfo, TwinProfiles, TwinProfileSummary, TwinProfile, TwinFrame, TwinHome, ExcludedParam, SimTwin, SimFirmware, SimFrame, SimFrameView, TwinFrameView } from './types'
export type { FrameBody, HomeBody, TwinCaptureBody, TwinProfilePatch } from './rest'
// 11 §7: USB serial link and PX4 hardware in the loop
export type { SerialPort, SerialPorts, SerialBaud, SerialLinkView, SerialUsb, HitlState, HitlStep, HitlStepKey, HitlStepState, HitlAction, HitlStatus, HitlBackup, HitlChange, HitlMismatch, HitlRun, HitlError, HitlPose, HitlFirmware, VehicleHitl, VehicleHitlRef, VehicleLinkExt } from './hitl'
export { linkKind, serialOf, hitlOf } from './hitl'
// v0.6.0 (12): models, control frames, the gimbal pod, ready-made plans
export type { GimbalView, GimbalTracking, GimbalLaser, NavView } from './types'
export type { RequestFrame, BuiltinPlan, SavedPlan, GimbalCapture, LibraryFrame } from './rest'
