# From a task to a usable delivery

Aaron Skills describes **Understand → Build → Verify → Demonstrate → Deliver**.
The same method can serve a feature, application, deck, report, document or
reusable template. These are capabilities to combine, revisit or omit as the
task needs; they are not mandatory phases or a required set of files.

## Testing each software feature

Build and Verify each own the same default. Exercise opposite cases (symmetry),
check a neighbor stays intact (isolation), and demonstrate a relevant failure
on known-bad behavior (mutation testing). Reuse sound evidence across both
skills. Keep exceptions visible and fix gaps within scope. See the
[feature checks](../skills/verify-delivery/references/test-evidence.md).
These run as agent work within the project. Installing the skills creates no
background process or CI jobs.

## Capability map

| Need | Capability / invocation ID | Useful result for the next receiver |
| --- | --- | --- |
| Understand the intended outcome and consequential choices | Shape / `feature-blueprint` | A clear interpretation, decision, design, workflow, model or execution brief |
| Carry agreed intent into actual work using the team's existing methods | Build / `build-delivery` | A usable artifact with applicable design, validation, compatibility and handoff requirements addressed |
| Establish what the actual result supports | Verify / `verify-delivery` | Evidence, scoped repairs/rechecks and material remaining limits |
| Explain an applicable experience | Capture / `demo-capture`, Film / `walkthrough-video` | An authorized, checked recording or guided video when useful |
| Make the result usable by its receiver | Deliver / `deliver-work` | Actual stakeholder communication, release notes or handoff with access and next action |
| Package a copyable screenshot update when helpful | Share / `paste-ready-update` | A local review/paste page using the existing Demo runtime |

The v1.0.0 standard installation includes all seven skills. Capture/Film/Share
retain their existing runtime and invocation IDs. Instruction availability does
not establish universal output quality, integration with third-party frameworks
or a successful joint behavioral trial of the whole method.

## What could look right and still be wrong?

Start with the outcome someone needs. Find a plausible mistake that would
still look like success. Choose an observation that can tell the two apart.
Carry forward the result and the limits of that observation. A stronger claim
needs evidence at the point where the difference matters.

For example, North and South each have a ticket numbered 7. A coordinator
closes North's ticket. The page says “Saved” even if nothing changed or both
tickets closed. Each skill has a different decision to make.

| Skill | Question that changes the work |
| --- | --- |
| Shape | Which ticket should change, and what must stay untouched? |
| Build | Would the test catch a skipped write and a write to both teams? |
| Verify | Which assertion failed for each fault, and what did a fresh read show? |
| Capture | Can the viewer see the team, the action and the resulting state after reopening? |
| Film | Could a cut or caption imply we checked South when only North was shown? |
| Deliver | What can the recipient try, in which environment, and what remains unverified? |
| Share | Will the team name and scope still be clear when the image is pasted alone? |

The same reasoning applies to a report. A correct total can hide an omitted
row and a duplicate of equal value. Reconcile the row identities when the
claim is completeness. Use the team's existing tools and carry only the
evidence the next person needs. No extra form or review is required.

## Carry meaning and evidence forward

Keep enough continuity for the next action: who needs what and why, settled
decisions, constraints/preferences, the actual artifact/version, observable
success, relevant evidence and open owner choices. Use the current conversation,
ticket, source files or other useful artifact; no shared schema or export format
is required. No skill is a prerequisite for another.

Build operates inside the chosen engineering or authoring workflow, reusing its
plans, design system, tests and review/release rules. Its delivery expectations
belong in that work rather than a second management process. No named framework
is required and no framework compatibility is implied without a real trial.

Build retains ongoing checking. A separate Verify pass can reassess the actual
result from the receiver's task; it may return a scoped defect to Build or a
material unresolved decision to the understanding work. Use changed evidence to
revisit the relevant part, rather than restarting every task from the beginning.

An existing satisfactory recording can be reused. A document or backend change
may need no video. Demonstration does not replace verification, and communication
does not replace handing over the actual files or working entry point.

## Examples of composition

**Application feature:** Shape carries the reason for a shared queue and its
accepted behavior. Build implements it in the existing project. Verify checks
URL restoration and authoritative state. Capture/Film may demonstrate the flow
when requested. Deliver prepares the test/release update and relevant adoption
or release handoff, accurately naming its availability. Share may package a
copyable update. None of these steps itself authorizes deployment or sending.

**Report or deck:** Use the supplied purpose, audience, sources and reference
style directly when clear. Build produces the requested editable/export files.
Verify checks argument, figures, completeness and rendered layout. Deliver
prepares the actual files and audience-appropriate note, with the decision or use
needed from the reader. A recording and software release notes may add no value.

**Reusable template:** Build creates/refines the template and its intended reuse.
Verify exercises representative inputs and repeat runs, then inspects generated
outputs. Deliver supplies the template/source, input instructions and useful
examples or limits for the next user. Repairing only one generated sample does
not complete the reusable task.

## Finish at the right level of truth

Distinguish prepared, implemented, verified, deployed/enabled, sent and accepted.
Carry the actual scope and important limits into every audience's communication.
Follow authorized destinations and project release policies; a ready draft is
different from a sent message, and passing local checks is different from a
production release. Report the state actually reached and the next material
action without claiming customer acceptance from silence.

Start Deliver through its [product notes](deliver-work.md). Other capability
documentation is available in the source at `docs/feature-blueprint.md`,
`docs/build-delivery.md`, `docs/verify-delivery.md` and the existing Demo guides;
they are not dependencies of the standalone Deliver skill.
