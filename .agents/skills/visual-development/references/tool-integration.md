# Tools inside the loop

This reference owns the division of responsibilities: which capability answers
which question of the loop, which implementations are preferred in this project,
what may be sent to them, and how to find a permitted substitute. The single
owner of the acceptance criteria is [visual acceptance](visual-acceptance.md),
and the conditions of a frame are owned by
[visual workflow](visual-workflow.md); this file does not restate them.

The skill is independent of the agent environment. The capabilities below are what the loop
needs; the named tools are the preferred implementations in the current
environment, not a hard requirement. Discover the actual tool names, argument
schemas and availability in the running session before relying on any of them;
never hardcode server identifiers, machine paths, profiles, ports, keys, model
versions or the number of the current pull request into the permanent skill or
into the task notes.

## Division of responsibilities

| Capability | What it answers | Preferred implementation here |
| --- | --- | --- |
| Image perception | What does this frame actually show, and which visual defects does it contain? | The agent's available image-perception capability, supported by local crops, measurements and image comparisons when needed. |
| Design criticism and shaping | Is the design direction right, and which concrete changes follow? | The visual review method of this skill; Impeccable playbooks when available and relevant. |
| Framework documentation and component correctness | Is this component written the way the framework intends, and is the documentation current? | Current framework documentation and component analysis, preferably through Svelte MCP (for example, `svelte-autofixer`). |
| Code navigation and impact | Where is this symbol used, and what does a change reach? | Semantic navigation, preferably through Serena; text search for markup, classes and custom properties. |
| Past decisions | What was agreed earlier about this surface, and is it still valid? | Retrieval of project decisions, preferably through Hindsight, verified against the current sources. |
| Reproducible renders and interaction | What does the built interface look like in a controlled state? | The project's visual stand for reproducible evidence; Playwright CLI for interactive browser work when needed. |
| Native proof | What do the actual Anki window, native dialog and rendered card look like? | Anki Desktop with Qt WebEngine, in the stand's native mode inside its Linux container. |
| Functional confirmation | Does the feature still work, and is the plot semantically correct? | The project's own checks. |

Named tools are discovery pointers, not additional dependencies. Another
permitted implementation of the same capability is acceptable if it preserves
the project contracts and provides equivalent evidence. Reading the code is
not image perception, and a type check is not the framework's component
analysis.

## Image perception

Every finding about the visual appearance of a frame must come from actually
inspecting that image. Prefer the image-perception capability available in the
current agent environment. An equivalent permitted image-analysis tool may be
used when the agent cannot inspect the image directly.

The requirement is independent of any specific harness, model, provider or tool.
Discover and verify the actual available mechanism before relying on it. Do not
assume that producing a screenshot, receiving its path or reading a textual
description means that its visual contents have been inspected.

Use the following capabilities according to the current visual question:

- Inspect the complete frame to understand composition, hierarchy, alignment,
  density, contrast, balance and the relationships between elements.
- Inspect the relevant detail at an appropriate resolution. Use local image
  cropping when the original frame does not expose small text, thin borders,
  icon strokes or other details clearly enough.
- Compare the current frame with the relevant baseline or approved reference.
  Inspect comparable images together when the available capability supports it.
- Use DOM geometry, computed styles and objective image measurements to verify
  coordinates, dimensions, spacing, exact colours and other quantitative
  properties. Do not treat visual estimates as measurements.
- Use the project's comparison mechanism or an equivalent local image-difference
  tool to locate changed regions when useful. A pixel diff is evidence of a
  difference, not a judgement of its visual quality.
- For reference-driven implementation, establish the existing architecture,
  components and tokens before comparing the real implementation with the
  reference. Do not turn the reference into a substitute implementation.
- Use OCR only for a specific text-extraction question when necessary. OCR,
  accessibility snapshots and DOM inspection do not replace image perception.

Additional rendering and image processing may support local experiments, but
do not replace the required evidence from the project stand.

When perception is supplied by another model or external tool, establish that
the image itself was passed to an authorised capability. Its descriptions are
observations, not exact measurements or the final acceptance decision. Verify
small details through appropriate crops and objective evidence. Do not claim
direct visual inspection when only a textual description was available.

Record the route used to inspect the images with the evidence. Follow the
external-service restrictions below, including when a capability is integrated
into the current agent environment.

If no permitted capability can inspect the images, follow the unavailability
procedure below; the visual acceptance criteria remain outstanding.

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

The visual review method of this skill is the primary design-analysis contract.
An external design skill can provide supplementary critique and design guidance,
but it is not the source of truth. Discover the capabilities that are actually
available before relying on them. Their absence does not block design work or
change the project's acceptance criteria.

Apply the following constraints to any external design-analysis tool or skill:

- Use only the capabilities relevant to the current decision; do not run the
  entire toolset by default.
- Check whether its recommendations apply to the project's desktop interface:
  responsive-web patterns, marketing composition and motion suggestions rarely
  transfer to a fixed Qt window.
- Treat technical audits, anti-pattern detection and final polish as additional
  checks, not substitutes for visual analysis and acceptance. A clean detector
  result does not establish composition, spacing or rendered quality.
- Do not allow the tool to create or overwrite canonical design or product files
  as a side effect outside the authorised scope.

Impeccable is one suitable implementation. When it is available and relevant,
use its critique and shaping playbooks for direction and independent judgement,
its targeted refinement playbooks for specific findings, and its technical audit
and final polish after the visual analysis. Discover the relevant playbook in
the installed skill rather than maintaining a command catalogue here.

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

The semantic tool selected by the "Code navigation" rules of `AGENTS.md` answers
where a symbol is defined, who references it, what implements an interface and what
a change reaches. Use text search for literals, comments, configuration, styles and
resource names. Fall back to text search only after that tool actually failed —
absent from the tool set, rejecting the operation, or empty at a corrected position
— and say so; an empty semantic answer does not prove that nothing references the code.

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

For interactive browser development and investigation, prefer Playwright CLI
when it is available and appropriate. It complements the project stand; it does
not replace its scenario registry, capture commands or acceptance evidence.

Before using Playwright CLI, load its official installed agent skill when
available and establish the actual interface of the installed version.
If the skill is unavailable, consult the official documentation and local
command help. Do not duplicate its evolving command reference in this skill.

Use browser automation to reach and inspect real application states, including
interaction, focus, hover, scrolling, dialogs, theme changes and error states
when they are relevant to the assignment. Inspect DOM geometry, computed styles,
console output and network activity when they answer a concrete question.

Use a separate task-scoped browser session and controlled inputs. Before use,
establish where the tool writes task artefacts and configure its supported
output location or invocation so that generated snapshots, screenshots, traces,
logs and saved session state remain in the permitted local task area, as defined
by `AGENTS.md`. Use session- or run-unique output directories or filenames
within that area to prevent concurrent or subsequent runs from overwriting
each other's evidence and associated metadata. Verify the actual output
location; do not leave generated task artefacts elsewhere in the working tree
or track them in Git. Avoid collecting
authentication state or other sensitive material unless necessary and authorised.
Do not attach to an existing personal browser profile or reuse its authentication
state without permission. Close the task-owned session when it is no longer
needed; do not close unrelated sessions.

Accessibility snapshots help navigate and understand the page. They are not
screenshots. After a meaningful visual change, capture the affected state and
actually inspect the resulting image through the available image-perception
capability, even when the CLI documentation prefers snapshots for ordinary
browser interaction.

Use the project's documented local serving and rendering mechanisms. For
isolated experiments, use a permitted loopback HTTP server when appropriate
rather than weakening browser security restrictions.

If Playwright CLI is unavailable or unsuitable for the required state, follow
the unavailability procedure below; the visual requirement remains.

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
  view of the frame, including another available image-perception mechanism or
  an inspected image produced through a permitted capture path. If no permitted
  way exists, the visual analysis is not performed: record it as not performed
  instead of substituting a description of the code.
- Interactive browser automation unavailable or unable to reach the required
  state: use the project stand's existing capabilities or another permitted
  mechanism that preserves the required build, scenario, engine and capture
  conditions. Record any affected state that could not be reached and inspected.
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

Turn to the owner only when a necessary fact cannot be obtained, an explicit
permission or decision reserved to the owner is required, or no reasonable
permitted alternative can be found and the owner's answer can help. Do not ask
the owner to choose a tool, wording or an ordinary technical solution, and do
not use a question as a substitute for the search.

## Boundaries

- Do not build a parallel renderer, a private copy of an image-analysis tool,
  a browser-automation tool, a design skill, a documentation server, or the
  project's visual stand.
- Do not send personal decks, private screenshots or other protected data to
  unverified or unauthorised services, and do not treat a configured service as
  authorisation.
- Do not let tool availability dictate the task scope: if a tool is missing, the
  requirement does not disappear, the proof stays outstanding.
