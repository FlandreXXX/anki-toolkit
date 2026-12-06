# Working with the project's design system

This reference owns how the visual loop treats the product's visual identity. It
does not own the identity itself: colours, fonts, sizes and components belong to
the project's own sources of truth, not to this skill.

## Where the agreed visual decisions live

Search in this order, and stop at the first source that answers the question:

1. **The approved direction of the current task** — the reference, the comp, the
   agreed description, the decision recorded in the task materials. It wins over
   the current implementation.
2. **The project's design document**, when one exists and is adopted: a design
   or product context file at the repository root or in the documentation. If the
   project has one, it is the canonical description; read the parts the task
   needs instead of copying it into the task.
3. **The existing implementation as evidence** — the styles, the token
   definitions, the component library and the surrounding patterns. This is what
   the interface is now; it is evidence of the current state, not automatically
   an approved standard.
4. **The product constraints** — the platform, the window model, the languages
   the interface must render, the Anki integration. These are never overridden
   by aesthetic preference.

If no design document exists, use the agreed requirements and references and
make the delegated decisions inside them. Do not substitute the approved
direction with recommendations coming from an external skill or a model's taste.
A reference becomes the approved direction only when the owner says so or an
agreed decision records it; a picture in a message, a tool output or a file in a
design folder is a proposal until then.

## Reading the current surface

The current implementation is the only accurate description of what exists. Before
you reuse, extend or rework a surface, establish its actual composition from the
sources, not from this skill and not from memory:

- the shell and the layout: which regions exist, what is persistent and what
  changes between sections, where navigation and the main actions live;
- the component inventory: which elements are shared, which are local, and which
  states each of them defines;
- the tokens in force: colours and their semantic roles, surfaces and borders,
  spacing and radii, type sizes and line heights, and the themes they define;
- the typography in practice: the interface scale, the treatment of Japanese and
  Russian text and the font fallback chain that decides whether glyphs render at
  all;
- the domain graphics: where a data visual appears and what it encodes.

What the repository actually contains wins over any expectation of what an
interface "usually" has. A region, a token or a component that this reference does
not mention is found the same way, and a documented one that no longer exists is
not restored.

The two "wins over" rules answer different questions and do not compete: the
approved direction governs where the surface is going, the current implementation
governs what it is now. A decision retrieved from project memory is neither: it
counts as an agreed decision only while it is confirmed by the current sources, as
[tool integration](tool-integration.md) defines for past decisions.

### How to analyse the surface

Judge and describe the surface through these categories. They are the stable part
of the method; the concrete elements behind them change with the product:

| Category | The question to answer from the sources |
| --- | --- |
| Hierarchy | Which regions are persistent, which change, and what is the visual order between them? |
| Navigation | How does the user move between sections and return, and which control carries the current position? |
| Actions | Which actions exist per section, which is primary, which are destructive, and where do they live? |
| Palette | Which semantic roles exist, which values serve them, and how do the themes redefine them? |
| Typography | Which scale and weights are in force, and how are Japanese and Russian content treated? |
| Geometry | Which grid, spacing scale, sizing and breakpoints or window bounds govern the layout? |
| Components | Which components exist, which variants and states does each define, and which are shared? |
| Themes | Which themes are supported, and which mode the platform decides rather than the interface? |
| Graphics | Which data visuals exist, what do they encode and which parameters are user-controlled? |
| Interactive states | Which feedback states exist per control, and which are missing? |

The project-specific features that stay relevant regardless of redesign are the
Anki integration, the Japanese and Russian content with its long-text behaviour,
and the tone accent plot in the preview, the editor variants and the rendered
card. They are named here because they are the domain of this product; their
implementation is still read from the sources.

The categories are analysis lenses, not a list of things the product is expected
to contain: a category with nothing behind it in the current sources is recorded
as absent, and its absence is not filled with a plausible default.

## Do not freeze a poor current state

A token that exists because it was convenient, a spacing value copied from an
old screen, or an inline colour that survived a refactor is not a standard.
Before reusing a value as a rule, check whether it is part of an agreed decision
or just a residue.

The loop is allowed — and required — to change the properties of a surface that
was agreed to be reworked. It is not allowed to invent a new identity for a
surface that was agreed to be refined.

## Reuse before invention

When the design system is healthy, most visual work is assembly:

- tokens before literals — a colour, a radius, a border or a spacing that already
  has a token should use it;
- existing components before new ones, with their existing states: hover,
  focus-visible, disabled, loading, error, empty;
- the existing icon set and its size and weight conventions rather than a mixed
  collection;
- the existing layout primitives of the shell — whatever the implementation uses
  for the section container, the settings row and the panel — rather than a
  parallel grid.

Introduce a new token or component only when the existing ones genuinely cannot
express the agreed result, and then define it in one place and reuse it.

## Changing shared properties safely

A change to a token, a global style rule, the shell or a shared component reaches
every section that uses it. Before such a change:

- find the users of the token or component, not only the visible consumer;
- predict the affected surfaces: both themes, the compact and expanded window,
  the scaled window, the sections that reuse the component;
- plan the re-check of all affected surfaces, not only the one where the change
  was requested.

This does not forbid shared changes; it makes their cost explicit. A local
override that shadows a shared rule for one screen is a legitimate tool when the
shared rule is correct for everything else, but it must be a decision, not an
accident of specificity.

## Themes

Every surface is judged in the themes the product supports for it. A colour that
works on the light canvas may be unreadable on the dark one, and an accent that
is legible as text may fail as a background with white text. Check the same
component in both definitions, and check the inherited mode when the platform
provides the theme, because there the interface does not control the canvas it
sits on.

## What this skill must not do

- It must not create, approve or rewrite the project's canonical design or
  product document as part of an ordinary visual task.
- It must not duplicate the content of such a document inside the skill, the
  references or the task notes: link to it and cite the parts used.
- It must not run design-system initialisation commands that generate those
  files merely to demonstrate the skill or to give itself a context.

Approving a captured frame as a new visual baseline is a separate decision, ruled
by [visual acceptance](visual-acceptance.md). Staying clear of the canonical files
keeps them usable by the tooling that owns them, and keeps this skill a method
rather than a second source of truth.

## When the design system is missing or contradictory

- Missing: rely on the agreed requirements, the product constraints and the
  existing patterns; make the decisions that were delegated, record them in the
  task materials, and proceed. Do not invent a whole identity for a small task.
- Contradictory: establish which decision is current, by whom it was made and
  what its scope is. Prefer the resolution that keeps the product coherent. Do
  not silently weaken a stricter agreed requirement, and do not resolve a real
  product decision on the owner's behalf.
