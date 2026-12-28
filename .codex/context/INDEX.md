# Agent context index

Read [AGENTS.md](../../AGENTS.md) first. This is the entry point for durable project context, not a task log, a second public specification or a workflow engine. Start with the task and its permissions, select the relevant row, then follow the primary owner and the necessary adjacent boundaries. Read the actual code, configuration and tests before relying on a detail; use the [project map](01-PROJECT-MAP.md) for unfamiliar tasks. Do not read every context file by default. In a web chat, fetch AGENTS.md first through the repository connector, then this index and the relevant owners. For ordinary engineering tasks, open public documentation only when the selected context is insufficient, when a public contract must be clarified, or when a particular fact needs verification. Code, configuration and tests are the primary implementation evidence; this reading order does not replace mandatory skills or checks. When documentation itself is the assignment, read all affected public documents after the relevant context.

## Owners and routes

| Task or question | Primary context | Additional boundaries and evidence |
| --- | --- | --- |
| Locate an owner, review repository structure, agent infrastructure or documentation | [01 Project map](01-PROJECT-MAP.md) | Root instructions, affected owner document and actual public documentation; use the verification map for links and claims. The public DeepWiki wiki is configured by [.devin/wiki.json](../../.devin/wiki.json) and is a derived representation, never a specification. Do not change product behavior under a documentation assignment. |
| Core configuration, paths, errors, CLI entry points | [02 Core architecture](02-CORE-ARCHITECTURE.md) | [08 Environment](08-DEVELOPMENT-ENVIRONMENT.md) for Python rules; [07 Verification](07-VERIFICATION.md) for configuration, CLI and packaging tests. Follow 03 or 04 for delegated operations. |
| AivisSpeech lifecycle, models, synthesis, profiles, audio processing and measurement | [02 Core](02-CORE-ARCHITECTURE.md) and [audio guide](../../docs/audio.md) | [07 Verification](07-VERIFICATION.md) for the offline suite and opt-in synthesis check. |
| Dictionary source, format, import/update, storage, priority, personal entries | [03 Dictionaries](03-DICTIONARIES.md) | [02 Core](02-CORE-ARCHITECTURE.md) for effective config; [04 Pitch accent](04-PITCH-ACCENT.md) for reading/contour semantics; [07 Verification](07-VERIFICATION.md) for archive, update, storage and JMdict tests. If the UI changes, also 05 and 06. |
| Frequency scores, morphological identity, expression matching and calibration | [03 Dictionaries](03-DICTIONARIES.md) for the snapshot and [analysis contract](../../docs/frequency-analysis.md) for the independent module | [02 Core](02-CORE-ARCHITECTURE.md) for CLI, [07 Verification](07-VERIFICATION.md) for evidence, [08 Environment](08-DEVELOPMENT-ENVIRONMENT.md) for Python and dependencies. |
| Wrong reading, input grammar, morae, accents, ambiguity or result status | [04 Pitch accent](04-PITCH-ACCENT.md) | [03 Dictionaries](03-DICTIONARIES.md) for source facts and priority; [02 Core](02-CORE-ARCHITECTURE.md) for shared text keys; [07 Verification](07-VERIFICATION.md) for resolution and tone tests. Do not fix linguistic policy in the UI. |
| Anki registration, window lifecycle, bridge dispatch, native operations | [05 Anki integration](05-ANKI-INTEGRATION.md) | [06 Frontend](06-FRONTEND.md) for the other end of the protocol; 02/03/04 for shared owners; [07 Verification](07-VERIFICATION.md) for UI contract and native evidence. |
| Svelte pages, interactions, request state, styling, bridge types | [06 Frontend](06-FRONTEND.md) | [05 Anki integration](05-ANKI-INTEGRATION.md) for host actions; [07 Verification](07-VERIFICATION.md) for functional browser and native checks. |
| Visual contour geometry, fonts, zoom, themes, card/preview appearance | [06 Frontend](06-FRONTEND.md) | [04 Pitch accent](04-PITCH-ACCENT.md) for tone inputs, [05 Anki integration](05-ANKI-INTEGRATION.md) for native host, [07 Verification](07-VERIFICATION.md) for geometry, Chromium and Anki acceptance. Activate visual-development for visible work. |
| Test design, E2E CLI and Anki Desktop, benchmarks, CI, packaging evidence | [07 Verification](07-VERIFICATION.md) | Read the affected contract owner(s), especially 03/04/05 for dictionary-to-Anki flows; use testing for evidence selection and test environment lifecycle. |
| Build, dependencies, version, Python tooling, navigation | [08 Environment](08-DEVELOPMENT-ENVIRONMENT.md) | [07 Verification](07-VERIFICATION.md) for actual checks; [01 Project map](01-PROJECT-MAP.md) for artifact boundaries. |
| Defect, unexpected failure, integration or performance diagnosis | The owner of the failed behavior (02–08) | systematic-debugging for diagnosis; testing for the expected behavior and regression evidence. A routine negative check does not activate diagnosis by itself. |
| Branch, commit, push, Draft PR, permitted Ready/merge, publication | [01 Project map](01-PROJECT-MAP.md), [08 Environment](08-DEVELOPMENT-ENVIRONMENT.md) | Root publication permissions and git-workflow; [07 Verification](07-VERIFICATION.md) for evidence. The PR description and the cumulative CodeRabbit report are checked by the local validators in `.github/scripts/` and by the candidate/trusted publication workflows. Ordinary read-only Git/PR investigation is not publication. |
| Explicitly assigned CodeRabbit cycle | Affected owner and [07 Verification](07-VERIFICATION.md) | coderabbit-review and git-workflow for their separate contracts; no new cycle for a mention, denial, ordinary review or existing result. |

## Mandatory activation rules

Read the applicable `SKILL.md` and the needed materials as the task proceeds. Respect the activation conditions and do not duplicate procedures:

- [`git-workflow`](../../.agents/skills/git-workflow/SKILL.md) — publication, branches, commit/push, remote SHA, PR, permitted Ready/merge and cleanup; not for simply reading Git/PR or an ordinary review.
- [`testing`](../../.agents/skills/testing/SKILL.md) — tests, sufficiency of evidence, isolated E2E test environments.
- [`systematic-debugging`](../../.agents/skills/systematic-debugging/SKILL.md) — defects and unexpected failures; not for routine checks and expected negative scenarios. Does not extend the assignment.
- [`visual-development`](../../.agents/skills/visual-development/SKILL.md) — the iterative loop for any user-visible interface work: baseline, one grouped change, rendering through the project test harness, direct inspection of the rendered images, fixes and final visual and native acceptance; not for internal logic without a visual effect, and a review without edit rights stays a review.
- [`python-best-practices`](../../.agents/skills/python-best-practices/SKILL.md) — development, refactoring and review of Python code.
- [`coderabbit-review`](../../.agents/skills/coderabbit-review/SKILL.md) — the CodeRabbit cycle **only on an explicit positive assignment** to start or continue it; not for an ordinary review, PR preparation, reading results or mentioning it.

Apply [AGENTS.md](../../AGENTS.md#assignment-scope-and-outcome) to the scope throughout. Python design, refactoring and review also require the applicable [environment rules](08-DEVELOPMENT-ENVIRONMENT.md#python-lsp-and-checks); semantic navigation requires its [navigation section](08-DEVELOPMENT-ENVIRONMENT.md#code-navigation). Read the [versioning policy](08-DEVELOPMENT-ENVIRONMENT.md#versioning) before task classification, version decisions and final publication. Read the [workspace layout](01-PROJECT-MAP.md#local-workspace) before writing task artifacts. A missing navigation tool requires the documented fallback, not omission of checks.

For ordinary read-only review, select the relevant technical owners and applicable review/testing skills without granting edits, publication or a new CodeRabbit run. For documentation-only work, check the changed facts, links, scope and any migrated obligations; do not demand a visual loop for a non-visual change.

## Public contracts

- [Canonical Russian documentation index](../../docs/README.md), [Russian product overview](../../docs/i18n/README.ru.md), [installation](../../docs/installation.md), [CLI](../../docs/cli.md): product status, first run and command reference. [English product entry point](../../README.md) and [English user guides](../../docs/i18n/en/README.md) are public translation routes.
- [Architecture](../../docs/architecture.md) and [canonical contributing guide](../../docs/i18n/CONTRIBUTING.ru.md): public boundaries, development and build.
- [Configuration](../../docs/configuration.md): effective model, CLI and Anki configuration.
- [Dictionaries](../../docs/dictionaries.md), [user entries](../../docs/user-entries.md): source lifecycle and data, including fixture guidance.
- [Pitch accent](../../docs/pitch-accent.md): request grammar, readings, morae, variants and result formats.
- [Pitch accent E2E](../../docs/pitch-accent-testing.md), [visual testing](../../docs/visual-testing.md): actual test environment inputs and commands.

The language contract is owned by [AGENTS.md](../../AGENTS.md#language-and-style). When a contract and implementation disagree, establish which is intended and what is actually implemented; report discrepancies rather than inventing support. Follow links to the current source, not a remembered version. Update the relevant context when its described owner, boundary, route or verification changes.
