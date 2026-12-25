import { describe, expect, setDefaultTimeout, test } from "bun:test";
import { execFileSync } from "child_process";
import { mkdtempSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join, resolve } from "path";
import { RenderRefusal, detectSyncOffset, insideAny, main, parseArgs, prepare, readScript, repoRoots } from "./render-walkthrough";
import { SKEW_MS, VP8, fixtureSteps, makeFixture } from "./make-fixture";
import { buildTimeline, masksAt } from "../renderer/src/projects/walkthrough-video/timeline";

// These tests run real encoders, probes and browsers. The limit stops one that hangs and times nothing: on a Mac
// busy with other work, a test that takes 2 s needed more than 45.
setDefaultTimeout(300_000);

function captureFolder(overrides: Record<string, unknown> = {}): string {
  const run = mkdtempSync(join(tmpdir(), "walkthrough-test-"));
  mkdirSync(join(run, "shots"));
  for (const step of fixtureSteps) writeFileSync(join(run, step.shot!), "png");
  writeFileSync(join(run, "video.webm"), "webm");
  writeFileSync(join(run, "steps.json"), JSON.stringify(fixtureSteps));
  writeFileSync(
    join(run, "capture.json"),
    JSON.stringify({ version: 1, walk: "w", env: "local", title: "T", startedAt: "2026-10-05T00:00:00Z", viewport: { w: 1440, h: 900 }, status: "passed", ...overrides }),
  );
  return run;
}

// A capture whose recording shows a dark splash (1-2 s) that gives way to a light page before the
// real marker: black from 4.0 s, white at 4.2 s. With sync.tMs 4200 the true offset is 0. One step
// is recorded at 5000-7000 ms, and a mask is declared for exactly that time.
function splashRun(syncMs = 4200): string {
  const run = mkdtempSync(join(tmpdir(), "walkthrough-splash-"));
  const dark = [[1, 2], [4, 4.2]].map(([from, to]) => `drawbox=x=0:y=0:w=320:h=240:color=black:t=fill:enable='between(t,${from},${to - 0.01})'`).join(",");
  execFileSync("ffmpeg", ["-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=white:s=320x240:d=9:r=25", "-vf", dark, ...VP8, join(run, "video.webm")]);
  const step = (id: string, startMs: number, endMs: number) => ({ id, caption: `Step ${id}`, kind: "action", startMs, endMs, clicks: [], shot: null });
  writeFileSync(join(run, "steps.json"), JSON.stringify([step("open", 5000, 7000), step("result", 7200, 9000)]));
  writeFileSync(join(run, "capture.json"), JSON.stringify({
    version: 1, walk: "w", env: "local", title: "T", startedAt: "2026-10-05T00:00:00Z", viewport: { w: 320, h: 240 }, status: "passed",
    sync: { tMs: syncMs }, masks: [{ box: { x: 10, y: 10, w: 100, h: 40 }, fromMs: 5000, toMs: 7000 }],
  }));
  return run;
}

describe("prepare", () => {
  test("a passed capture yields chapters next to the output", () => {
    const run = captureFolder();
    const prepared = prepare(run);
    expect(prepared.out).toBe(join(run, "walkthrough.mp4"));
    expect(prepared.chaptersPath).toBe(join(run, "chapters.txt"));
    expect(prepared.chaptersText.split("\n")[0]).toBe("0:02  Open the form");
  });

  test("a failed walk never renders", () => {
    const run = captureFolder({ status: "failed", failedStep: "save" });
    expect(() => prepare(run)).toThrow(RenderRefusal);
    expect(() => prepare(run)).toThrow(/at step "save"/);
  });

  test("a missing shot is refused", () => {
    const run = captureFolder();
    writeFileSync(join(run, "steps.json"), JSON.stringify([{ ...fixtureSteps[0], shot: "shots/nope.png" }]));
    expect(() => prepare(run)).toThrow(/shots\/nope.png is missing/);
  });

  test("an output inside this repo is refused, and so is a capture folder inside it", () => {
    const roots = repoRoots();
    const run = captureFolder();
    const inRepo = join(roots[roots.length - 1], "tiles", "x", "walkthrough.mp4");
    expect(() => prepare(run, inRepo, roots)).toThrow(/inside this repo/);
    expect(insideAny(resolve(import.meta.dir), roots)).toBe(true);
    expect(insideAny(run, roots)).toBe(false);
  });
});

describe("parseArgs", () => {
  test("unknown, duplicate and incomplete options cannot be silently ignored", () => {
    for (const argv of [["/run", "--unknown"], ["/run", "--out"], ["/run", "--out", "--stills"],
      ["/a", "/b"], ["/run", "--out", "/a", "--out", "/b"], ["/run", "--speed", "NaN"]])
      expect(() => parseArgs(argv)).toThrow(RenderRefusal);
  });
  test("the folder is found with or without --out, before or after it", () => {
    expect(parseArgs(["/run"])).toMatchObject({ run: "/run", out: undefined, dryRun: false });
    expect(parseArgs(["/run", "--out", "/x.mp4"])).toMatchObject({ run: "/run", out: "/x.mp4", dryRun: false });
    expect(parseArgs(["--out", "/x.mp4", "/run", "--dry-run"])).toMatchObject({ run: "/run", out: "/x.mp4", dryRun: true });
    expect(parseArgs(["--calibration-ms", "-250", "/run"])).toMatchObject({ run: "/run", calibrationMs: -250 });
  });
});

describe("final render validation", () => {
  test("checked evidence omissions are refused by every valid argument ordering", async () => {
    const run = captureFolder();
    const step = { ...fixtureSteps[0], focus: [], targets: {
      total: { boxes: [{ x: 10, y: 10, w: 100, h: 30 }], fromMs: fixtureSteps[0].startMs, toMs: fixtureSteps[0].endMs },
    }, evidence: { total: { kind: "dollarMinor", expected: 200000 } } };
    writeFileSync(join(run, "steps.json"), JSON.stringify([step]));
    expect(() => prepare(run)).toThrow(/omits checked evidence/);
    expect(await main([run, "--dry-run"])).toBe(3);
    expect(await main(["--dry-run", run])).toBe(3);
  });

  test("a layout preset is selectable at the command line without a configuration file", async () => {
    const run = captureFolder();
    const before = readdirSync(run, { recursive: true });
    // The composition alone must reach a complete plan: no file, no brand, no cover flag.
    expect(await main(["--dry-run", run, "--layout", "screen-first"])).toBe(0);
    expect(await main(["--dry-run", run, "--layout", "studio-sand", "--cover"])).toBe(0);
    expect(await main(["--dry-run", run, "--layout", "not-a-layout"])).toBe(3);
    expect(readdirSync(run, { recursive: true })).toEqual(before);
  });

  test("narrated dry-run does not fetch, load voice credentials or write files", async () => {
    const run = captureFolder();
    const before = readdirSync(run, { recursive: true });
    const previous = globalThis.fetch;
    let calls = 0;
    globalThis.fetch = Object.assign(async () => { calls++; throw Error("Provider call forbidden"); }, { preconnect: previous.preconnect });
    try {
      expect(await main(["--dry-run", run, "--narrate", "--voice-profile", "missing-test-profile"])).toBe(0);
      expect(calls).toBe(0);
      expect(readdirSync(run, { recursive: true })).toEqual(before);
    } finally { globalThis.fetch = previous; }
  });
});

describe("conversational script", () => {
  test("narration notices require a separate opt-in", () => {
    expect(parseArgs(["/run", "--narrate"]).narrationNotice).toBe(false);
    expect(parseArgs(["/run", "--narrate", "--narration-notice"]).narrationNotice).toBe(true);
    expect(() => parseArgs(["/run", "--narration-notice", "--narration-notice"])).toThrow(/Duplicate/);
  });
  test("--script takes a path and implies --narrate", () => {
    expect(parseArgs(["/run", "--script", "/s.json"])).toMatchObject({ run: "/run", script: "/s.json", narrate: true });
    expect(parseArgs(["--script", "/s.json", "/run"])).toMatchObject({ run: "/run", narrate: true });
    expect(parseArgs(["/run"])).toMatchObject({ script: undefined, narrate: false });
  });

  test("--speed takes a number, and is left to the default otherwise", () => {
    expect(parseArgs(["/run", "--narrate", "--speed", "1.15"])).toMatchObject({ run: "/run", speed: 1.15 });
    expect(parseArgs(["--speed", "0.9", "/run"])).toMatchObject({ run: "/run", speed: 0.9 });
    expect(parseArgs(["/run"]).speed).toBeUndefined();
  });

  test("a script inside this repo is refused: it is run material", () => {
    const roots = repoRoots();
    const inRepo = join(roots[roots.length - 1], "tiles", "x", "script.json");
    expect(() => readScript(inRepo, fixtureSteps, roots)).toThrow(RenderRefusal);
    const outside = join(captureFolder(), "narration.conversational.json");
    writeFileSync(outside, JSON.stringify({ intro: "Hi.", steps: { open: "Let's open it." } }));
    expect(readScript(outside, fixtureSteps, roots)).toEqual({ intro: "Hi.", steps: { open: "Let's open it." } });
  });

  test("an opening line lengthens the title card, and the chapters follow", () => {
    const run = captureFolder();
    expect(prepare(run, undefined, repoRoots(), undefined, { titleMs: 6000 }).chaptersText.split("\n")[0]).toBe(
      "0:06  Open the form",
    );
  });
});

describe("sync flash", () => {
  test("a capture declaring a sync marker cannot silently render with an unknown offset", () => {
    const run = captureFolder({ sync: { tMs: 500 } });
    expect(() => prepare(run)).toThrow(/ffprobe could not decode/);
    expect(prepare(run, undefined, repoRoots(), 0).calibrationSource).toBe("argument");
  });

  test("the skew between the capture clock and the recording is measured and taken off", () => {
    const run = makeFixture(mkdtempSync(join(tmpdir(), "walkthrough sync 中文 ' -")));
    const offset = detectSyncOffset(join(run, "video.webm"), SKEW_MS + 400)!;
    expect(Math.abs(offset + SKEW_MS)).toBeLessThanOrEqual(40); // one frame at 25 fps
    const prepared = prepare(run);
    expect(prepared.calibrationSource).toBe("sync flash");
    expect(prepared.chaptersText.split("\n")[0]).toBe("0:02  Open the form");
    expect(prepare(run, undefined, repoRoots(), 0).calibrationSource).toBe("argument");
  });

  test("sync diagnostics distinguish unreadable media from absent recorded marker", () => {
    const reasons: string[] = [];
    expect(() => detectSyncOffset('/nonexistent/video.webm', 400, reason => reasons.push(reason))).toThrow(RenderRefusal);
    expect(reasons[0]).toContain('ffprobe could not decode');
    const run = captureFolder({ sync: { tMs: 400 } });
    const blank = join(run, 'blank.webm');
    require('child_process').execFileSync('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', 'color=white:s=64x64:d=1', '-c:v', 'libvpx', blank]);
    expect(detectSyncOffset(blank, 400, reason => reasons.push(reason))).toBeNull();
    expect(reasons[1]).toContain('ffprobe completed');
    require('fs').copyFileSync(blank, join(run, 'video.webm'));
    expect(() => prepare(run)).toThrow(/Could not find the recorded sync marker/);
  });

  test("a dark screen that turns light before the marker is not the marker: the transition the capture logged is", () => {
    const run = splashRun();
    expect(Math.abs(detectSyncOffset(join(run, "video.webm"), 4200)!)).toBeLessThanOrEqual(40); // one frame at 25 fps
    const prepared = prepare(run);
    expect(prepared.calibrationSource).toBe("sync flash");
    expect(Math.abs(prepared.calibrationMs)).toBeLessThanOrEqual(40);
  });

  test("with a dark screen before the marker, a mask still covers the recording time it was declared for", () => {
    // Per output frame: the recording time on screen, and whether the mask declared for
    // 5000-7000 ms is drawn. No frame from inside that range may be shown without it.
    const run = splashRun();
    const prepared = prepare(run);
    const { masks } = JSON.parse(readFileSync(join(run, "capture.json"), "utf8"));
    const timeline = buildTimeline(prepared.steps);
    const tick = 1000 / timeline.fps;
    const shown = { masked: [] as number[], bare: [] as number[] };
    for (const s of timeline.segments) for (let f = s.fromFrame; f < s.fromFrame + s.frames; f++) {
      const videoMs = Math.round(s.srcStartMs / tick) * tick + (s.freeze ? 0 : (f - s.fromFrame) * tick * s.speed);
      shown[masksAt(timeline, masks, f, prepared.calibrationMs).length ? "masked" : "bare"].push(Math.round(videoMs));
    }
    expect(shown.bare.filter((ms) => ms > 5100 && ms < 6900)).toEqual([]);
    expect(Math.min(...shown.masked)).toBeGreaterThanOrEqual(4900);
    expect(Math.min(...shown.masked)).toBeLessThanOrEqual(5100);
    expect(Math.max(...shown.masked)).toBeGreaterThanOrEqual(6600);
  });

  test("an offset no real recording has is refused with what was found, and a given offset is still taken", () => {
    // The marker the capture logged at 7000 ms is not in the recording; its nearest change is 2.8 s away.
    const run = splashRun(7000);
    let message = "";
    try { prepare(run); } catch (error) { message = (error as Error).message; }
    expect(message).toMatch(/logged its sync marker at 7000 ms/);
    expect(message).toMatch(/nearest black-to-white change in the recording is at 4[12]\d\d ms/); // 4200, give or take a frame
    expect(message).toMatch(/1500 ms/);
    expect(message).toMatch(/--calibration-ms/);
    expect(prepare(run, undefined, repoRoots(), -2800)).toMatchObject({ calibrationMs: -2800, calibrationSource: "argument" });
  });

  test("the render manifest records the offset used and where it came from", async () => {
    const drawsNothing = (async (request: { out: string }) => { writeFileSync(request.out, "not a video"); }) as unknown as Parameters<typeof main>[1];
    const manifest = async (run: string, ...args: string[]) => {
      expect(await main([run, ...args], drawsNothing)).toBe(0);
      const { calibrationMs, calibrationSource } = JSON.parse(readFileSync(join(run, "render-manifest.json"), "utf8"));
      return { calibrationMs, calibrationSource };
    };
    const log = console.log;
    console.log = () => {};
    try {
      const flash = await manifest(splashRun());
      expect(flash.calibrationSource).toBe("sync flash");
      expect(Math.abs(flash.calibrationMs)).toBeLessThanOrEqual(40);
      expect(await manifest(captureFolder({ calibrationMs: -250 }))).toEqual({ calibrationMs: -250, calibrationSource: "capture.json" });
      expect(await manifest(captureFolder({ calibrationMs: -250 }), "--calibration-ms", "120")).toEqual({ calibrationMs: 120, calibrationSource: "argument" });
      expect(await manifest(captureFolder())).toEqual({ calibrationMs: 0, calibrationSource: "none" });
    } finally { console.log = log; }
  });

  test("missing ffprobe fails explicitly instead of looking like a missing marker", () => {
    const emptyPath = mkdtempSync(join(tmpdir(), "walkthrough-no-tools-"));
    const modulePath = join(import.meta.dir, "render-walkthrough.ts");
    const source = `import { detectSyncOffset } from ${JSON.stringify(modulePath)};
      try { detectSyncOffset("fixture.webm", 400); process.exit(1); }
      catch (error) { console.log(error.message); process.exit(error.message.includes("ffprobe could not start") ? 0 : 2); }`;
    const result = require("child_process").spawnSync(process.execPath, ["-e", source], {
      env: { ...process.env, PATH: emptyPath }, encoding: "utf8",
    });
    expect(result.status).toBe(0);
    expect(result.stdout).toContain("Install FFmpeg including ffprobe");
  });
});
