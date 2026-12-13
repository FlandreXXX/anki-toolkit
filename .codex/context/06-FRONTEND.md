# Frontend

## Source and application owners

The configuration window is a Svelte 5/TypeScript application compiled with Vite, Tailwind and local UI primitives. [package.json](../../frontend/package.json), [pnpm lock](../../frontend/pnpm-lock.yaml) and [vite.config.ts](../../frontend/vite.config.ts) own the stack and build. Edit the source below, never the generated bundle.

| Source | Responsibility |
| --- | --- |
| [main.ts](../../frontend/src/main.ts), [App.svelte](../../frontend/src/App.svelte) | Mount and application coordination: initialization, current page, config draft/saved state, navigation/confirmation, theme, source operations, progress, editor lifecycle, dictionary revision and submitted analyses. |
| [Appearance.svelte](../../frontend/src/Appearance.svelte) | Display controls and example/personal/query preview. [ColorField](../../frontend/src/lib/components/ColorField.svelte) and [NumberControl](../../frontend/src/lib/components/NumberControl.svelte) are shared input components. |
| [Analysis.svelte](../../frontend/src/Analysis.svelte), [analysis-query.svelte.ts](../../frontend/src/analysis-query.svelte.ts) | Request form, mode selection, result/diagnostic rows and edit handoff. `AnalysisQuery` owns submitted request state; results are accepted only for the current submission and dictionary revision. |
| [Dictionaries.svelte](../../frontend/src/Dictionaries.svelte) | Catalog/installations, ordered priority, source actions, update and confirmation UI. Actual operations go through the native host and service. |
| [Words.svelte](../../frontend/src/Words.svelte), [Editor.svelte](../../frontend/src/Editor.svelte) | Paginated personal entries, search and CRUD interactions; editor draft uses Python segmentation, explicit per-mora levels and previous entry for stale-write detection. |
| [Confirm.svelte](../../frontend/src/Confirm.svelte), [lib/components/ui](../../frontend/src/lib/components/ui), [style.css](../../frontend/src/style.css) | Shared dialog/presentation primitives and scoped window styling. Avoid a parallel visual system or global Anki theme changes. |

The app owns UI drafts and lifecycle; it is not the persistent source of truth. Configuration saves require host confirmation; source/word changes persist via shared Python. Page/request changes must not permit late responses to replace the current page or form. `AnalysisQuery.current` is tied to dictionary revision, `refresh` only renews a submitted matching query, and `check` discards superseded results. Words has its own request sequence. For Japanese IME, preserve composition semantics and avoid premature submission/segmentation. Change visible states with the actual application, not a hard-coded demonstration.

## Bridge and types

The host provides the normalized locale in the page metadata before the app mounts and supplies the initial theme through the bridge. The `anki-toolkit:theme` event updates the palette independently of the configuration draft. Preserve `appearance.theme` for file and CLI compatibility. [Message formatting](../../frontend/src/lib/format.ts) is shared by the configuration and contour bundles. The card bundle imports only the contour catalog.

[bridge.ts](../../frontend/src/bridge.ts) defines `Contract`, `Config`, `Analysis`, `EntryView`, `Source`, `Progress` and typed action arguments/replies. `connect` distinguishes a native host and the browser test transport. `start` allocates an increasing request ID and resolves a pending promise through the immediate callback or namespaced reply event; `call` returns the promise. `BridgeError` retains machine diagnostics. Native dispatch is in [config_dialog.py](../../src/anki_toolkit/anki/config_dialog.py) and [UiModel.run](../../src/anki_toolkit/anki/ui_model.py); see [05](05-ANKI-INTEGRATION.md). Update both ends and contract tests when actions or shape change. Do not create a second production transport or move storage, reading selection or validation into JavaScript.

## Geometry and design boundary

[lib/pitch/contour.ts](../../frontend/src/lib/pitch/contour.ts) owns deterministic geometry: `ContourInput`, `ContourStyle`, `contourLayout`, `displayRanges`. It consumes mora boxes and actual levels, groups contiguous tone runs, places transitions at mora boundaries, computes stroke/padding/rounded path and a continuous vertical gradient. Corners are constrained by glyph ink clearance; a known following tone creates a tail, unknown continuation does not. Invalid/missing tones return no contour, not a guessed accent. The localized description and the accessible label belong to [PitchContour.svelte](../../frontend/src/lib/components/PitchContour.svelte): the geometry module receives no locale and no catalog.

[PitchContour.svelte](../../frontend/src/lib/components/PitchContour.svelte) measures rendered glyph ink using canvas and DOM metrics, including baseline and CSS zoom, adjusts spacing at tone changes and remeasures on ResizeObserver/font/viewport changes. The measured layout is passed to the geometry owner. Do not replace actual metrics with character-count widths or a fixed font. Keep shared styling consistent across appearance, analysis, words and editor; Python [Config](../../src/anki_toolkit/core/config.py) owns validation of persisted display settings, and TypeScript ranges must agree with it. [Pitch accent](04-PITCH-ACCENT.md) owns morae and tone values; no visual refactor may reinterpret them.

## Build and checks

[card-pitch.svelte.ts](../../frontend/src/card-pitch.svelte.ts) mounts the same component on the Toolkit elements of the current card. [card.ts](../../frontend/src/lib/pitch/card.ts) resolves local CSS over saved settings and adaptive defaults, and releases mounts when the host replaces the card. The inline component scales default geometry with the effective font size and scrolls locally. [contour-cache.ts](../../frontend/src/lib/pitch/contour-cache.ts) bounds reuse of glyph metrics and paths. Font loading invalidates measurements and colors are applied independently of the geometry.

Vite emits the configuration bundle and a separate card bundle with scoped CSS. Both resource directories are ignored build output and are packaged in distributions. See [08](08-DEVELOPMENT-ENVIRONMENT.md) and [visual testing](../../docs/visual-testing.md) for the exact commands.

Use [test_ui_contract.py](../../tests/test_ui_contract.py) for types/actions/progress/ranges, [test_contour_geometry.py](../../tests/test_contour_geometry.py) with [contour_geometry.mjs](../../tests/contour_geometry.mjs) for real TypeScript geometry, and [test_visual_browser.py](../../tests/test_visual_browser.py) for built UI interaction, delayed replies, IME, themes, compact layout and the four contour surfaces. For any user-visible change follow [visual-development](../../.agents/skills/visual-development/SKILL.md) including direct inspection of the rendered images and native Anki acceptance; a browser screenshot is not a result from the native Anki environment. [07 Verification](07-VERIFICATION.md) distinguishes geometry, functional and visual evidence.
