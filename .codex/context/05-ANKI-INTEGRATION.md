# Anki integration

## Host boundary and lifecycle

[Configuration](../../docs/configuration.md) owns the public Desktop window contract. Only the native adapter imports Anki/Qt; core and CLI run without them. The real add-on folder entry is [launcher.py](../../src/anki_toolkit/anki/launcher.py): it places its vendor directory on the import path and calls `register` in [config_dialog.py](../../src/anki_toolkit/anki/config_dialog.py). The E2E test harness installs the wheel and copies this launcher as the add-on folder's `__init__.py`; the ordinary package import does not register Anki actions. Do not introduce a separate production server, Electron app, or second Python core.

`register` establishes the native config action, exports the restricted built web assets and initializes default configuration. Its `open_config` closure reuses an active dialog, otherwise reads `getConfig`, validates through `Config.from_mapping`, checks resource existence, determines the data directory and opens `ConfigDialog`. Null dictionary directory defaults to `dictionary_directory(addon)` in [anki/__init__.py](../../src/anki_toolkit/anki/__init__.py), returning `user_files/dictionaries` beneath the add-on. The config action does not require the collection as a database for dictionary state. The dialog owns close/done lifecycle and job cancellation; the shared core owns dictionary and linguistic operations.

## Bridge and state owners

[config_dialog.py](../../src/anki_toolkit/anki/config_dialog.py) owns native `AnkiWebView`, request dispatch and side effects. [ui_model.py](../../src/anki_toolkit/anki/ui_model.py) owns `UiModel`, `analysis_view`, `entry_view`, `segmentation`, validation of UI-facing inputs and snapshot/page projections; it delegates to `DictionaryService` and `analyze_request`. It is not an alternative linguistic engine. [bridge.ts](../../frontend/src/bridge.ts) is the other side of the same protocol; change it together with affected Python contracts.

- `ConfigDialog._bridge` accepts the namespaced request with exactly id/action/args, checks the bounded payload and increasing safe integer ID, and dispatches explicitly. Synchronous actions return a typed reply; asynchronous actions resolve by ID via the namespaced reply event. Unknown actions and invalid arguments are rejected, not forwarded as arbitrary Python.
- `_local` owns initialize, saveConfig, segment, update claim, openDirectory, importDecision, cancel and close. Config save is validated, cannot change the dictionary directory via appearance draft, writes through Anki and reads back the result. Import uses a native file dialog; replacement is confirmed against the matching pending job.
- `_start` owns job groups, progress, cancellation and completion using Anki's task manager with `uses_collection=False`. Mutation and update groups prevent conflicting same-group jobs; frequent read results are associated with their requests. Progress is sent on the main thread. The alive flag prevents events after disposal.
- `UiModel.run` handles background actions including sources, entries, existing, save/remove entry, analyze, priority, check/install/verify/rebuild/update/remove source. User mutations invalidate cached entries; reads use source snapshots. The actual contract is implemented by the dictionary service, not by the WebView.
- The configured update check is throttled by the registration closure, and the UI claims it explicitly. It is not automatic installation. Appearance/config and personal dictionary persistence have separate owners.

## Resources and limits

The two products served by Anki are `resources_dir()/configuration` and `resources_dir()/card-pitch`. [Vite config](../../frontend/vite.config.ts) and [frontend context](06-FRONTEND.md) own generation. The wheel packages both, and the adapter exports the specific JS and CSS files.

[card_pitch.py](../../src/anki_toolkit/anki/card_pitch.py) uses `card_did_render` to locate complete requests in ordinary and text field slots. A marked template copy goes through Anki partial rendering and must reproduce the original output exactly. Only text positions are eligible. The card retains both versions without changing the original render. `card_will_show` resolves the confirmed slots with the current configuration and storage snapshot for reviewer, browser preview and card layout. A bounded analysis cache carries only the prepared reading data for the current storage generation. The card WebViews load the local renderer without the configuration bridge. Profile close clears analysis state.

## Verification route

[Dialog tests](../../tests/test_config_dialog.py) exercise initial config and import confirmation; [UI model tests](../../tests/test_ui_model.py) cover snapshot races and long stored entries. [Bridge contract tests](../../tests/test_ui_contract.py) check dispatch actions, progress phases/units and display range agreement. Use [visual browser tests](../../tests/test_visual_browser.py) for functional interaction through the same built UI, but prove actual host behavior with the [native harness](../../tests/e2e/run_desktop.sh), [visual native runner](../../tests/e2e/visual_native.py) and public [visual](../../docs/visual-testing.md) / [pitch E2E](../../docs/pitch-accent-testing.md) instructions. See [07](07-VERIFICATION.md) for evidence distinctions.
