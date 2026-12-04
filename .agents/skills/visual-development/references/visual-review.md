# Reading images as evidence

This reference owns the method of visual analysis: how to look, what to look
for, how to turn a look into a finding, and how far a finding is proven. The
loop that uses it is in [visual workflow](visual-workflow.md).

A list of criteria is not an analysis. An analysis names a specific place in a
specific image, describes what is wrong there, explains the consequence for the
user, and ends with a change that can be verified. "Spacing looks fine" and
"typography could be better" are not findings.

## Coarse to fine

1. **The whole frame.** Look at the full image once for the composition: what
   dominates, where the eye goes first, what looks empty or crowded, what seems
   misaligned. Name the regions.
2. **Region by region.** Go through the significant regions with the full
   context in mind: navigation, header, main content, preview, actions, footer.
   At this step the frame is still judged as a whole; the point is to locate
   candidates, not to accept them.
3. **The element.** Crop the candidate area and look at it at full resolution,
   or upscale it. Small text, icon strokes, one-pixel borders and one-step
   spacing errors are invisible on a reduced sheet and obvious on a crop.
4. **The measurement.** When the observation is quantitative — an offset, an
   overlap, a colour, a contrast ratio — confirm it with a measurement or with
   the sources instead of trusting a description.

A conclusion like "the label is a little too close to the field" becomes a
finding only after the crop shows the gap and, where it matters, the computed
style or the measured distance explains it.

## Directions of analysis

Judge the surface through these directions. They are lenses, not a checklist to
be ticked; a direction with nothing to report is not mentioned.

| Direction | What is analysed |
| --- | --- |
| Composition | Proportions, distribution of space, visual weight of blocks, the balance of navigation, main content, preview and actions; emptiness and crowding. |
| Hierarchy and information structure | First and later points of attention, a logical reading order, meaningful grouping, whether the current section and the main actions are obvious. |
| Geometry and spacing | Grid, shared axes and edges, text baselines, sizes, rhythm, outer and inner intervals, overflow, clipping and overlap. |
| Typography | Size, weight, line height, wrapping, legibility of Cyrillic and Japanese text, font substitution, long labels and readings. |
| Colour and surfaces | Meaning of colours, accents, contrast, distinguishability of states, consistency of the light and dark themes, absence of unnecessary decoration. |
| Components and icons | Consistent sizes, shapes, borders, padding, visual weight of icons, and the consistency of identical elements across sections. |
| Interaction and feedback | Visibility of focus, hover, selection, press, disabled, loading, success and error; clarity of primary, secondary and dangerous actions; predictability of dialogs and scrolling. |
| Desktop interface | Compact and expanded window sizes, DPI and scaling, availability of the content, native dialogs and Qt WebEngine specifics. |
| Domain graphics | Position of dots and lines, mora segmentation, labels, accent variants, unknown tone, long readings, extreme permitted parameters, legibility and semantic correctness of the tone plot on cards. |
| Design integrity | Agreement with the agreed direction and the feeling of one application across the affected sections; usefulness, not only decoration. |

## The finding record

Every significant observation is written down so that another person can find
it and check the fix. One finding carries:

- **id** — a short stable label for the iteration;
- **scenario and area** — the stand scenario, the theme, the window size, the DPI
  and the region of the image where it appears;
- **observed** — what is actually visible, described concretely;
- **effect** — what it costs the user: unreadable text, a missed action, a
  misleading state, a broken rhythm that hides grouping;
- **priority** — how much it matters for this task, on the scale below;
- **cause** — the confirmed or probable cause in the code or in the data, named
  as such;
- **change** — what must change, at which level: a token, a component, a layout
  rule, the content, the data;
- **re-check** — the scenario, theme, size and DPI in which the fix will be
  looked at again.

A finding without a re-check has no defined closure. A finding whose area cannot
be located in an image is a hypothesis about the code, not a visual finding.

## Priority and the meaning of "significant"

The priorities exist so that completion has an auditable meaning without a beauty
score or a pixel threshold:

- **blocking** — the user cannot complete the task, or the interface misinforms
  them: clipped or unreadable essential text, a hidden or broken primary action, a
  state that lies about the data, content unreachable at a supported window size;
- **major** — the surface works, but the defect costs real effort or trust:
  broken grouping that makes a section ambiguous, a state that cannot be
  distinguished, a contrast below the accessible floor for meaningful text,
  a regression against the baseline or against the agreed reference in an area
  the change touched;
- **minor** — a local imperfection that does not impede the task: a rhythm break
  in one place, an inconsistent icon weight, a small alignment slip;
- **cosmetic** — taste, outside the agreed direction; it is offered, not imposed.

A defect is **significant** when it is blocking or major. Completion requires that
no significant defect is unfixed within the task. Minor findings are fixed when
they are cheap and in scope, otherwise they are reported. Cosmetic ones never
block.

### A regression of this change versus a pre-existing defect

Two situations look alike in an image and have different owners:

- **A regression introduced by the current change.** A defect that did not exist
  before this work and that the work caused — for example, an edit to a shared
  token that breaks a neighbouring section which was not the original goal. It
  belongs to the task, even when the damaged surface was not named in the
  assignment. Fix it at the owner of the changed contract — the token, the shared
  component, the layout rule — or change the implementation so that the
  regression does not arise at all. Do not justify it by the fact that the
  affected surface was outside the assigned goal, and do not close the task on it.
- **A pre-existing defect.** A defect that was already in the current build
  before the change, on a surface the change does not touch. It is reported to the
  owner with its priority and is not silently fixed, because the scope belongs to
  the assignment; it is not counted as the task's own unfinished work, and it is
  not hidden by declaring the task complete without mentioning it.

Establish which one it is from the baseline capture and from the sources, not from
convenience. When the baseline of the damaged surface does not exist and the
change can plausibly have caused it, treat it as a regression until the evidence
shows otherwise, and record the evidence for the judgement.

If removing the defect needs a separate product decision, the task does not get an
invented decision: report the consequence, keep the affected part open, and follow
the boundaries of `AGENTS.md`.


## Levels of proof

Keep the level explicit; do not upgrade a claim by wording.

- **Proven defect** — visible in a current image of the actual build, or
  confirmed by an objective measurement and reproducible.
- **Hypothesis** — the image suggests it but the frame, the crop or the data is
  not sufficient; it must be checked before being treated as a defect.
- **Optional stylistic preference** — a matter of taste outside the agreed
  direction; it is mentioned as an option at most, and it does not block
  completion.
- **Unverified claim** — inherited from a description, a report or a previous
  session; it is not evidence until it is seen.

A statement about pixels from a model that describes the image is not a
measurement. For pixels, offsets, sizes and exact colours use a measurement or
a crop at scale. For contrast use a computed ratio, not an impression. When a
numeric claim is not measured, say so.

## Three independent comparisons

A result is judged three ways, and each answer is separate:

1. **Baseline or previous iteration versus the new result.** What improved and
   what regressed. This is the only comparison where the pixel diff is useful.
2. **New result versus the agreed reference.** Agreement of composition,
   hierarchy, typography, colour and style with the target. A reference at a
   different window size, with different content or a different system theme is
   judged by the visual intent, not by mechanical pixel equality.
3. **The new result on its own.** Whether it is good, usable and coherent,
   independently of how much better it is than a poor baseline.

A pixel comparison locates changes; it does not judge quality. Incomparable
frames — different theme, size, DPI, engine or data — cannot be used as proof of
exact agreement, and their difference percentage means nothing beyond "the
conditions differed". A reference is usually incomparable with the render for
exactly these reasons, so the comparison against it is a studied judgement of
composition, hierarchy, typography and colour, not a diff. When a tool refuses to
compare two frames because their conditions differ, it is right and the answer is
not to force the comparison. Zero changed pixels between two runs of the same
conditions proves that the capture is reproducible, not that the design is good.

The first comparison is only as strong as the established comparability of the
two frames: which scenario and interaction state, which inputs, which effective
theme, size, DPI and engine. A successful diff command, a partial metadata match or
a tool that reports it could not verify the metadata does not establish that the
frames are in the same conditions. When a significant condition is unknown or
differs, the pixel difference does not prove a regression or its absence, and the
conclusion falls back to what the images themselves support: a studied qualitative
analysis is allowed, a statement about exact agreement or reproducibility in
identical conditions is not. The conditions themselves are established as
[visual workflow](visual-workflow.md) requires.
## Accessibility as a floor, not a certificate

WCAG 2.2 AA is the reference for accessibility, in particular a contrast ratio
of at least 4.5:1 for normal text and 3:1 for large text, with the standard's own
exceptions for inactive components, decoration and incidental text. Check the
values that matter with a computed ratio from the actual tokens.

A screenshot alone does not prove conformance: focus order, keyboard operation,
names and roles, and the behaviour of assistive technology live in the DOM and
in behaviour, not in the image. Use DOM, computed styles, geometry and behaviour
checks as supporting evidence; use images to see whether the result is also
legible and coherent for a person.

## Domain graphics

The tone accent plot is data, not decoration. When it is in scope, look at the
real plot and at the real card preview and judge:

- whether the dots and the connecting lines follow the actual pitch contour, and
  whether a mora is divided or merged correctly;
- whether the labels stay readable at the extreme parameters of scale, thickness
  and spacing, and with long readings;
- whether an unknown tone is shown as unknown — no invented line between points;
- whether the colour and the shape still carry the same meaning in both themes
  and on the card.

Visual correctness of the drawing does not prove semantic correctness of the
data; that is confirmed separately by the project's functional checks.

## Writing the analysis result

The result of an iteration is short and factual: what was captured and under
what conditions, what was looked at, which findings were confirmed, which were
fixed, which remain, and what the next group is. Keep it with the images in the
task's local materials so that the evidence and the conclusion can be read
together later.
