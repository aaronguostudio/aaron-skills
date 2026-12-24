# Changelog

## 1.7.0 — 2026-12-23

- Shape answers in one short reply of 500 words at most: what it understood, the
  numbered decisions only you can make, and the defaults it is going ahead with.
  Requests with a screen get a prototype you can click. The five-section proposal
  page is no longer the default; ask for it when you want one.
- Capture no longer records a write walk again when the session is found signed
  out after a step has run. The capture fails, names the last step that ran and
  keeps its run folder. Read-only walks are still recorded again.
- Film takes the sync marker nearest its logged time, so an application that
  starts dark and turns light no longer shifts captions, highlights and masks. An
  offset beyond 1500 ms is refused with an explanation.
- Build describes how to hand part of a build to another agent, and Verify how to
  weigh the checks that come back with it.
- Review this update within the `demo-1.2` compatibility epoch.

## 1.6.0 — 2026-12-17

- Keep personal instructions for each of the seven skills in your home folder.
  Run `aaron-demo preferences` to list the files. Repeating `preferences init`
  preserves your edits. See [how to migrate local edits](docs/updates.md#personal-preferences).
- Film offers local voices, existing cloud accounts, compatible speech servers,
  imported audio and silence on first use. It reuses your saved narrator.
- When connecting an OpenAI-compatible speech server in the setup wizard, choose
  keyless access, a dedicated key or explicit reuse of an environment key.

## 1.5.0 — 2026-12-17

- Film starts new free US English narration with Kokoro Heart. Existing profiles,
  British English defaults, imported clips and silent renders stay unchanged.
- Check the machine with `aaron-demo voice options`. Choose Qwen Aiden to set up
  a local English narrator on Apple silicon or Windows x64. Setup finds or
  provisions Python, installs isolated dependencies and verifies the model files.
  This optional download is separate from the review-required Demo update.

## 1.4.0 — 2026-12-14

- Build and Verify now check opposite cases and unaffected neighbors on every
  software feature, and prove that the intended assertions catch a realistic fault.
- Run a local Python 3.11+ helper with `--feature` to check the case mapping,
  replay protected probes on isolated inputs and see unresolved gaps. Project
  test tools remain supported. The included example uses synthetic data.
- Keep all seven skill names and the existing runtime. Review this workflow
  update within the `demo-1.2` compatibility epoch.

## 1.3.0

- Connect a local agent to a Demo Studio team, resolve its approved Film template and reuse a pinned release offline.
- Give Deliver a fixed shape for messages that ask the receiver to do something: every ask in one numbered list under a short opener, a picture or a named placeholder for visible work, reasons last, and a standard-library check to run before handing it over.
- Let Shape's proposal page choose one of three section presets (feature, system change, process change), keep one line per requirement and next step with detail in disclosures, write each frame's first state in the HTML so a viewer without scripts still shows it, open the canvas on a readable first frame, gloss every identifier once, render the page in a browser already on the machine before delivery, and check the page with a standard-library script.

## 1.2.0 — 2026-11-03

- Render Film locally with HyperFrames for videos, previews and covers while preserving capture and presentation contracts.
- Include the configured capture viewport, cover and aspect choices, dense-caption preview and improved JPEG still quality.
- Require review for this renderer migration and start the `demo-1.2` compatibility epoch.

## 1.1.1 — 2026-11-03

- Increase exported JPEG still quality to reduce compression artifacts around masks; retain the existing mask validation thresholds.

## 1.1.0 — 2026-11-03

- Offer purpose and aspect ratio, cover previews and independent body layout choices before full production, while reusing explicitly approved series choices.
- Allow an even, bounded capture viewport and render a dense-caption preview alongside the representative body frame. Existing configurations keep their defaults.
- Include previously merged Film additions: optional evidence-preserving camera, context callouts and command-line layout selection.
- Mark this workflow update for review in the existing `demo-1.0` compatibility epoch.

## 1.0.1 — 2026-10-26

- Retain executable check commands, inspected inputs/revisions, outcomes and
  material failures or skips; distinguish build, unit and visual evidence.
- Compare changed interfaces with the accepted design and relevant before state
  under comparable conditions, viewing rendered pixels before claiming visual
  review. Attribute findings to concrete source evidence and
  distinguish introduced defects from inherited issues and optional polish.
- Consolidate duplicate findings, repair evidenced bug classes within scope and
  reassess repeated reviews that stop converging.
- Add a bounded paired evaluation with synthetic defect, clean-change, repair and
  report controls. Keep human effort separate from model/CI elapsed time; no
  general speed or quality improvement is claimed.
- Preserve the seven-skill installation and media runtime. Keep this instruction
  behavior update review-required in the existing `demo-1.0` compatibility epoch.

## 1.0.0 — 2026-10-26

- Include all seven skills in standard setup: Shape, Build, Verify, Capture,
  Film, Deliver and Share, retaining their existing invocation IDs.
- Release Build for usable artifacts in existing project workflows, Verify for
  scoped inspection/repair/rechecks, and Deliver for recipient communication,
  release notes and actual files/access. No skill requires a fixed pipeline.
- Check promised regeneration from recipient files and declared dependencies;
  keep unavailable historical evidence unverified rather than substituting a
  new baseline. Preserve Share as optional copyable media packaging.
- Include Shape’s inspectable proposal template and standalone instructions.
- Preserve local Demo capture, rendering, masks and `aaron-demo` commands. Safely
  retire only managed registrations when rolling back to a smaller skill set;
  user changes stop activation and remain preserved.
- Align the English/Chinese website and READMEs with the complete installation.
- Update the renderer’s transitive `fast-uri` lock to 3.1.9; dependency audits
  report no known vulnerabilities in the checked installed package sets.
- Require explicit review in the new `demo-1.0` compatibility epoch. Synthetic
  checks and packaged instructions do not establish universal model quality,
  real connector compatibility or customer acceptance.

## 0.6.1 — 2026-10-26

- Release optional masking with a codec-aware installed media check. Verify every
  lossless PNG mask pixel, and verify H.264/JPEG interiors separately from edge
  ringing. Missing masks and interior holes still fail; diagnostics identify the
  image and sample region.
- The v0.6.0 tag remains an unpublished candidate: Windows acceptance caught the
  original smoke check treating compressed edges as lossless pixels.

## 0.6.0 — 2026-10-26 (unpublished candidate)

- Add optional solid pixel masks to passed captures. Revise, replace or remove
  masks offline while retaining original media, evidence and provenance.
- Burn masks into videos, body previews and rendered stills through the same
  screen transform, including calibrated playback, holds, waits and gaps.
- Let Capture, Film and Share use the audience, relevant project rules and user
  corrections without routine privacy questions or a separate masking approval.
  Internal, mock and ordinary Dev demos normally proceed unchanged.
- Use rendered stills for masked Share pages. Raw recordings, screenshots,
  manifests and text/audio remain separate working material; pixel masking does
  not automatically sanitize them. Automatic detection, blur and tracking are
  not included.
- Add shared Python/JS contract cases, timing and revision regressions, installed
  pixel/Share checks and ten prompted agent decision cases. Model classification
  results do not establish native discovery or end-to-end autonomous execution.
- Treat this minor update as review-required in the new `demo-0.6` epoch.

## 0.5.1 — 2026-10-24

- Use the macOS system PEM bundle when Python has no CA certificates, while
  retaining TLS verification and honoring explicit organization CA settings.
- Shrink cover titles before splitting Latin words, retaining natural CJK
  wrapping and emergency wrapping for exceptionally long identifiers.
- Wait for real black/white screencast frames before completing recording
  calibration. A cold recorder can otherwise start after a fixed marker delay
  and leave a passed capture that the renderer cannot synchronize.
- Add a versioned synthetic first-use benchmark with a fresh child profile,
  isolated setup, no-account choices, named voice selection, private credential
  storage, cover/body previews, imported/narrated output and cache reuse.
- Run the scripted onboarding gate in the three-platform CI matrix and provide
  an opt-in native-agent task with independent artifact scoring. Keep real
  provider access/voice quality and human novice acceptance explicitly separate.

## 0.5.0 — 2026-10-24

- Add version reporting and daily background stable-release checks. Explicitly
  compatible patches in the same major/minor series and compatibility epoch can
  install automatically; larger changes show a summary and require acceptance.
- Add per-installation compatible/notify/off policies, snoozed reminders, and
  rollback to a verified retained runtime. Rollback pauses automatic installation.
- Keep running capture/render commands on their original runtime; protect local
  edits, custom paths and uninstall intent, and report failed checks as unknown.
- Publish checksum-bound update assets from committed main releases and exercise
  automatic update, review-only changes, offline checks and rollback in CI.
- Existing installations need setup once to acquire the updater. No hosted
  service or narration account is required for version management.

## 0.4.1 — 2026-10-21

- Fix the POSIX setup check rejecting installed Node 22+ because a boolean was
  passed to `process.exit`; exercise the prerequisite check with real Node.
- Distinguish missing Chromium executables from display-related launch failures.
  Explain desktop/Xvfb requirements for first-session sign-in and headed capture;
  add an advisory Linux display warning to doctor and headless/CI setup guidance.
- Omit default presentation brand names and placeholder marks. Preserve explicitly
  configured customer branding and the opt-in v2 monogram fallback.

## 0.3.1 — 2026-10-21

- Confirm cover, opening/outro, video-body layout and company logo/colors as
  separate choices before new narration or a full render. Recommend native video
  with a bottom caption bar for internal updates and training.
- Show actual cover/body still previews and preserve the accepted configuration
  and decisions. Reuse approved series and unchanged visuals for audio-only
  revisions without redundant questions.
- Route passed Capture runs through Film’s presentation checkpoint, with a
  documented designed-cover/plain-body configuration. This is an agent workflow;
  renderer validation does not establish user acceptance.

## 0.3.0 — 2026-10-20

- Add six matched cover/video treatments and two unframed options: native video
  with a short bottom caption, or a modest transcript band. Keep the application
  large and reuse the passed capture for presentation changes.
- Publish a bilingual video-layout collection with playable fictional Forma
  examples, scene previews, matched opening covers and copyable agent briefs.
- Add explicit v2 brand provenance, light/dark logo variants, theme inheritance,
  readable text contrast and media validation before rendering. Preserve v1
  defaults and the eight additional composition presets for training and notes.
- Preview a body frame and cover without synthesizing narration; map highlights
  and cursor positions through the same uncropped recording geometry.

## 0.2.0 — 2026-10-19

- Add 32 reusable presentation-cover presets with clean artwork and editable
  title, subtitle, Logo, presenter, date and palette. Export standalone PNG/WebP
  covers and reuse the same configuration for video openings.
- Let Film recommend a small visual shortlist from the content and brand; users
  choose in the conversation or browse the bilingual website gallery, customize
  a preview and copy a brief back to their agent. Runtime rendering works offline.

- Accept ordinary commit emails and GitHub merge identities without rewriting
  history; retain reachable-history privacy checks and independent secret scans.
- Verify both FFmpeg tools before CI media tests, retry incomplete Windows
  dependency installation, and refuse missing/broken ffprobe explicitly instead
  of reporting a missing sync marker. Required sync tests no longer silently skip.

- Preserve npm manager shim dispatch, add Cursor skill registration and isolated
  coexistence guidance, and distinguish an activated runtime from a failed smoke
  check with a usable retry command.
- Reveal and settle controls before recording clicks, including nested scrollers
  and sticky headers; identify failing focus matches while retaining grouped
  highlights. Keep wide wordmark logos readable within bounded presentation slots.
- Align host validation documentation, initial UI state, telemetry exceptions and
  one-time narration setup. Route legacy guided-demo documentation to the shared
  recorder helpers and improve synchronization-probe diagnostics.

- Add short website video showcases for a public blog and a fictional signed-in
  review flow, with three independent presentation/explanation recipes, generic
  English AI narration, captions, and read-only CDN delivery checks. Preserve
  frozen benchmarks and keep raw recordings, sessions and personal profiles out
  of source control.
- Present Aaron Skills as a collection of senior-engineer workflows and tools,
  with Demo as the first bundle; add an English/Chinese overview and setup.
- Add a shared platform layer, Ubuntu 24.04 and native Windows x64 installation,
  commands, private state, rendering and recovery while retaining macOS behavior.
- Use native Windows launchers, transactional managed skill copies, NTFS DACLs
  and Windows locks; no WSL, Bash or symlink privileges required by the runtime.
- Validate real Windows 11 ordinary-user and macOS workflows, Ubuntu container
  workflows, Unicode/spaced paths, revision integrity, playback, clipboard,
  synthetic sign-in/session reuse, repair and uninstall. Add three-platform CI.
- Keep runtime acceptance separate from new native LLM-host certification.

## 0.1.0 — 2026-10-17

- Demo Capture, Walkthrough Video and Paste Ready Update share a local toolkit.
- Exact business-field assertions and saved evidence geometry support checked
  highlights and offline caption/highlight revisions without replaying writes.
- Final rendering validates evidence coverage regardless of CLI option order;
  dry-run never calls narration providers or writes output files.
- macOS setup supports Codex and Claude Code registration, doctor, public smoke,
  repair and managed-link uninstall. User data and unrelated tools are preserved.
- Runtime dependencies are pinned, including Remotion 4.0.536. Explicit source
  export prepares a separate public history with privacy and secret-scan gates.
- Shared deterministic checks, TypeScript validation and CI configuration cover
  the public implementation. Further OS/harness/provider support is Phase 2.
