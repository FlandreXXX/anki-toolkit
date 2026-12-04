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
- the existing layout primitives — the shell, the section header, the settings
  row, the panel — rather than a parallel grid.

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

## Areas the loop will meet

The interface of this project contains, and future visual work will meet:

- a visual hierarchy: a top bar with the product and the theme, a navigation rail,
  a main section, a persistent action footer;
- a palette with semantic roles: canvas, navigation, surface, border, input
  border, text, muted text, accent, on-accent, selected, error, track — with a
  light and a dark definition, and an inherited mode where the platform decides;
- typography with an interface scale and a separate treatment for Japanese
  content, where the fallback chain decides whether the text renders at all;
- a spacing and geometry scale expressed in the components and the layout
  primitives;
- components: buttons with primary, ghost, icon and danger variants, switches,
  inputs, selects, ranges, panels, notices, empty states, dialogs, operation
  progress;
- themes: light, dark and inherited from Anki;
- graphics: the tone accent plot in the preview, in the editor variants and on
  the rendered card;
- states: empty, loading, error, selected, disabled, invalid input, long text in
  Russian and Japanese, large lists, extreme plot parameters.

Treat this list as a map of what exists, not as a specification of values. The
values are read from the actual sources.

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
- It must not promote a captured frame to an approved visual baseline without a
  separate decision by the owner.

Staying clear of the canonical files keeps them usable by the tooling that owns
them, and keeps this skill a method rather than a second source of truth.

## When the design system is missing or contradictory

- Missing: rely on the agreed requirements, the product constraints and the
  existing patterns; make the decisions that were delegated, record them in the
  task materials, and proceed. Do not invent a whole identity for a small task.
- Contradictory: establish which decision is current, by whom it was made and
  what its scope is. Prefer the resolution that keeps the product coherent. Do
  not silently weaken a stricter agreed requirement, and do not resolve a real
  product decision on the owner's behalf.
