---
name: visual-reporting
description: >-
  Activate before the first edit of every visible UI change, including design,
  fixes, shared components, themes, styles, localization, sizing, card rendering
  and interactive states. Deliver the mandatory portable visual review report.
  Also use for explicit reporting requests. Skip changes without visible effect
  unless reporting was requested.
---

# Visual reporting

Own the final export and handoff. [Visual development](../visual-development/SKILL.md)
owns visual inspection and acceptance. The [Visual CLI](../../../docs/visual-testing.md)
owns capture and comparison. Use its report commands from the repository root.
Keep all runs and exports under the task's local reports directory. Do not
introduce an iteration log or a second capture workflow.

## Before editing

1. Run `report-plan` and retain the resolved SHA for this assignment, including
   follow-ups in an existing PR. Use another baseline only when explicitly
   intended. Confirm that the clean source and the actual build correspond.
   Preserve unrelated edits. If the starting state cannot be proved, record a gap.
2. Read `list-scenarios` and select affected states and variants according to
   [visual acceptance](../visual-development/references/visual-acceptance.md).
   Export compact by default. Use full or explicit custom selections when requested.
   The export matrix never reduces the acceptance matrix.
3. Capture the baseline before changing it, or reuse verified matching captures.
   Keep the original PNGs and capture metadata together. Use stable state labels
   across revisions for distinct inputs of the same scenario. Record the reason
   for a genuine addition or removal.

## Final export

- Capture the actual final build from its clean revision. Review the images and
  check that screenshots, state labels and notes are safe to share. Include all
  relevant runs, even outside the export profile. Obtain missing evidence through
  the stand where possible. Never substitute another state or an earlier iteration.
- Run `report` with both revisions and the chosen captures. Declare only confirmed
  additions and removals. Supply the observed changes, checks, fixes and remaining
  limitations in the analysis. Record every unavailable or unresolved check with
  `--gap`, even if neither side exists. A pixel count cannot establish acceptance.
- Use `--image-format jpeg` for a requested JPEG delivery. Keep lossless captures
  outside the export and inspect JPEG at its original resolution. The manifest
  keeps source hashes and pixel metrics from PNG and hashes the delivered JPEGs.
- Run `report-check`, extract the ZIP separately, open the local index offline
  and inspect navigation, originals, representative comparisons and gaps. Repair
  integrity failures and rebuild in a fresh directory. Deliver an incomplete
  report when evidence is unavailable and keep the affected acceptance open.
- Give the owner the exact folder and ZIP paths, profile, coverage, verification
  outcome and unresolved gaps. Keep artifacts local and outside Git and packages.
