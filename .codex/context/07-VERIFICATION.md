# Verification map

## Select evidence by contract

[testing](../../.agents/skills/testing/SKILL.md) owns sufficient evidence, test design, regression and isolated E2E stands. [systematic-debugging](../../.agents/skills/systematic-debugging/SKILL.md) owns unexpected failures; [visual-development](../../.agents/skills/visual-development/SKILL.md) owns visual iteration and acceptance. The root [checks](../../AGENTS.md#checks) and [environment](08-DEVELOPMENT-ENVIRONMENT.md#python-lsp-and-checks) rules remain mandatory. A test name, a historical CI run or a screenshot alone is not proof of a new result.

| Guarantee | Existing verification owner |
| --- | --- |
| Typed config, schema, errors, overrides, durable save | [test_config_model.py](../../tests/test_config_model.py), [test_config_io.py](../../tests/test_config_io.py), [test_cli.py](../../tests/test_cli.py) |
| Entry points, installed version, path and no Anki import | [test_version_and_paths.py](../../tests/test_version_and_paths.py), CI installed-wheel checks |
| Archive parsing, size and invalid members, atomic storage and index recovery | [test_dictionary_archive.py](../../tests/test_dictionary_archive.py), [test_dictionary_storage.py](../../tests/test_dictionary_storage.py), [test_dictionary_integrity.py](../../tests/test_dictionary_integrity.py) |
| Network, update identity, cancellation, diagnostics | [test_dictionary_updates.py](../../tests/test_dictionary_updates.py), [test_dictionary_diagnostics.py](../../tests/test_dictionary_diagnostics.py), [test_dictionary_cli.py](../../tests/test_dictionary_cli.py) |
| JMdict facts, reading selection, user override, normalized text, tone and status | [test_jmdict.py](../../tests/test_jmdict.py), [test_pitch_readings.py](../../tests/test_pitch_readings.py), [test_pitch_accent.py](../../tests/test_pitch_accent.py) |
| Host/model/bridge consistency, stale results and real UI interactions | [test_config_dialog.py](../../tests/test_config_dialog.py), [test_ui_model.py](../../tests/test_ui_model.py), [test_ui_contract.py](../../tests/test_ui_contract.py), [test_visual_browser.py](../../tests/test_visual_browser.py) |
| Geometry and visible acceptance | [test_contour_geometry.py](../../tests/test_contour_geometry.py), [contour_geometry.mjs](../../tests/contour_geometry.mjs), [test_visual_images.py](../../tests/test_visual_images.py), browser/native stands and visual skill |
| E2E oracle sensitivity, historical compatibility | [test_e2e_reference.py](../../tests/test_e2e_reference.py), [check_legacy.py](../../tests/e2e/check_legacy.py), [historical-storage.zip](../../tests/e2e/historical-storage.zip) |
| Performance evidence | [tests/benchmarks](../../tests/benchmarks), [conftest.py](../../tests/benchmarks/conftest.py), public stand docs |

Use the narrowest level that proves each independent guarantee, without weakening checks or tuning expectations to actual output. Tests use synthetic inputs where possible; user fixtures are not required for ordinary checkout. Test design, Docker cleanup and benchmarking procedures stay in the skills.

## CI and distribution

[CI workflow](../../.github/workflows/ci.yml) owns exact commands and current job definitions. It runs on push to main and pull requests with Ubuntu, Windows and macOS matrix jobs. It checks lock consistency, installs locked dependencies, type-checks and builds the frontend, checks Ruff format/lint, Pyright and pytest. Linux additionally installs Chromium and runs functional browser scenarios with `ANKI_TOOLKIT_BROWSER_CHECK=1`. Build and installation verification checks the installed wheel outside the checkout, including version (source, module, metadata, both CLI entry points), JSON configuration roundtrip, resource availability and dictionary catalog/schema parsing. A configured job is not necessarily a branch-protection requirement; verify actual settings and exact HEAD when making that claim. CI does not run the live Docker APKG/native acceptance stand. Benchmarks require `--benchmark-only` per their conftest, not a CI performance gate.

For distribution changes verify the actual contents of wheel and sdist and installed-package behaviour. The declared include/exclude boundary is in [pyproject.toml](../../pyproject.toml); static reading proves configuration, not built contents. Do not treat generated resources as tracked sources or use imports from the checkout as installed-package proof.

## Independent CLI and Desktop E2E

[Pitch accent testing](../../docs/pitch-accent-testing.md) defines fixtures, expected inputs, coverage criteria, stand commands and reports. The harness is in [tests/e2e](../../tests/e2e). Establish the independent input/expected contract before running the tested implementation: [build_reference.py](../../tests/e2e/build_reference.py) and [deck_reference.py](../../tests/e2e/deck_reference.py) work from APKG/CrowdAnki and raw dictionaries, with explicit field mapping and edge cases. A chosen reading, candidate evidence, exact variant order, mora/contour and diagnostic must be independently checked, not computed by reusing the production analysis. [verify_reference.py](../../tests/e2e/verify_reference.py) compares independent expectations with the emitted reports; [test_e2e_reference.py](../../tests/test_e2e_reference.py) checks its sensitivity to altered public results.

[Dockerfile](../../tests/e2e/Dockerfile) and the public stand instructions define the isolated Linux run. [run_desktop.sh](../../tests/e2e/run_desktop.sh) installs the actual wheel and runtime dependencies into a temporary add-on/profile, launches Anki with the [desktop harness](../../tests/e2e/desktop_addon.py), imports APKG, captures designated inputs and tests import/restart; optional configuration exercises the native UI. [run_cli.sh](../../tests/e2e/run_cli.sh) installs the wheel into an independent environment, executes the same designated inputs via CLI and records restart evidence. They use separately staged verified sources; optional [user_reference.py](../../tests/e2e/user_reference.py) loads fixture entries using the service. Run the independent verifier against both sets of results and distinguish note coverage from exact-pair coverage, partial matches, invalid/empty input and service errors. Technical coverage is not a pronunciation oracle. Compare source/database hashes and restart semantics as required by the public stand.

Do not copy real decks, user dictionaries or captured private reports into Git. The skill owns readiness, isolation and targeted cleanup, including confirmation of the resources removed. A missing local fixture is not a reason to synthesize a supposedly live result. The ordinary synthetic suite is not evidence that Anki Desktop was launched.

## Visual and native evidence

[Visual testing](../../docs/visual-testing.md) owns commands and input manifests. [visual.py](../../tests/e2e/visual.py) orchestrates capture/list/compare; [visual_scenarios.py](../../tests/e2e/visual_scenarios.py) defines available scenarios. [visual_browser.py](../../tests/e2e/visual_browser.py) runs Chromium using the actual bundle and stand transport with isolated Python data. [visual_native.py](../../tests/e2e/visual_native.py) launches the actual native window in the Desktop stand, exercises native actions and captures visible Qt/WebEngine frames. Native card-front/back scenarios preview source cards. [visual_images.py](../../tests/e2e/visual_images.py) handles image operations. Browser and native results use different hosts; do not substitute one for the other.

Use comparable viewport, DPI, theme, font, data and capture state; preserve capture metadata. Pixel differences and DOM checks do not prove design quality. The visual skill requires actual image study and native final acceptance for visible work. For a nonvisual task, do not start a visual loop solely because the project has a UI.

## Benchmarks and reporting

[test_dictionary_benchmarks.py](../../tests/benchmarks/test_dictionary_benchmarks.py), [test_jmdict_benchmarks.py](../../tests/benchmarks/test_jmdict_benchmarks.py), [test_pitch_benchmarks.py](../../tests/benchmarks/test_pitch_benchmarks.py) and [test_visual_benchmarks.py](../../tests/benchmarks/test_visual_benchmarks.py) measure import/rebuild, lookup/resolution and UI-related work. Real-source fixtures and pinned control pairs have explicit input requirements; benchmark flags and commands belong to the public stand and conftest. Preserve exact inputs, environment and measurement boundary; no invented threshold or unsupported claim of speedup.

Report what actually ran, for which revision and environment, what it proved, what failed/skipped/could not run and why. For documentation-only work, verify the resulting facts, paths, links, obligations and scope against the candidate tree; do not claim a runtime/packaging test from that evidence.
