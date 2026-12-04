# Tools inside the loop

This reference owns the division of responsibilities: which capability answers
which question of the loop, which implementations are preferred in this project,
what may be sent to them, and how to find a permitted substitute. The single
owner of the acceptance criteria is [visual acceptance](visual-acceptance.md),
and the conditions of a frame are owned by
[visual workflow](visual-workflow.md); this file does not restate them.

The skill is environment independent. The capabilities below are what the loop
needs; the named tools are the preferred implementations in the current
environment, not a hard requirement. Discover the actual tool names, argument
schemas and availability in the running session before relying on any of them;
never hardcode server identifiers, machine paths, profiles, ports, keys, model
versions or the number of the current pull request into the permanent skill or
into the task notes.

## Division of responsibilities

| Capability | What it answers | Preferred implementation here |
| --- | --- | --- |
| Perception of images | What does this frame actually show, and what is wrong with it? | Vision Toolkit: image glance, grounding, crops, colour reading, pixel diff, long-screenshot OCR, and its UI-restoration workflow. |
| Design criticism and shaping | Is the design direction right, and which concrete changes follow? | Impeccable: critique and shaping playbooks, targeted refinement playbooks, technical audit, final polish. |
| Framework documentation and component correctness | Is this component written the way the framework intends, and is the documentation current? | Svelte MCP: section listing, documentation retrieval, and the component analysis such as `svelte-autofixer`. |
| Code navigation and impact | Where is this symbol used, and what does a change reach? | Serena for semantic questions; text search for markup, classes and custom properties. |
| Past decisions | What was agreed earlier about this surface, and is it still valid? | Hindsight project memory, checked against the current sources. |
| Reproducible renders and interaction | What does the built interface look like in a controlled state? | The project's visual stand: its capture CLI on top of Playwright, plus browser automation for interaction. |
| Native proof | What does the real Anki window, the real dialog and the real card look like? | Anki Desktop with Qt WebEngine, in the stand's native mode inside its Linux container. |
| Functional confirmation | Does the feature still work, and is the plot semantically correct? | The project's own checks. |

These names are discovery pointers, not a dependency: the role each of them
plays is what the loop requires, and another permitted implementation of the
same role with the same evidentiary strength is acceptable. Reading the code is
not perception of images, and a type check is not the framework's component
analysis.

## Perception of images

The capability is used as ordinary work, not as something to announce or to
credit in the report. Every finding that claims something about a frame comes from
actually looking at that frame; which route produced the look is recorded with the
evidence, as § "What may be sent to an external service" requires.

In this project the capability is the Vision Toolkit. Its tools as named today,
rediscovered in the running session rather than taken from this list as a
contract:

- `vision_glance` — a focused analysis of one image, or of several images in one
  call when they must be compared. Passing the reference and the current render
  together with a specific question is a comparison; two separate general
  descriptions compared afterwards are two hallucination surfaces.
- `vision_ground` and `vision_detect` — locating one named element, or taking an
  inventory of a kind of element, to get real coordinates for a crop or for a
  measurement.
- `vision_crop` — cutting a detail and looking at it at full resolution, which is
  the reliable way to inspect small text, one-pixel borders and icon strokes.
- `vision_dominant_colors` — reading a palette from a region, or choosing an
  exact value among candidates: a described colour is not a value.
- `vision_pixel_diff` — locating the differences between two images: this finds
  the regions to look at, it does not judge the quality of the difference and it
  does not prove that the two frames were comparable.
- `vision_long_screenshot_ocr` — text that overflows the visible area.
- `vision_html_screenshot` — rendering a local experiment; it does not replace
  the stand.
- The UI-restoration workflow of the vision skill when the task is to rebuild a
  surface from a reference image, or to align an existing implementation with
  one: inspect the existing stack and tokens first, then compare the render with
  the reference.

Additional rendering through the toolkit is legitimate for a local experiment,
but it does not replace the project stand: only the real build in the real engine
is acceptance evidence.

When the perception comes from a separate model, its descriptions are evidence of
what was seen, not measurements and not the final verdict: confirm small details
by crops and by objective data, and never treat a description as a substitute for
looking again at the image. A model that describes a frame is not a measurement
of pixels, offsets or exact colours.

## What may be sent to an external service

Configuration of a service is not authority to send material to it. The bounds
of the authority are the ones granted by the project rules and the assignment;
they are used as they stand, without re-requesting them and without reading a
wider permission into a configured endpoint.

- Establish what the frame actually contains before it leaves the machine: an
  interface frame can carry personal notes, deck content, dictionary entries and
  card text. Label what is in it, not only what the scenario is called.
- Send only material the granted channel covers. Personal decks, private cards,
  private screenshots and other protected material are not sent to a recipient
  that was not authorised for them.
- When the frame is protected, prefer a permitted equivalent that does not hide
  the defect under test: safe synthetic data, a local perception path, or the
  stand's own data set instead of the owner's collection. Record which route was
  used. Do not weaken the evidence: the substituted material must still expose
  the state the task is about.
- Do not build a permission registry, a per-service allow-list or a
  configuration mechanism for external services inside this skill. The authority
  comes from the project rules and the assignment, and it is recorded in the task
  materials when it is specific to the task.

## Design criticism

The installed design skill is a critic and a shaper, not the source of truth. In
this project that is Impeccable; its playbooks are the preferred way to obtain an
independent judgement of direction and hierarchy.

- Use its critique and shaping playbooks when the direction is unclear or when an
  independent judgement of the hierarchy, composition and usability is worth
  having.
- Use the targeted refinement playbooks — layout, typography, distillation,
  clarity, colour, adaptation, hardening — when a specific finding maps onto one
  of them.
- Use its technical audit and final polish as an additional pass, after the
  visual findings of this loop, not instead of them.
- Do not run its whole command set on every task. Load the one playbook the
  current decision needs.
- Its recommendations are advice for a desktop settings window inside a desktop
  application. Check applicability: responsive-web patterns, marketing
  composition and motion suggestions rarely transfer to a fixed Qt window.
- Its anti-pattern detector is a useful additional check of source files. An
  empty detector result is not visual acceptance: the detector does not judge
  composition, spacing or the rendered result.
- Do not let it create or overwrite the project's canonical design or product
  files as a side effect of a visual task.

## Framework documentation and component correctness

The interface is built with Svelte, so the framework's own rules are binding for
the framework's code.

- Study the current documentation of the sections the change depends on, and
  check that they apply to the installed version; the framework changes faster
  than training data. Reading the needed sections is the requirement; whether
  they arrive in one batched call or in several sequential ones is not a
  condition of readiness.
- Run the component analysis tool on the components being written or changed, and
  apply its findings before the render. Fix the component, not the report. With
  the Svelte MCP server that is the component analysis it exposes, such as
  `svelte-autofixer`; discover whether it is present instead of assuming it.
- When that analysis tool is not exposed, use the project's own component and type
  checker as the substitute, and read the current documentation of the installed
  version. The substitute is named honestly in the report; it is not described as
  the framework's own analysis.
- Verify the final result in the real build: a component that passes the analysis
  can still break in the bundle or in the embedded engine.

## Code navigation and impact

Serena is the preferred implementation for semantic questions: where a symbol is
defined, who references it, what implements an interface, what a change reaches.
Use text search for literals, comments, configuration, styles and resource names.
When the semantic server is unavailable, say so and use text search; an empty
semantic answer does not prove that nothing references the code.

Semantic navigation covers the languages the server actually understands. For the
markup and styles of the interface — component templates, class names, CSS custom
properties — the honest way to find the users of a token or a rule is text search
over the sources, and the framework's own checker for component correctness.

For the visual loop this mostly answers one question: which surfaces does this
change reach. That answer decides the scope of the re-check.

## Past decisions

Hindsight project memory is valuable for one thing here: the design and product
decisions made earlier, including the reasons. Retrieve them, then verify against
the current code and configuration, because memory is a historical record and not
a guarantee of the current state. Do not turn an outdated note into a requirement,
and do not extend the task because of something remembered.

When there is no memory capability, the same evidence is read from the repository
itself: the documentation of the affected area, the history of the files, the
recorded task materials and the current agreement. The step does not disappear;
only its source changes.

## Reproducible renders

The project's own stand is the source of frames. Its commands, scenario registry,
inputs and metadata are owned by the project documentation and by the stand
itself — read them at the moment of use, never copy the current list into a
permanent instruction. The interactive layer inside the stand is Playwright, which
the stand already provides through its documented dependency group.

- Use the documented capture commands with the documented scenario names.
- For a state that the registry does not cover yet, the state must still be
  judged. A driver exposes hover, focus, disabled and error states through a
  frame; a static capture of the default state does not. Reach that state with the
  stand's own means — an extended scenario when the task permits changing the
  stand, or an equivalent capture of the real build through the same engine — and
  record which route was used.
- If neither is possible within the task, record the gap in the report, name the
  check as not performed for that state, and report it as a limitation of the
  evidence. Do not downgrade the state to "probably fine" and do not close the
  acceptance on it.
- Read the stand's metadata for every run and keep it with the images. Treat it as
  the primary record of what the frame is, then check whether it actually
  establishes the conditions of the comparison in hand; what is missing is
  established by allowed sources or recorded as a limitation, as
  [visual workflow](visual-workflow.md) requires.
- A successful comparison command is not a proof that two frames were
  comparable. The tool decides comparability from the metadata it has, and
  metadata that is absent or silent about the scenario and the inputs is not
  agreement.
- A blank or stale frame is a capture defect: detect it, do not analyse it.

## Native proof

The real Anki window is required for the interface that lives inside Anki. Use the
stand's native mode for the window, the system dialogs and the real card preview;
a frame captured in Chromium cannot prove how the Qt window or the native dialog
looks, and a native frame that only proves the add-on loaded is not a frame of the
interface.

Containers and virtual displays are legitimate, but name what they prove: a Linux
container run does not confirm the appearance on Windows or macOS. A capture
blocked by an overlapping window, by a white frame or by an unready compositor is
a failed capture, not evidence.

Which native check is mandatory, when a Linux run closes it and what a
platform-specific defect additionally needs are defined in one place,
[visual acceptance](visual-acceptance.md), § "Native acceptance". This section
only says how the native frame is obtained and what it can prove.

## Functional confirmation

The project's own checks confirm that the behaviour, the data semantics and the
build are intact. They are run as their owners define them, and they do not
replace the visual analysis: passing checks with an unacceptable visual result
mean the loop continues.

## When a capability is unavailable

The search for a way forward follows the general contract of `AGENTS.md`
(section "Assignment, scope and outcome") and
[`systematic-debugging`](../../systematic-debugging/SKILL.md): establish the fact
and find a permitted alternative with the tools and context actually available.
No number of attempts and no fixed list of substitutes replaces that judgement,
and repeating an action that has already failed proves nothing new.

- Perception unavailable: look for an equivalent permitted way to obtain a real
  view of the frame — another permitted local path, a different permitted
  provider of the same capability, the toolkit's own rendering into an inspected
  file. If no permitted way exists, the visual analysis is not performed: record
  it as not performed instead of substituting a description of the code.
- Design skill unavailable: proceed with the method of this skill. Its absence is
  not a defect of the task and does not remove the visual requirements.
- Framework documentation unavailable: use the current documentation of the
  installed version and the component analysis if available; verify in the build.
- Stand unavailable: diagnose per
  [`systematic-debugging`](../../systematic-debugging/SKILL.md) and look for a
  permitted equivalent proof; never present a browser-only result as full
  acceptance.
- Native proof unavailable: the acceptance contract in
  [visual acceptance](visual-acceptance.md) defines what stays open and what is
  recorded; the criteria are not weakened to close it.

Turn to the owner only when a genuinely unavailable fact, his permission or a
decision that is exclusively his is needed, or when the absence of any reasonable
permitted path is proven and his answer can help. Do not ask him to choose a
tool, a wording or an ordinary technical solution, and do not use a question as a
substitute for the search.

## Boundaries

- Do not build a parallel renderer, a private copy of the vision toolkit, of the
  design skill, of the documentation server, or of the project's visual stand.
- Do not send personal decks, private screenshots or other protected data to
  unverified or unauthorised services, and do not treat a configured service as
  authorisation.
- Do not let tool availability dictate the task scope: if a tool is missing, the
  requirement does not disappear, the proof stays outstanding.
