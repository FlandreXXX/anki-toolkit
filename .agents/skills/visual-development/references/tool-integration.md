# Tools inside the loop

This reference owns the division of responsibilities: which capability answers
which question of the loop, and what to do when the preferred implementation is
not available. It is not a catalogue of plugins, and it does not pin the skill to
one agent environment, model or provider.

The skill is environment independent. The capabilities below are what the loop
needs; the named tools are the preferred implementations in the current
environment, not a hard requirement. Discover the actual tool names, argument
schemas and availability in the running session before relying on any of them;
never hardcode server identifiers, machine paths, profiles, ports, keys, model
versions or the number of the current pull request into the permanent skill or
into the task notes.

## Division of responsibilities

| Capability | What it answers | Preferred implementation |
| --- | --- | --- |
| Perception of images | What does this frame actually show, and what is wrong with it? | The vision toolkit and its UI-restoration workflow. |
| Design criticism and shaping | Is the design direction right, and which concrete changes follow? | The installed design skill: critique and shaping playbooks, targeted refinement playbooks, technical audit, final polish. |
| Framework documentation and component correctness | Is this component written the way the framework intends, and is the documentation current? | The framework's documentation server: section listing, documentation retrieval, component analysis. |
| Code navigation and impact | Where is this symbol used, and what does a change reach? | The code intelligence server for the project's languages. |
| Past decisions | What was agreed earlier about this surface, and is it still valid? | Project memory, checked against the current sources. |
| Reproducible renders and interaction | What does the built interface look like in a controlled state? | The project's visual stand: capture CLI and browser automation. |
| Native proof | What does the real Anki window, the real dialog and the real card look like? | Anki Desktop with Qt WebEngine under a virtual display, as the stand provides. |
| Functional confirmation | Does the feature still work, and is the plot semantically correct? | The project's own checks. |

## Perception of images

Use it, do not mention it. Every finding that claims something about a frame
comes from actually looking at that frame.

In the current environment this capability is the vision toolkit. Its tools, as
named today, cover the questions of the loop; rediscover the names and argument
schemas in the running session and do not treat this list as a contract:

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
  the regions to look at, it does not judge the quality of the difference.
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
looking again at the image.

The service behind the perception capability is the one configured for this
environment and is treated as authorised for interface screenshots that contain
no protected data. Anything else — a personal deck, a private card, a frame with
user content — needs explicit permission before it leaves the machine. If the
authorised path itself is unavailable, a different external service is not an
automatic substitute: ask, or record the analysis as not performed.

## Design criticism

The installed design skill is a critic and a shaper, not the source of truth.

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

Treat the framework's own rules as binding for the framework's code.

- List the documentation sections and fetch all relevant ones in one call instead
  of guessing an API from memory; the framework changes faster than training data.
- Run the component analysis tool on the components being written or changed, and
  apply its findings before the render. Fix the component, not the report.
- When that analysis tool is not exposed, use the project's own component and type
  checker as the substitute, and read the current documentation of the installed
  version. The substitute is named honestly in the report; it is not described as
  the framework's own analysis.
- Verify the final result in the real build: a component that passes the analysis
  can still break in the bundle or in the embedded engine.

## Code navigation and impact

Use semantic navigation for semantic questions: where a symbol is defined, who
references it, what implements an interface, what a change reaches. Use text
search for literals, comments, configuration, styles and resource names. When the
semantic server is unavailable, say so and use text search; an empty semantic
answer does not prove that nothing references the code.

Semantic navigation covers the languages the server actually understands. For the
markup and styles of the interface — component templates, class names, CSS custom
properties — the honest way to find the users of a token or a rule is text search
over the sources, and the framework's own checker for component correctness.

For the visual loop this mostly answers one question: which surfaces does this
change reach. That answer decides the scope of the re-check.

## Past decisions

Project memory is valuable for one thing here: the design and product decisions
made earlier, including the reasons. Retrieve them, then verify against the
current code and configuration, because memory is a historical record and not a
guarantee of the current state. Do not turn an outdated note into a requirement,
and do not extend the task because of something remembered.

When there is no memory capability, the same evidence is read from the repository
itself: the documentation of the affected area, the history of the files, the
recorded task materials and the current agreement. The step does not disappear;
only its source changes.

## Reproducible renders

The project's own stand is the source of frames. Its commands, scenario registry,
inputs and metadata are owned by the project documentation and by the stand
itself — read them at the moment of use, never copy the current list into a
permanent instruction.

- Use the documented capture commands with the documented scenario names.
- For a state that the registry does not cover yet, the state must still be
  judged. A driver exposes hover, focus, disabled and error states through a
  frame; a static capture of the default state does not. Reach that state with the
  stand's own means — an extended scenario when the task permits changing the
  stand, or an equivalent capture of the real build through the same engine — and
  record which route was used.
- If neither is possible within the task, record the gap in the report, name the
  check as not performed for that state, and raise it to the owner as a limitation
  of the evidence. Do not downgrade the state to "probably fine" and do not close
  the acceptance on it.
- Read the stand's metadata for every run and keep it with the images. It records
  what the frame actually is.
- A blank or stale frame is a capture defect: detect it, do not analyse it.

## Native proof

The real Anki window is required for the interface that lives inside Anki. Use the
stand's native mode for the window, the system dialogs and the real card preview;
a frame captured in Chromium cannot prove how the Qt window or the native dialog
looks, and a native frame that only proves the add-on loaded is not a frame of the
interface.

Containers and virtual displays are legitimate, but name what they prove: a Linux
container run does not confirm the appearance on Windows or macOS. A capture
blocked by an overlapping window, by a white frame or by an unready compositor
is a failed capture, not evidence.

The native proof is owed on the platform the change is delivered for. When the
stand is available only on Linux while the product ships on Windows, the Linux
frame is the delivered native evidence of this task and the report states that the
Windows and macOS appearance stays unverified; it is not turned into a permanent
blocker, and it is never replaced by a Chromium frame described as native. What
the assignment requires is read from the assignment and `AGENTS.md`, not from this
skill.

## Functional confirmation

The project's own checks confirm that the behaviour, the data semantics and the
build are intact. They are run as their owners define them, and they do not
replace the visual analysis: passing checks with an unacceptable visual result
mean the loop continues.

## When a capability is unavailable

- Perception unavailable: look for an equivalent permitted way to obtain a real
  view of the frame. If there is none, the visual analysis is not performed —
  record it as not performed. Reading the code is not a substitute. A handful of
  distinct, documented attempts is the reasonable search; repeating the same
  failing call is not, and the search ends in the recorded limitation.
- Design skill unavailable: proceed with the method of this skill. Its absence is
  not a defect of the task and does not remove the visual requirements.
- Framework documentation unavailable: use the current documentation of the
  installed version and the component analysis if available; verify in the build.
- Stand unavailable: diagnose per
  [`systematic-debugging`](../../systematic-debugging/SKILL.md) and look for a
  permitted equivalent proof; never present a browser-only result as full
  acceptance.
- Native proof unavailable: report the limitation, keep the affected acceptance
  open, and do not weaken the criteria to close it.

## Boundaries

- Do not build a parallel renderer, a private copy of the vision toolkit, of the
  design skill, of the documentation server, or of the project's visual stand.
- Do not send personal decks, private screenshots or other protected data to
  unverified or unauthorised services.
- Do not let tool availability dictate the task scope: if a tool is missing, the
  requirement does not disappear, the proof stays outstanding.
