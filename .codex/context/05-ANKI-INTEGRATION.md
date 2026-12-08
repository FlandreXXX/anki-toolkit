# Anki integration

How the add-on starts, how the configuration window lives, how Python and the
Svelte interface talk, what runs inside Anki Desktop and what runs without it. The
user-facing description of the window is the `Словарное окно Anki Desktop` section
of [`docs/configuration.md`](../../docs/configuration.md), which stays in Russian as
part of the public documentation layer. This document is the map for changing the
adapter.

## The owner

`src/anki_toolkit/anki/` is the only area allowed to import `aqt` and Qt. Everything
else in the package must keep working with no Anki installed; the executable
tripwire is `tests/test_version_and_paths.py`, `test_package_does_not_import_aqt`,
which imports the root package and the CLI entry point in a subprocess and checks
that `aqt` and `PyQt6` stayed out of `sys.modules`. It covers those entry points,
not every module, so the architectural rule remains the rule and the test is its
partial evidence.

| Module | Owns |
| --- | --- |
| `__init__.py` | `dictionary_directory(addon)`: the default data directory inside the add-on folder (`user_files/dictionaries`) |
| `launcher.py` | the add-on folder entry point: puts `vendor/` on `sys.path`, then calls `register(__name__)` at import time |
| `config_dialog.py` | registration with Anki, the configuration window (`ConfigDialog`), the bridge dispatcher, background jobs, progress, cancellation, the import confirmation, defaults initialisation |
| `ui_model.py` | the presentation model: sanitising bridge input, building payloads, calling `DictionaryService` and the pitch module, the entry snapshot cache |

## Registration and lifecycle

`launcher.py` runs when Anki imports the add-on folder. It prepends the bundled
`vendor/` directory to `sys.path` — that is how the wheel's dependencies reach the
add-on's Python — and then imports `register()`.

`register(module)` in `config_dialog.py`:

1. resolves the add-on folder and the built asset directory
   (`resources_dir() / "configuration"`) and asserts the two asset names
   (`configuration.css`, `configuration.js`) are inside the folder;
2. calls `addonManager.setWebExports()` with an anchored regular expression that
   permits **only** those two files to be served to the web view;
3. writes a default `config.json` once, through a temporary file plus a hard link,
   so a concurrent start cannot observe a partial file (`_initialize_defaults`);
4. installs `open_config` as the configuration action and, inside it, re-reads the
   stored configuration through `Config.from_mapping()`, warns instead of crashing
   when it is invalid or when the build is missing its assets, and opens one window
   at a time (a second request raises and activates the existing window);
5. keeps a single-window guard and a `claim_check()` that permits the automatic
   update check at most once per hour.

Consequences for a change:

- **The stored configuration is read through the core model, never parsed by hand.**
  An invalid stored document must produce a warning, not a traceback in Anki.
- **The web view is served exactly two files.** A new asset (a font, an image, a
  second chunk) needs an explicit export rule; a silently missing file appears as an
  empty window.
- **Missing build output is a first-class state.** In a source checkout
  `resources/configuration/` does not exist until the frontend is built; the window
  must warn, not fail obscurely.

## What runs inside Anki and what does not

| Capability | Requires Anki | Notes |
| --- | --- | --- |
| Configuration model, validation, atomic save | no | exercised by the CLI and the tests |
| Dictionary import, lookup, update, recovery | no | `DictionaryService` is interface-agnostic |
| Reading resolution and accent analysis | no | `modules/pitch_accent` imports no `aqt` |
| Configuration window, web view, file dialog, theme, background task manager | **yes** | `config_dialog.py` imports `aqt`, `aqt.qt`, `aqt.webview`, `aqt.theme`, `aqt.utils` |
| Delivering the stored configuration to Anki | **yes** | `addonManager.writeConfig()` plus a read-back comparison |
| Card rendering, a card filter that shows the accent | **not implemented** | see the gaps section |

The UI model (`ui_model.py`) is deliberately Anki-free: it imports the shared text helpers from `core/text.py`, the dictionary service with its model and storage types, the user-entry validator and the pitch module — never `aqt`. That is what lets
`tests/test_ui_model.py` and the browser harness exercise the real payloads without
Anki.

## The window

`ConfigDialog` is a `QDialog` hosting an `AnkiWebView`. It renders a minimal host
document (`<div id="app">`, a viewport meta, a host marker meta
`anki-toolkit-host`, the stylesheet and the module script) through `stdHtml()` with
`default_css=False`, so Anki's own styling does not leak in. The window title and the
two sizes are set in the constructor (`setMinimumSize`, `resize`); read them there
rather than from this document.

Closing is two-phase: while the page has not signalled readiness the dialog closes
immediately; afterwards it sends `closeRequested` and lets the interface decide, so
unsaved changes are not lost silently. `done()` marks the dialog dead, cancels every
running job, dismisses a pending import confirmation and cleans up the web view.

The window size and the dialog geometry are a real contract for the native visual
scenarios; changing them without updating the scenarios makes the captures
incomparable.

## The bridge

The transport is the web view `pycmd` bridge with the `anki-toolkit:` prefix.

- **Request shape**: `{"id", "action", "args"}` exactly — the dispatcher rejects any other key set, a non-integer identifier, an identifier that does not increase, a non-string action, non-object args, and an over-long command (the bound is a constant in `config_dialog.py`, not a documented product limit).
- **Replies arrive through two transports, not one.** A local action answered by `_local()`, a synchronous error, and the cancellation of the file dialog of `import` return a **direct reply** as the return value of `_bridge()`, which the web view passes to the `receive` callback registered by `pycmd(..., receive)`. A **background** action returns `None` from `_bridge()` when the job starts, and its completion is pushed later as an `anki-toolkit:reply` custom event carrying the same `id`. Both converge on the same pending/receive mechanism in `frontend/src/bridge.ts`: success and failure resolve or reject the same `Promise`, and an empty `receive(reply: null)` does not settle a pending request. Do not describe the event as the only reply transport.
- **Replies**: `{"ok": true, "value": ...}` or `{"ok": false, "error": {...}}`. Errors become `{"kind", "message"}`; an unexpected exception is logged and reported as `unexpected` with a safe Russian message.
- **Two dispatch paths.** `_BACKGROUND` in `config_dialog.py` maps long-running
  actions to a group (`sources`, `entries`, `entry`, `analysis`, `updates`,
  `mutation`) and runs them on Anki's task manager in a background thread with a
  cancellation `Event`; everything else is handled synchronously by `_local()`.
  `import` is special: it opens the native file dialog first and then starts a
  background mutation.
- **One owner per action.** The action set in `frontend/src/bridge.ts`
  (`type Contract`) must equal the union of `_BACKGROUND` keys, `_local()` cases and
  `import`. `tests/test_ui_contract.py`, `test_bridge_actions_have_one_dispatch_path`
  enforces it, together with the invariant that the mutation group is exactly
  `priority`, `saveEntry`, `removeEntry`, `install`, `verify`, `rebuild`,
  `removeSource`, `update`. That is the whole of that test: it compares action names
  and groups, and says nothing about the fields of an individual payload.
- **Concurrency.** `mutation` and `updates` refuse to start while the same group is
  running; read actions are allowed in parallel and are matched to the page by their
  request identifier.
- **Progress and events.** Progress is throttled to one message per 100 ms (plus the final one) and pushed as an `anki-toolkit:progress` custom event. Replies are pushed as `anki-toolkit:reply`, the close request as `anki-toolkit:closeRequested`, and the replacement confirmation as `anki-toolkit:confirmImport`.
- **The request identifier correlates, it does not invalidate.** `bridge.ts` settles a pending `Promise` only for the identifier it is still waiting for, so a late reply cannot resolve a *newer* request. It does not protect the *state* of the page: an older submission can still resolve after a newer one was started. That protection belongs to the consumer. `AnalysisQuery.check()` in `frontend/src/analysis-query.svelte.ts` stores the submission and, on both success and error, applies the result only when `this.current === submitted`; `current` additionally returns `null` once `dictionaryRevision()` has moved. A new submission, a `clear()` or a dictionary revision change therefore makes the old result irrelevant. Do not attribute this guarantee to the identifier, and do not generalise it to every UI consumer without reading that consumer.

Adding an action means: the TypeScript contract, the Python dispatcher (background
group or local case), the UI-model implementation, and the contract test — in that
order, or the test fails.

## The UI model

`ui_model.py` is the security and shape boundary between an untrusted page and the
service:

- `text()` rejects non-strings, oversized values, NUL characters and strings that
  cannot be UTF-8 encoded; `source_id()` additionally applies `SOURCE_ID`;
  `entry()` accepts exactly the three keys `term`, `reading`, `positions`;
- `analysis_view()` flattens `Analysis`/`RequestAnalysis` into the payload declared
  in `bridge.ts`, including the schema-2 `candidates` list;
- `entry_view()` adds morae and interpreted contours for the editor and the word
  list, with `compact` limiting the contours on the list page;
- `entries()` serves one page of `PAGE_SIZE` records from a cached snapshot with a
  revision counter, retrying when a concurrent mutation invalidated the snapshot; the
  loop is the reason a stale page is never published (`tests/test_ui_model.py`,
  `test_entries_does_not_publish_snapshot_read_before_removal`);
- `saveConfig` compares and writes the configuration through the add-on manager and
  then re-reads it, refusing a silent divergence; the data directory cannot be
  changed from the appearance draft.

The `PAGE_SIZE`, the payload keys and the enum-like strings are shared with
TypeScript. `tests/test_ui_contract.py`, `test_progress_uses_python_phases_and_units`
compares the `Phase` and `Unit` literals with the TypeScript unions only; a new key
in an individual payload is checked by the type declarations on both sides and by the
browser or native run, not by that test.

## Environment boundary

Anki runs a specific Python interpreter inside its own process; the add-on ships the
package with a `vendor/` directory for dependencies and must not assume a virtual
environment, a network connection or write access outside the add-on folder and the
configured data directory. Long work must stay off the UI thread — hence the task
manager — and every long operation must be cancellable, because the window can be
closed while it runs.

The live harness `tests/e2e/desktop_addon.py` runs the real add-on in a clean Anki
profile inside the isolated container. It is the only place that proves the adapter
inside Anki, and it is an opt-in run, never part of CI.

## Gaps

- No card renderer, no Anki card filter and no note-field writer; the accent is
  visible in the window, not on a card.
- No `.ankiaddon` package and no release publication.
- Anki Mobile is not supported.

These are recorded boundaries, not hidden states. Do not document them as available,
and do not claim a native check that was not run.

## Checks

`tests/test_config_dialog.py` (default publication, import confirmation ownership),
`tests/test_ui_contract.py` (dispatch, phases and units, display ranges),
`tests/test_ui_model.py` (snapshot consistency, long entries), `tests/test_cli.py`
for the shared configuration behaviour, plus the browser suite
`tests/test_visual_browser.py` and the native scenarios in `tests/e2e/` for anything
the user sees. See [`07`](07-VERIFICATION.md) and [`06`](06-FRONTEND.md).
