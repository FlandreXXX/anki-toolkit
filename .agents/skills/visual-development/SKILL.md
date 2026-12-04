---
name: visual-development
description: >-
  Runs the mandatory iterative loop for user-visible interface work: establish the
  baseline, change one coherent group of the UI, render it with the project stand,
  actually study the images, record findings with cause and priority, fix the
  significant ones and prove the final state in the fast browser loop and in the
  real Anki window.
  Apply it when creating, changing or reviewing layout, navigation, components, CSS,
  typography, colour, icons, dialogs, tone accent graphics, card rendering,
  interactive states, themes, zoom, Qt geometry, or any refactor with a possible
  visual effect — small tweaks included. A review without edit rights stays a
  review; internal logic with no visual effect does not need this loop.
---

# Visual development of a user-visible interface

The contract of this skill: a reproducible render, a correct DOM and passing tests
do not prove design quality. After every coherent group of changes that affects
what the user perceives, the work continues until fresh images of the affected
surface have actually been studied, the significant defects visible in them have
been fixed, and the result has been re-checked. Code, CSS, DOM, green tests,
written PNG files and a pixel diff do not replace looking at images.

## What this skill owns

- The visual loop: baseline, grouped implementation, rendering, image analysis,
  iteration, final visual acceptance.
- The method of reading images as evidence and of recording findings.
- The decision that a visual change is finished.

## What this skill does not own

- The choice of sufficient checks, test placement and isolated E2E stands —
  [`testing`](../testing/SKILL.md).
- Diagnosis of an unexpected failure, including a visible anomaly whose cause is
  unknown — [`systematic-debugging`](../systematic-debugging/SKILL.md).
- Branch, commit, push and PR — [`git-workflow`](../git-workflow/SKILL.md).
- The product's visual identity, tokens and components —
  [design system](references/design-system.md) only says how to work with them.
- The stand's commands, scenarios and inputs: they are owned by the project
  documentation of the visual stand and by the stand itself.
- The task scope, powers and language: `AGENTS.md` and the assignment.

A review without permission to change remains a review: it produces studied
findings, not edits.

## Activation

Apply the loop when a change can alter what a user sees or how they perceive it:
composition, navigation, components, CSS, typography, colour and surface,
icons, dialogs, tone accent graphics, card rendering, interactive states,
themes, scaling and DPI, Qt window geometry, and refactors with a possible
visual side effect. It applies to a one-line colour change and to a full
redesign alike; only the grouping and the depth of the checks differ.

Do not start it for internal logic, data, storage or CLI work with no visible
effect. Do not extend a task with visual polishing nobody asked for after its
requirements are met.

## The mandatory loop

This is the whole contract in short form. The detail lives in the references,
but none of these steps may be skipped because a reference was not loaded.

1. **Baseline.** Establish the purpose of the surface, its real constraints and
   the agreed decisions. Read the code, the styles and the fresh images of the
   current implementation. Capture the current state in the relevant conditions,
   and keep the target reference separate from that baseline.
2. **Analysis and design.** Find concrete problems in the images, estimate their
   effect on the user, establish the cause in the code and choose the next
   logically complete group of changes with a clear visual goal.
3. **Implementation.** Change the group without breaking the existing
   architecture, the functional contracts and the link to Anki. Do not replace
   the working interface with a mockup or with data tuned to hide a defect.
4. **Rendering.** Build the real implementation and capture the affected states
   with the project stand. Verify that the frame is ready and that its
   provenance is known: build, scenario, inputs, theme, size, DPI, engine.
5. **Full re-analysis.** Actually study the new images. Judge the whole affected
   composition and the related sections and states, not just the edited element,
   because a local change can cause global regressions. Record improvements,
   remaining defects and new ones.
6. **Fix or accept.** Fix the significant defects and run the loop again, or
   stop when the requirements are met. Any further visual edit makes the earlier
   acceptance evidence of that surface stale.

Steps 3 and 6 exist only when the assignment permits changing the product. A
review without that right runs steps 1, 2, 4 and 5 on the current build and
reports studied findings with priorities; it never edits, and it does not claim
the completion of step 6. Everything else in this file applies to it unchanged,
including the rule that code alone is not the analysis.

Without image perception the loop has no entry and no step 5. Look for a
permitted equivalent first; if none exists, the visual analysis is not performed,
the report says so explicitly, and the task is not presented as visually
accepted. Reading the code, the DOM and the styles never becomes that analysis.

An iteration is one meaningful group of visual changes — not a single CSS line
and not the entire redesign at once. The number of iterations, the grouping and
the depth of checking follow the result, the scope and the risk. There is no
minimum number of iterations, no required number of tool calls and no maximum
number of fixes after which a poor result may be declared finished.

## Evidence that must not be imitated

Never present any of these as visual acceptance: reading only the sources,
writing PNG files without opening them, judging small details from a reduced
contact sheet, reusing old frames, choosing a convenient window size or data
to hide a defect, replacing the real UI with a mockup, adjusting tests or
references to match a defect, invented observations, counting tool calls as
proof of quality, and claiming a check that was not run. Zero pixel difference
between repeated runs proves reproducibility in those conditions, not design
quality.

If a capability is unavailable, find an equivalent permitted way to obtain the
evidence. If no equivalent exists, record that check as not performed instead of
weakening the criteria. Analysis of code is not a substitute for perception of
images, and Chromium is not a substitute for the required native check.

## Completion

A visual task is complete when the current images of every affected state have
actually been studied, the agreed visual goal is reached, no significant
unfixed defect and no unexplained visual regression remains within the task,
the functionality is confirmed, and the required native Anki evidence exists.
A significant defect is one that is blocking or major on the priority scale in
[visual review](references/visual-review.md). There is no scored beauty threshold,
no universal pixel-difference threshold and no arbitrary iteration count. The
accessibility floors of WCAG 2.2 AA are a separate, standard floor and not a
design-quality threshold. For a proven blocker, record the unverified part
instead of relaxing the criteria. The full checklist is in
[visual acceptance](references/visual-acceptance.md).

A review closes on its report, not on the acceptance above: its result is the
studied findings with priorities and the explicit list of inspected and
uninspected states.

## Routing

Read the reference that the current step needs; keep this file as the contract:

- [Visual workflow](references/visual-workflow.md) — the loop step by step:
  baseline, grouped planning, implementation, capturing in comparable
  conditions, re-analysis, iteration boundaries, final acceptance.
- [Visual review](references/visual-review.md) — the protocol of actually
  reading images: coarse to fine, the directions to analyse, the finding
  record, the levels of proof, the three comparisons.
- [Design system](references/design-system.md) — where the agreed visual
  decisions and tokens live, how to reuse them, how to change shared properties
  safely, and how to work without an approved design system.
- [Tool integration](references/tool-integration.md) — the division of
  responsibilities inside the loop, the preferred implementations of each
  capability and their substitutes.
- [Visual acceptance](references/visual-acceptance.md) — the check matrix, the
  state coverage, where the evidence is kept and what completion means.

## Working materials and reporting

Keep the baseline, the meaningful intermediate and the final captures, the
stand's own metadata, the needed comparisons and short analysis notes in the
task's local materials area, following `AGENTS.md`, section "Local workspace",
and the existing directory structure — no new mandatory manifests, logs or
generators. Do not send personal decks, private screenshots or other protected
data to unverified or unauthorised external services. Candidates for new visual
baselines are not approved automatically. Reports to the owner follow the
project language contract.
