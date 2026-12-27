# Visual acceptance and evidence

This reference owns the check matrix, the native acceptance contract, the state
coverage, the storage of evidence and the meaning of completion. The method of
reading the images is in [visual review](visual-review.md); the order of the loop
is in [visual workflow](visual-workflow.md); how a native frame is obtained and
what it can prove is in [tool integration](tool-integration.md).

The registry of scenarios used here is the stand's current registry. Read it from
the stand at the moment of use — its own listing command — and do not freeze the
current names into this reference: the stand changes, the requirement to cover
the affected surface does not.

## Check matrix

| Check | After a group of changes | At final acceptance |
| --- | --- | --- |
| The affected scenarios and their related surfaces | Required | Required |
| Every applicable section | When shared components, the shell, tokens or other global changes are touched | The whole affected area; for a full redesign, the whole applicable interface |
| Light and dark themes | When the change affects themes or shared styles | Both themes of the affected UI, plus the inherited theme where applicable |
| Compact and normal supported window sizes | When the layout changes | Required for the affected UI |
| Increased DPI | When the risk exists | Representative conditions for the affected UI |
| Automated native run of the stand | When the change depends on Qt, WebEngine, real cards or native states | Required for the affected Anki interface, under § Native acceptance |
| Behaviour checks | The touched contract | Sufficient coverage of the risks, per [`testing`](../../testing/SKILL.md). |

The native run covers what only the platform can answer: the Qt window geometry,
the system dialogs, the real card preview, and the inherited theme. The inherited
theme is decided by the platform, so a browser run that resolves it from a flag
proves the chosen branch of the interface, not the platform's own choice.

## Native acceptance

This section is the single owner of the native criterion.

The standard automated native visual check of this project is the E2E run in
Linux inside Docker, against the real Anki Desktop with Qt WebEngine, in the
stand's own isolation. It is the mandatory automated native criterion of an
ordinary visual task, and a browser frame never replaces it.

- **A successful standard run closes that criterion.** When Windows or macOS were
  not captured, the report names them unverified; that does not block the
  ordinary task, and no manual check by the owner is owed to close it.
- **The owner's own native check is optional.** He may look at the interface on
  his machine, commonly on Windows, but the ordinary task does not wait for it and
  its absence is not a blocker. A separate automated Windows or macOS
  infrastructure is not required. This is about the ordinary task: when the
  assignment is itself a platform-specific defect, the platform evidence stays
  required as the next point defines, and his capture may be how it is obtained.
- **A platform-specific defect needs proof on that platform.** When the assignment
  is to fix a defect that appears only on Windows or macOS, evidence of its
  removal must come from that platform. A Linux frame does not confirm it: use the
  permitted means that exist and any native evidence the owner provides, keep the
  rest of the independent work going, and do not declare this particular defect
  verified when the required proof is missing. This exception does not turn
  every visual task into multi-platform acceptance.
- **An unperformed standard run is not replaced.** If the standard native run
  itself is unavailable, a browser frame is not native proof and the check that
  was not run is not counted. Look for a permitted equivalent in the order the
  project rules define, and record honestly what stays unproven; the criteria are
  not relaxed.
- **Platforms are named as they are.** Linux frames prove the Linux appearance.
  Windows and macOS stay unverified until they are captured there, and an
  unverified platform is never described as verified.

## State coverage

Cover the states the change can reach:

- empty, loading, error, selected, disabled, invalid input;
- long text in Russian and in Japanese, including long readings and long labels;
- large lists and the search result that finds nothing;
- the extreme permitted parameters of the tone plot — scale, thickness,
  spacing, colours;
- the unknown tone, where no line may be drawn;
- keyboard focus and focus-visible, scrolling, and the absence of overlapping or
  clipped content;
- the preservation of behaviour and semantics of the data.

When the change can affect card rendering, inspect the real preview of the
relevant card sides. The point is not the full cartesian product of every state
and condition: choose the combinations that the risks require, and say which ones
were chosen and why.

## Evidence

Keep, in the task's local materials area under the existing structure:

- the baseline captures;
- the meaningful intermediate captures for each iteration;
- the final captures;
- the stand's own capture metadata for every run — it records the conditions that
  make the frame interpretable;
- the comparisons that were used, with the conditions established for them;
- short analysis results: what was captured, what was looked at, which findings
  were confirmed, fixed, remaining.

The evidence must allow a later reader to establish what was rendered, under what
conditions, what problems were found and how the fix was confirmed. A folder of
PNGs without the conditions and without the findings is not evidence of
acceptance.

Use the existing structure. The final report and manifest belong to [visual-reporting](../../visual-reporting/SKILL.md), including when acceptance remains open. During iterations do not introduce mandatory manifests, action logs,
generators or state formats; do not build a new reporting pipeline for the loop.

This area is local and is not published with the repository. The durable record
for a reader of the task is the report: what was captured, under what conditions,
what was found and what was fixed, with the images named by their location. Keep
the images themselves local unless the owner approves publishing them.

## What must not be accepted as visual acceptance

Imitation has a recognizable shape. Any of the following is a failed acceptance,
even if it produces files:

- reading only the sources and concluding what the interface "should" look like;
- producing PNG files without opening them;
- judging small details from a reduced contact sheet;
- reusing frames from an earlier build or an earlier iteration for the current
  result;
- choosing a convenient window size, theme or data set that hides a defect;
- replacing the real interface with a mockup, a static page or a toolkit-based
  render;
- adjusting a test, a scenario or a reference so that the defect stops being a
  defect;
- inventing observations that the images do not support;
- counting tool calls as proof of quality;
- claiming a check that was not run;
- using zero pixel difference between repeated runs as a quality argument;
- using a pixel difference between frames whose conditions were not established
  as proof of similarity or of a regression;
- describing an unverified platform or state as verified.

## Completion

The visual part of the task is complete when all of these hold:

- the current images of every affected state have actually been studied;
- the agreed visual goal is reached;
- no significant unfixed defect remains within the task, including a regression
  the change itself introduced;
- no unexplained visual regression remains within the task;
- the functionality is confirmed;
- the required automated native check is done and its evidence exists, with the
  unverified platforms named as unverified.

No scored beauty value, no universal pixel-difference threshold and no arbitrary
iteration count participates in this decision.

A regression outside the task scope is reported, not silently fixed and not
hidden: the task scope still belongs to the assignment. A regression inside the
affected surface but caused by the current change is not outside the task; the
boundary is defined in [visual review](visual-review.md).

## Proven blockers

When a required check cannot be performed — the stand fails, the native
environment is unavailable, the perception capability is missing — record:

- which check is not performed and why;
- what was tried and what it showed;
- what evidence does exist and what it does and does not prove;
- what would be required to close it.

The affected acceptance stays open. The criteria are not relaxed to make the task
look finished, and the blocker is not presented as a technicality.

## Baseline candidates

A captured frame becomes a visual reference only on a separate decision by the
owner. A candidate is recorded as a candidate, with its conditions and the reason
it is proposed; it is never silently promoted during a visual task.
