// Package the desktop app for one platform on the host architecture.
//   node scripts/dist.mjs mac|linux|win [--prebuilt] [--arch arm64|x64] [--edition light|full]
// Editions (15 §8): light carries a few airframe models and downloads the others one at a time; full carries
// every model of vehicles/frames/archive and is named ANet-Relay-<ver>-full-<os>-<arch>.<ext>.
// Without --prebuilt the web interface and the frozen backend are built first. The
// backend is a native PyInstaller build, so each architecture is packaged on its own
// machine (or CI runner); --arch only overrides the label for unusual hosts.
import fs from "node:fs";
import path from "node:path";

import { bin, fail, log, ROOT, run } from "./lib.mjs";

// Models of the light edition, next to the two inside the backend (pragma-5, forty-x8): one per size class.
const LIGHT_MODELS = ["bug-knight-2", "cine-50", "mark4", "mark5", "chimera", "warhammer-10"];

const platform = process.argv[2];
const FLAGS = { mac: "--mac", linux: "--linux", win: "--win" };
if (!FLAGS[platform]) fail("usage: node scripts/dist.mjs mac|linux|win [--prebuilt] [--arch arm64|x64]");

const archIndex = process.argv.indexOf("--arch");
const arch = archIndex > 0 ? process.argv[archIndex + 1] : process.arch;
if (!["arm64", "x64"].includes(arch)) fail(`unsupported architecture: ${arch}`);

const editionIndex = process.argv.indexOf("--edition");
const edition = editionIndex > 0 ? process.argv[editionIndex + 1] : "light";
if (!["light", "full"].includes(edition)) fail(`unknown edition: ${edition}`);

if (!process.argv.includes("--prebuilt")) {
  run(process.execPath, ["scripts/build-web.mjs"]);
  run(process.execPath, ["scripts/build-backend.mjs"]);
}
// The Copilot bundle is cheap and must match the sources, so it is always rebuilt.
run(process.execPath, ["scripts/build-copilot.mjs"]);

stageModels(edition);
const name = "ANet-Relay-${version}-full-${os}-${arch}.${ext}";
const naming = edition === "full" ? [`-c.artifactName=${name}`, `-c.nsis.artifactName=${name}`] : [];
run(bin("electron-builder"), ["--config", "electron-builder.yml", FLAGS[platform], `--${arch}`, "--publish", "never", ...naming]);

/** build/framelib/<id>/model.glb for this edition (electron-builder.yml extraResources -> resources/framelib). */
function stageModels(which) {
  const archive = path.join(ROOT, "vehicles", "frames", "archive");
  const out = path.join(ROOT, "build", "framelib");
  fs.rmSync(out, { recursive: true, force: true });
  fs.mkdirSync(out, { recursive: true });
  const ids = which === "full" ? fs.readdirSync(archive).filter((id) => fs.existsSync(path.join(archive, id, "model.glb"))) : LIGHT_MODELS;
  let bytes = 0;
  for (const id of ids) {
    const src = path.join(archive, id, "model.glb");
    if (!fs.existsSync(src)) fail(`vehicles/frames/archive/${id}/model.glb is missing`);
    fs.mkdirSync(path.join(out, id), { recursive: true });
    fs.copyFileSync(src, path.join(out, id, "model.glb"));
    bytes += fs.statSync(src).size;
  }
  fs.writeFileSync(path.join(out, "edition.json"), `${JSON.stringify({ edition: which, models: ids.sort() }, null, 1)}\n`);
  log(`airframe models (${which}): ${ids.length}, ${(bytes / 1048576).toFixed(1)} MB`);
}
