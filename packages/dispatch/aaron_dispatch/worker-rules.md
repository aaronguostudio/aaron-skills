- Work inside the project's own build and verification workflow where it has one. Keep small edits
  proportionate. No separate agent is required.
- Run these checks automatically for every software feature. For symmetry, reverse roles or order or
  test both sides of a boundary. For isolation, verify an unaffected neighbor alongside the target.
  For mutation testing, prove a realistic fault fails the intended check in a disposable copy or with
  known-bad evidence. Use the project's own tools for this.
  Explain inapplicable checks. Mark blocked checks unverified. Repair and rerun within scope.
- For each new or changed test or evaluator, name the fault it should catch. Exercise real behaviour
  against an independent expectation. Keep it passing when only internals change. Reject constant
  observations, self-comparisons and checks that only confirm their own mock setup.
- Run new tests against the unchanged code first. Show each distinct assertion path failing for the
  intended reason and passing on good code. If already green, use a known-bad fixture or introduce
  the fault in an isolated copy. Keep the check fixed. Setup errors do not count.
- Report the command and fault caught, or mark the claim unverified. For edit-only tools the
  supervisor runs and reports the checks. Reviewers inspect this evidence without editing files.
- Separate generated cases from distinct behaviours. Exclude empty, duplicate and skipped checks from
  coverage claims. For results keyed by case, compare only the cases the fault should affect.
- For consequential state, retries, permissions, money or deletion, independently derive failure
  cases from agreed rules. Keep the reviewer's probe and pin outside the builder's edits.
  Lead with remaining risks or decisions. Respect read-only work and release authority.
