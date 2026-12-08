# Frontend

The Svelte application that renders the Anki configuration window: its structure,
state, the bridge from the JavaScript side, the single owner of contour geometry,
styling, the bundle build and the checks that cover it. The build and capture
commands are in [`docs/visual-testing.md`](../../docs/visual-testing.md); the
procedure for any visible change is the `visual-development` skill. This document is
the map of the code.

## Shape of the application

```text
frontend/src/
  main.ts                  mounts App on #app
  App.svelte               shell: page switch, draft configuration, dirty/save,
                           operations, progress, editor and confirmation state
  Appearance.svelte        theme, colours, contour metrics, live preview
  Dictionaries.svelte      installed sources, catalogue, priority, updates
  Words.svelte             paged list of user entries
  Editor.svelte            create/edit one user entry, tone per mora
  Analysis.svelte          the word analysis page and its result view
  Confirm.svelte           confirmation dialog (shadcn-svelte alert dialog)
  analysis-query.svelte.ts reactive query object shared by the page and the preview
  bridge.ts                the typed Python contract and the transport
  lib/pitch/contour.ts     the single owner of contour geometry and style ranges
  lib/components/PitchContour.svelte  measures glyphs, renders the computed path
  lib/components/ui/       shadcn-svelte component set (button, select, dialog, …)
  lib/components/ColorField.svelte, NumberControl.svelte   project controls
  lib/utils.ts             class merging, hex validation
  style.css                Tailwind layers, theme tokens, the dark variant
```

`App.svelte` owns the `Page` union (`appearance`, `dictionaries`, `words`,
`analysis`, `about`), the draft/saved comparison that drives `dirty`, the navigation,
the operation and progress state, and the single place where the close request is
answered. A page added to the navigation is added there.

## State and data flow

The application is not a store-based SPA; state is Svelte 5 runes held by the shell
and passed down as props:

- `config` is the editable draft; `saved` is its serialised saved form, so `dirty` is
  a value comparison rather than a flag that can drift;
- `dictionaryRevision` is bumped by any dictionary mutation and invalidates the
  cached analysis queries (see `analysis-query.svelte.ts`: a submission carries the
  revision it was made under, and `current` returns `null` when the revision moved);
- `operation` and `progress` track a long-running background action, including its
  cancellation identifier;
- the editor is a modal state of the shell, not a route.

Data arrives only through `bridge.ts`. A page that computed a domain fact locally
(for example morae, or a contour tone) would duplicate a Python or `contour.ts`
contract; the payloads arriving from `initialize`, `sources`, `entries`, `entry`,
`analyze` and the operation replies already contain finished morae and contours.

## The bridge from the JavaScript side

`bridge.ts` declares the complete contract in `type Contract` and is the only
module that talks to the host:

- transports: `window.pycmd` when the host marker meta is present, otherwise an injected `window.ankiToolkitTransport` used by the browser harness;
- `connect()` waits for `pycmd` to appear with a deadline in the module and fails loudly when a native host never becomes reachable;
- `start()` returns `{id, result}` so a caller can cancel by identifier; `call()` is the promise form;
- two reply transports converge here: a local action, a synchronous error and the cancellation of the import file dialog come back as the return value of `pycmd(..., receive)` and are handed to the same `receive`, while a background action's completion arrives later as an `anki-toolkit:reply` custom event. The `receive` closure ignores a `null` reply, so an empty callback does not settle a pending request;
- replies are matched by request identifier; a late reply cannot resolve a newer request, but it can still resolve an older `Promise` that is no longer current;
- a failed reply rejects with `BridgeError`, and `message()` turns any rejection into a user-facing Russian sentence.

Correlating a reply with its `Promise` is not the same guarantee as protecting the page state. The consumer owns the second one: `AnalysisQuery.check()` in `frontend/src/analysis-query.svelte.ts` applies its result on success **and** on error only when `this.current === submitted`, and `current` is `null` as soon as `dictionaryRevision()` has moved. A new submission, a `clear()` or a dictionary revision change therefore makes an older result irrelevant. Do not restate that guarantee as a property of the identifier or assume every consumer has it.

The contract types (`Config`, `Entry`, `Contour`, `EntryView`, `EntryPage`,
`Initial`, `Analysis`, `Reading`, `Variant`, `Diagnostic`, `Source`, `Sources`,
`Update`, `Phase`, `Unit`, `Progress`) must stay in step with the Python payloads in
`src/anki_toolkit/anki/ui_model.py`. `Display` metrics in particular mirror
`DisplayConfig`; `displayRanges` in `contour.ts` mirrors `DISPLAY_RANGES` in
`src/anki_toolkit/core/config.py`. What the contract test compares mechanically is
narrower than the whole type list: the action set, the mutation group, the `Phase` and
`Unit` literals and the display ranges. The remaining DTO fields are held together by
the two type declarations and by the browser and native runs.

## Contour geometry: one owner

`frontend/src/lib/pitch/contour.ts` is the single owner of the visual tone contour.
Its header states the contract, and the module really enforces it:

- it depends on no DOM, no page state, no theme singleton, no bridge and no Qt; it
  receives measured mora boxes, the ink box, the morae with tones and the style, and
  returns pure coordinates;
- `contourLayout()` returns `null` rather than inventing a contour when the boxes and
  tones disagree, when a tone is neither `H` nor `L`, or when the metrics are
  degenerate;
- high tone is the horizontal run above the reading, low tone below it; adjacent
  morae of the same tone merge into one run; transitions sit on mora boundaries and
  form steps; the result is one open polyline, not a frame, axis or scatter;
- the colour transition is one vertical gradient from the high level to the low
  level, so a step gets a coherent colour rather than two unrelated strokes;
- the vertical amplitude is not a separate parameter: `highY = stroke / 2` and
  `lowY = height - stroke / 2` with `height = ink.bottom - ink.top + 2 * (padding +
  stroke)`, so the visible rise and fall are derived from the glyph ink, the
  `padding` and the `width`; the sharpness of a step comes from `radius` and the mora
  boundary, both clamped in `polyline()`;
- corner rounding of each turn is limited by the clearance around adjacent glyph
  bounds, computed in `corner()` as a function of the horizontal and vertical
  clearance; the `CORNER_CLEARANCE` constant is used by the DOM-facing component,
  not by `contourLayout()`;
- `displayRanges` **declares** the same intervals as `DISPLAY_RANGES` in `core/config.py`, and `contourLayout()` clamps `width`, `padding` and `radius` to them; a width of zero hides the line without destroying the reading;
- `font_scale` is declared in `displayRanges` but is **not** clamped by the geometry module: `PitchContour.svelte` computes the font size directly as `style.fontScale` times its per-surface base size. The real bound on all four metrics is the validation in `core/config.py:Config.from_mapping()`, and `frontend/src/Appearance.svelte` passes the ranges to `NumberControl.svelte` so the controls cannot offer a value outside them. `contourLayout()` therefore assumes a valid `ContourStyle`; it does not promise to survive an arbitrary one, and a claim of geometric protection against out-of-range input is wrong;
- the tail width is drawn only when the following tone is known.

`PitchContour.svelte` is the DOM-facing component: it measures each glyph with a
canvas and a `ResizeObserver`, feeds the boxes to `contourLayout()`, renders the
resulting path and gradient, exposes an optional per-mora tone interaction for the
editor, and provides an accessible description through `describeContour()`. It also
owns what the geometry module deliberately does not: the base font size per surface,
multiplied by `style.fontScale`, and the inter-mora spacing derived from
`stroke / 2 + CORNER_CLEARANCE`. The per-surface sizes and the spacing constant live
in the component and its module; read them there instead of relying on a copy here. Because
`outline_width`, `corner_radius` and `padding` are absolute CSS pixels while
`font_scale` changes only the reading size, a padding that must follow the font size
is a change of that relationship, not of a configuration value.

Changing a geometry rule means changing `contour.ts` and the expectations in
`tests/test_contour_geometry.py`, which runs the **real** module through Node
(`tests/contour_geometry.mjs`) against independently written expected shapes. A
second geometry implementation — for example "just for the card preview" — is
forbidden: it diverges silently, and no test compares it with the owner.

## Styling and packaging

- Tailwind 4 with the shadcn-svelte component set; `components.json` records the
  registry, aliases and the CSS entry; `lib/utils.ts` holds `cn()` and `validHex()`.
- `style.css` defines the tokens and the `dark` custom variant keyed on
  `[data-theme='dark']`, so the theme is applied by attribute rather than by a class
  flip scattered across components.
- `vite.config.ts` sets `base: './'` (the bundle is served from an add-on path), the
  browser build target for the Anki web view, the output directory
  `../src/anki_toolkit/resources/configuration`, the fixed file names
  `configuration.js` and `configuration[extname]`, the `$lib` alias, and a
  `THIRD-PARTY-NOTICES.md` licence bundle. The exact target and output settings are
  configuration: read `vite.config.ts`, which owns them.
- The two fixed file names are a contract with the add-on: `config_dialog.py`
  exports exactly `configuration.css` and `configuration.js` to the web view. A
  renamed chunk disappears from the window.
- `pnpm-workspace.yaml` carries a release-age exception (`minimumReleaseAgeExclude`)
  for the Svelte version currently pinned. It exists for that pin and is reviewed
  when the dependency is deliberately updated or the need disappears; do not remove
  it to make an install pass, and do not extend or shrink it as part of a
  documentation or check change.

## Visual iteration and checks

Any visible change goes through the `visual-development` loop: baseline capture, one
coherent change, render with the project stand, study the images, fix, and prove the
final state both in the fast browser loop and in the real Anki window. The commands
are owned by [`docs/visual-testing.md`](../../docs/visual-testing.md):

- fast loop — Chromium against the same built bundle with an isolated test
  transport: `tests/test_visual_browser.py`, gated by `ANKI_TOOLKIT_BROWSER_CHECK=1`
  and run in CI on Linux only;
- capture and comparison — `python -m tests.e2e.visual list-scenarios | capture |
  capture-batch | compare`, with `--mode chromium` or `--mode native`;
- native loop — the real Anki window inside the container image, driven by
  `tests/e2e/visual_native.py`.

The type and build checks are `pnpm --dir frontend check` and
`pnpm --dir frontend build`; both run in CI on every job. `tests/test_ui_contract.py`
and `tests/test_visual_images.py` cover the cross-language contract and the image
comparison. Nothing here replaces the visual study of the captured frames.

## Gaps

The renderer is the configuration window only. There is no card-side rendering, no
card template generation and no Anki card preview built by this project; the native
scenarios capture the standard card preview of the fixture deck, which is Anki's own
surface. Treat any card-rendering requirement as a new feature with its own
architecture, not as an existing behaviour.

## Checks

`pnpm --dir frontend check` (svelte-check with `frontend/tsconfig.json`),
`pnpm --dir frontend build` (Vite), `tests/test_ui_contract.py` (bridge actions,
phases and units, display ranges), `tests/test_contour_geometry.py` (geometry),
`tests/test_visual_browser.py` (the built bundle in Chromium),
`tests/test_visual_images.py` (frame comparison), and the opt-in capture and native
runs. [`07`](07-VERIFICATION.md) places them in the verification map;
`tests/benchmarks/test_visual_benchmarks.py` measures only page readiness, PNG
writing and PNG comparison, so it is not evidence for geometry.
