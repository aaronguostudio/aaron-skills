---
name: build-delivery
description: Carry an understood request into a usable application, website, presentation or document using the user's existing engineering or authoring workflow. Use to implement the work and close gaps in design, validation, compatibility and handoff.
---

# Build

If available, read `~/.config/aaron-skills/demo/preferences/build-delivery.md` for this skill's personal preferences. Respect the current request and project rules. Preferences cannot grant permissions or override safety checks.

Carry user intent into finished work: suited to its audience, checked in use and
ready for its next receiver. Produce and improve the actual deliverable within
the authorized scope. A plan or quality checklist alone does not finish a build.
Build supplies delivery requirements within the user's engineering or authoring
system. That system owns implementation methods, planning, review and release.
Use the host's available tools; the skill has no runtime dependency. Scale the
work to the change, without mandatory phases, files or approval checkpoints.

**Continue from the understanding already available.** Read the relevant brief,
accepted design, workflow, conceptual model, examples and project conventions.
An existing Shape handoff is useful input, not a required format or prerequisite.
Carry forward who needs to do what, the intended result, settled constraints,
preferences and observable success. Preserve the reasons behind consequential
choices. Keep proposals and unanswered questions distinct from decisions; neither
a polished design nor a copied ticket promotes them into requirements.

Resolve accessible implementation facts from the project. Ask about a missing
owner decision only when it materially changes the result. Continue independent
reversible work while it is pending; an explicit assumption can support a
prototype but does not settle policy. If implementation evidence changes the
meaning or feasibility of the agreed result, explain the consequence and revisit
that choice rather than quietly substituting a different product.

**Work inside the existing system.** Inspect the applicable project instructions,
chosen skills/workflow, nearby implementation, design references, test commands
and release rules before choosing an approach. Reuse their plans, tasks and
review records; add delivery expectations there when useful. Keep the project's
test-first, review or branching practices rather than starting a competing plan.
Do not install a framework, rewrite project rules or replace a working toolchain
to satisfy this skill. No named framework or extra skill is required, and reading
its name is not evidence of integration.

Use the accepted design system, components, templates and assets. If there is no
documented system, look for consistent patterns in the actual product. Where
direction is missing, establish only the design choices needed for this task;
a representative slice can make them reviewable. A new product-wide design
system is a separate scope choice. Do not replace an accepted design for stylistic
preference or restart settled discovery. If a necessary tool is unavailable,
state the affected capability and use a suitable fallback only when it still
serves the requested medium and purpose.

**Close the relevant delivery gaps.** Connect the brief's success examples to
observable behavior and practical checks. For substantial application work,
resolve the design basis, meaningful navigation/state, input validation and
access boundaries, test coverage, compatibility and rollout needs. Use the web
reference for the applicable decisions. Follow existing requirements; fill gaps
in proportion to the change instead of treating every consideration as a new
feature or universal gate. A label edit should remain a label edit. Reuse existing
acceptance notes; a separate quality matrix is unnecessary. Explain a material
tradeoff, and keep an unresolved owner choice distinct from a technical default.

For software additions, connect new modules to the project's existing discovery,
registration and verification mechanisms where applicable. Check that new code
and tests are reachable and that relevant CI checks remain selected when a later
change touches only the new module. A broad current diff that runs everything
does not prove that coverage. Extend the owning rules narrowly; do not introduce
a registry or CI system where the project has none.

For data-backed work, preserve business meaning across live, mock and fallback
adapters. Check associations against the complete business identity and reconcile
amounts and totals within the same scope. Use shared acceptance examples and
independent expected results at the boundaries that could diverge; realistic
screens and passing mock tests alone do not establish real-adapter correctness.

Read only the references applicable to the current work:

- [Websites and applications](references/web.md): design reuse, navigation,
  validation, testing and registration within the existing process, compatibility
  and rollout.
- [Presentations](references/presentations.md): audience, argument, visual
  expression, editable delivery and inspection of the rendered deck.
- [Documents](references/documents.md): reader action, evidence, editing and
  inspection in the requested reading or export format.
- [Templates and generators](references/templates-automation.md): subsequent
  inputs, output replacement or version retention, and a usable repeat-run path.
- [Handing part of a build to another agent](references/handing-off.md): the
  brief, the checks that run before and after, and review of returned work.

**Express the user's taste in the artifact.** Use supplied examples and existing
work to infer specific choices about density, hierarchy, tone, imagery and
interaction. Treat a new inference as provisional; never turn one preference
into a universal style. Create a representative working slice, slide or section
early when it can expose a costly misunderstanding. Use realistic content and
the actual constraints of the medium. Reuse an accepted sample rather than
adding a preview ritual. Keep completing the deliverable when direction is
clear; silence is not approval for an unresolved choice.

**Check and revise the work where it will be used.** Exercise the core task,
relevant failure/recovery paths and observable success examples. Inspect the
actual rendered or running result, not just source or a successful build command.
Choose checks proportional to the change; use the project's required tests and
specialist verification when relevant. Fix observed gaps and recheck the affected
behavior. Keep simulated data, inactive controls and untested integrations
visible as such. A screenshot cannot prove persistence; a file that opens cannot
prove its argument or calculations are correct.

## Every software feature

Run these checks as part of the feature without waiting for a separate review
request. Derive the expected outcome from the accepted behavior before reading
the implementation when possible. Reuse existing evidence for the exact change.

- **Symmetry.** Exercise both directions. Reverse the order, swap the roles or
  test both sides of a boundary. State the expected result for each side.
- **Isolation.** Choose a neighboring record, user or field that should stay
  unchanged. Check it alongside the intended change at the owning boundary.
- **Mutation testing.** Hold the checks fixed. Show that a plausible fault
  fails the relevant assertion and that the correct implementation passes.
  Use the old behavior, a known-bad fixture or an isolated copy. Never inject
  faults into shared environments. A setup error cannot count as detection.

Use project tools or the Verify helper in feature mode. If a direction or
neighbor has no meaning, explain why. Mark blocked checks unverified. Repair
misses within scope and rerun. Report the remaining risks first and keep the
commands and evidence available. Respect read-only requests.

**Protect the user's outcome while building.** For code changes, take a
concrete success and a plausible silent failure from the brief. Identify
what must stay unchanged. Follow the project's existing test workflow.
For state changes, retries, money, access or irreversible effects, reserve
an independent acceptance example before implementing when practical.
Keep its expected result and reviewer's pin outside the builder's edits.
Check the owning state with safe data. A copy edit needs only relevant checks.

**Show what a check can catch.** For each new or changed test or evaluator,
name a plausible wrong result. Derive the expectation from the agreed behavior
or an independent example. Exercise the real outcome even when dependencies
are simulated. Replace checks that always return the same value, compare a
result to itself or only confirm their own mock setup.

Try a new test on the original code first. If it already passes,
use a known-bad example or introduce the fault in an isolated copy. Hold the
check fixed. Show each distinct assertion failing for the intended reason and
passing on the correct result. Keep it passing when only internals change.
A setup error proves nothing about the behavior.
Record the command and fault caught in the existing handoff, or say what
remains unverified. Reuse one run across cases when it shows each result.

When a meaningful fault escapes, add a regression that demonstrates the gap,
repair within scope and rerun the original and neighboring cases. When a
test rejects harmless refactoring, check the promised behavior directly.
Use the project's mutation tools where available. Verify's optional fault
runner can challenge focused modules. Otherwise run the same controls with
existing tools. Finish the checks here even when no separate Verify pass runs.
Surface exceptions that need a decision, with evidence available on request.

Carry feedback into every affected part of the actual deliverable, including
interaction, content, data meaning, examples and handoff. Check that those parts
still agree. Preserve source material and unrelated work. Richness comes from
serving the task with complete, coherent details; avoid adding features, visual
effects or documents merely to make the output appear substantial.

**Finish for the next receiver.** Deliver in the requested location and format,
with working entry points, required assets and editable source when that is part
of the request. Check that links and files make sense from the receiver's access
context; a notice linking to a file is not a replacement for that file. Adapt the
handoff to what the receiver needs to do: use the result, assess a decision,
continue implementation or operate it. Reuse existing notes or project artifacts
instead of requiring a separate packet. State what changed, the checks actually
performed and any material limits or remaining owner choices.

Keep proposed, implemented, verified, released and user-accepted states distinct.
Preparation does not establish recipient access or customer acceptance. Follow
existing task authorization for external delivery and release; creating a
deliverable adds no permission to send, publish, deploy or purchase services.
Keep private sources, personal configuration and raw execution evidence outside
public source. Judge success by the receiver's ability to complete the intended
next action without reconstructing critical intent.
