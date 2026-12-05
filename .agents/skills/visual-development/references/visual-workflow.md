# The visual workflow step by step

This reference owns the order of the loop and the conditions that make a captured
frame interpretable. The contract and the completion rule are in `SKILL.md`; the
method of reading images is in [visual review](visual-review.md); the acceptance
criteria and evidence storage are in
[visual acceptance](visual-acceptance.md).

## 1. Baseline

Before editing anything, establish what the surface is for and what limits it:

- the purpose of the surface and the real constraints of the environment —
  a desktop settings window inside AnkiWebView is not a web page: the window is
  resizable, the theme may be inherited from Anki, the system font and DPI are
  outside the interface's control, and native dialogs are not styled by CSS;
- the agreed product and design decisions, in the order given in
  [design system](design-system.md);
- the existing implementation: components, styles, tokens, the Python bridge and
  the Qt side that own the geometry;
- the fresh images of the current implementation, not only the sources.

Capture the current state in the conditions that matter for the change — the
theme, the window sizes, the DPI and the states that the change can affect.
Keep this capture as the baseline of the iteration.

Distinguish two things that are often confused:

- the **baseline render** — what the product looks like now, produced by the
  project stand from the current build;
- the **target reference** — an approved comp, a design file, a screenshot of a
  desired state, or the agreed direction in words.

They are stored separately and never merged into one image. A surface that does
not exist yet has no baseline render: study the surrounding environment, the
established patterns of the application and the agreed direction instead of
inventing a previous state, and do not treat the missing baseline as a reason to
delay the surface. The first capture of a new surface becomes its baseline.

If the baseline shows a defect, that defect is evidence, not a permitted
standard: see [design system](design-system.md) about not freezing a poor
current UI into a rule.

## 2. Analysis and design

Turn the baseline into a plan of concrete changes:

- name the problems visible in the images, with the area of the screen and the
  scenario where each appears;
- estimate the effect on the user: what becomes unreadable, misclickable,
  misleading or hidden, and for whom;
- establish the cause in the code, not only in the pixels — a missing minimum
  width, a fixed height, a flex item without a minimum, a token applied to the
  wrong surface, a font fallback that drops Japanese glyphs;
- choose the next **logically complete group** of changes with a clear visual
  goal.

Keep the useful properties of the current interface and the agreed product
constraints. A group that fixes one element while breaking its neighbours is not
complete.

## 3. Implementation

Implement the group inside the existing architecture:

- reuse the existing components, tokens and patterns before adding anything new;
- keep the functional contracts and the link to Anki intact — the bridge, the
  saved configuration, the preview, the card rendering;
- follow the current stack of the interface, including the framework's own
  correctness tools for the components you touch;
- do not replace the real interface with a mockup, a static image or data tuned
  so that a defect stops being visible.

A real change is tested in the real build. A component that looks right in a
preview and breaks in the bundle is not implemented.

## 4. Rendering

Obtain the actual state from the actual build:

1. build the implementation with the project's own build;
2. capture the affected states with the project's visual stand, using its
   documented commands, scenarios and inputs;
3. verify that the frame is ready and that the conditions below are established.

A frame that arrived before the state settled shows the previous state even when
the DOM has already changed: treat it as a defect of the capture, not as a
finding about the interface.

### Conditions that make a frame interpretable

This section owns the provenance of a frame. A frame is evidence for a claim only
when the conditions the claim depends on are established:

- which build, identified as the build or the version it came from;
- which scenario and which interaction state within it;
- which inputs and data;
- which effective theme — resolved, not the one that was requested;
- which window or viewport size and which DPI or device scale factor;
- which engine and, for the native run, the application version.

The stand records these itself; read its metadata for every run and keep it with
the images. Treat the metadata as the primary source and check that it is
sufficient for the comparison in hand — it is a record of what the tool captured,
not a proof that nothing significant was left out. When a condition the claim
depends on is missing from it, establish it from allowed sources: the scenario
definition, the capture command, the resolved styles and tokens, the application
version, the task notes. When it cannot be established, record it as a limitation
and let that limit the claim, as [visual review](visual-review.md) requires for
comparisons. The stand's metadata plus the task notes are the record; do not
create a new mandatory manifest for it.

For comparable runs, keep the same conditions as the baseline. When a condition
must change (a different window size is the subject of the check), that is a new
run with its own baseline, not a comparison.

Chromium is the fast loop. The native Anki window is the final source of visual
evidence for the interface inside Anki. Neither replaces the other; a browser
frame cannot prove how the Qt window, the native dialogs or the real card preview
look. Which native check is mandatory and what closes it is owned by
[visual acceptance](visual-acceptance.md).

## 5. Full re-analysis

Actually study the new images with the available image perception:

- look at the whole affected composition, the related sections and the connected
  states, not only the element that was edited;
- use the contact sheet for an overview and the full-resolution images and crops
  for the details; small text and icons do not survive a reduced sheet;
- compare against the previous iteration, against the baseline and against the
  approved reference when one exists;
- judge the new interface on its own as well — a result can be better than a bad
  baseline and still be unacceptable;
- record the improvements, the remaining defects and the new ones.

Do not defer the analysis to the end of the whole implementation, and do not
continue with arbitrary cosmetic changes after the requirements are met.

## 6. Iteration and final acceptance

Fix the significant defects and run the loop again. Any later visual edit makes
the earlier acceptance evidence of the affected surface stale; re-capture and
re-analyse what the edit can affect.

Run the final visual acceptance on the final build with the sufficient set of
states, including the required automated native run for the affected interface.
If a significant defect appears there, return to the loop and then repeat the
affected checks.

## Iteration boundaries

An iteration is a meaningful group of visual changes: a component and its states,
a section and its empty and error states, a theme pass, a typography pass, a
window-size pass. It is neither a single CSS declaration on its own nor the whole
redesign.

The boundary is not a size, it is a dependency: a group is every change that has
to be judged together because the parts affect each other. A one-line colour
change therefore carries its group with it — the component, its hover, focus,
disabled and error states, and the surfaces that share the same token — because
those are the things that can break when that colour changes. A change that
touches nothing else has a small group; that is a property of the change, not a
permission to skip the loop.

The number, the grouping and the depth are chosen from:

- the scope of the change — one button versus the whole configuration window;
- the risk — shared tokens and the shell can regress every section, a local
  component cannot;
- the result — a group that produced two new defects needs another loop, a group
  that met its goal does not.

No minimum iteration count, no required tool-call count and no maximum number of
fixes exists. If progress has stopped, establish why — a wrong cause hypothesis,
an unavailable capability, a contradictory constraint — and find a permitted
way forward; do not repeat the same actions hoping for a different frame. An
unexpected failure, including a stand failure, is diagnosed per
[`systematic-debugging`](../../systematic-debugging/SKILL.md).

## Working with a review-only assignment

For a review without the right to change, steps 1, 2, 4 and 5 apply: read the
code and the images, find the defects, establish the causes, record the findings
with priorities and re-check them against the frames. Rendering in a review means
using the current build and the stand as they are: running the documented build
and capture does not edit the product, while changing sources, scenarios,
test data or references does. When the surface cannot be rendered at all, the
review says which states were inspected and which were not, and does not describe
the unrendered part.

Steps 3 and 6 do not apply, the product is not edited, and the review is not an
acceptance: it ends with the report, not with a fixed interface. The review still
owes the studied images, because a review of an interface that was never looked
at is a review of the sources.

## Reference approval

The target reference is approved by the owner or by an agreed decision recorded in
the task materials. What approves it is that decision, not the file: a reference is
not approved by the fact that it was sent in a message, produced by a tool or found
in a design file. When the owner sends a reference together with an explicit
statement that this is the target, that statement is the decision and is recorded
as such; an attachment without it is a proposal. Without an approved reference the
work proceeds on the agreed direction, and the images of the result are judged on
their own merits; proposing a new direction is reported, not adopted.
