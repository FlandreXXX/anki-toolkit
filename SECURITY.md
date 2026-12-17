# Security Policy

**English** · [Русский](docs/i18n/SECURITY.ru.md) · [简体中文](docs/i18n/SECURITY.zh-CN.md)

> English translation of the [Russian original](docs/i18n/SECURITY.ru.md), reviewed against the [Russian source at revision](https://github.com/FlandreXXX/anki-toolkit/blob/703c538aa59d7fc47b671b9f5381fbdbbbd0da16/docs/i18n/SECURITY.ru.md). The Russian text is authoritative; later changes may be missing. See the [language policy](AGENTS.md#language-and-style).

Anki Toolkit is an Anki Desktop add-on, a command-line interface, and a Python library for local Japanese dictionaries and pitch-accent analysis. This policy explains which releases receive security fixes and how to report a vulnerability.

## Supported versions

Security fixes are issued only for the latest published release. Use the [latest release](https://github.com/FlandreXXX/anki-toolkit/releases/latest) when reproducing a problem; pre-release builds and unmerged branches may contain changes that are not supported yet.

| Version | Security fixes |
| --- | --- |
| Latest published release | Supported |
| Older releases, pre-releases, and unmerged branches | Not supported |

If you are testing an unsupported revision, include its version or commit and explain why the issue matters for the latest release.

## Reporting a vulnerability

Do not open a public issue, discussion, or pull request for an unpatched vulnerability. Use GitHub private vulnerability reporting:

**[Report a vulnerability privately](https://github.com/FlandreXXX/anki-toolkit/security/advisories/new)**

1. Open a private report and describe the problem and its security impact.
2. Include the affected version, operating system, Anki version and component, reproduction steps, and a minimal proof of concept when possible.
3. Never include access tokens, cookies, proxy credentials, personal data, private decks, or a real dictionary archive. Use synthetic data. If a credential was exposed, rotate it before reporting.
4. A suggested fix is welcome but not required.

If the private reporting form is unavailable, open a public issue that contains no vulnerability details and ask for a confidential contact method.

## Scope

In scope are vulnerabilities in the project's own code, packaging, release automation, and documentation, for example:

- the `anki_toolkit` package and CLI: configuration parsing, local storage, dictionary archive and XML import, lookup, and pitch-accent processing;
- the Anki Desktop add-on: launcher, configuration window, native bridge, field rendering, and template integration;
- the Svelte interface running inside Anki Desktop;
- dictionary downloads and updates, including redirects, TLS and certificate verification, proxy handling, and archive integrity;
- the build, test, release, and publication workflows in this repository;
- documentation and examples that could lead a user to perform an unsafe action.

Report a vulnerability in Anki Desktop, Python, Qt, a browser, or another upstream dependency to that project if the problem is entirely there. Also tell us privately when Anki Toolkit's use of that dependency exposes users. A malicious dictionary archive or network response that reaches Anki Toolkit's importer, storage, or transport is in scope even when the component that produced the data is external.

The following are not normally project vulnerabilities: automated scanner reports without a reproducible impact, access that already requires full local administrator control of the machine or Anki profile, and issues fixed in the latest published release. If you are unsure, report privately and let us assess it.

## Good-faith research

We welcome good-faith research that respects this policy. Keep testing to your own installations and synthetic data, do not target other users or third-party services, and stop if you encounter data that does not belong to you. Do not use a vulnerability beyond what is needed to demonstrate it, and do not publish details before a fix is available. This policy does not authorize testing of systems or accounts you do not own or have permission to test.

## What to expect

Anki Toolkit is maintained on a best-effort basis. There is no guaranteed response time or service-level agreement, and no rewards are offered for vulnerability reports. We will review the report, try to reproduce the issue, and tell you whether it is accepted. We may ask for additional details.

Please allow a reasonable time to investigate and release a fix before public disclosure. We will coordinate disclosure timing with you and will credit you in the advisory or release notes unless you prefer otherwise. If the issue is already public or being exploited, say so in the report so we can prioritize it.

## Related links

- [Contributing guide](CONTRIBUTING.md)
- [Supported releases](https://github.com/FlandreXXX/anki-toolkit/releases)
- [GitHub private reporting](https://github.com/FlandreXXX/anki-toolkit/security/advisories/new)
