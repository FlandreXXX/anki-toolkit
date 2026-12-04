# Isolated Docker stands for E2E (Изолированные Docker-стенды для E2E)

This reference owns the lifecycle of an E2E stand: isolation, readiness,
evidence, targeted cleanup. The choice of checking level and the trustworthiness of
evidence are in [test design](test-design.md); the project checks belong to their
actual owners.

## When a stand is needed (Когда стенд нужен)

An isolated Docker stand is preferable when an E2E guarantee cannot reliably
be confirmed by a narrower check. For unit and component tests Docker is not
needed: the stand does not replace a cheaper level that checks the same contract.

Do not use services already running on the user's machine as a stand: their
state, data and ports do not belong to the task. Do not present checks that genuinely
need a native Windows environment or an application such as Anki as verified
in a container: that is a separate, honestly named class of checks. Access to the
user environment and changing its state require the corresponding
powers.

Raise and check the real components of the stand with real ones. Do not replace the product's
behaviour with a helper script, do not imitate a successful result, and for
visual checks analyse the actual output of the application rather than an image
generated in its place.

## Docker availability on this machine (Доступность Docker на этой машине)

Docker is installed natively in WSL2. Establish the actual environment, do not
assume it:

- from Linux — the standard Docker CLI;
- from Windows — access to the actual WSL distribution, for example
  `wsl.exe -d <distribution> -- docker ...`, or an equivalent standard way.

The distribution name and the availability of the daemon are verified by fact (for example
`wsl.exe -l -v` and a short `docker version` check). Take the conversion of
paths and bind mounts between Windows and WSL into account: a Windows path in the `-v` argument must be
passed in the form the daemon understands, not in the host shell's form.

Do not install Docker Desktop, do not raise a second daemon, do not open the Docker TCP
API and do not change the network, user or system configuration. If the existing Docker is
unavailable, do not bypass the restriction by changing the environment:
report the limitation and name the check as not performed.

Docker Compose is not mandatory: for one command the ordinary CLI is enough. Set the
Compose project name explicitly if it is used (`-p <unique-name>` or
`COMPOSE_PROJECT_NAME`) so that the run's resources do not collide with someone else's.

## Lifecycle (Жизненный цикл)

### 1. Isolation of the run's resources (Изоляция ресурсов прогона)

Before starting, pin the ownership of the resources to the current run: a unique name or
label for the containers, a separate Compose project, its own networks, volumes and ports.
Publish ports on a free port rather than a presumably free one: a conflict with a
user service is inadmissible. Build temporary images with the run's label
if they are needed. Do not connect to work and user services and do not change
someone else's data.

All created resources must be enumerable by that marker: otherwise the targeted
cleanup (point 4) is impossible, and the stand is not started.

### 2. Readiness (Готовность)

Raise the real required components and **prove** their readiness: a successful container
start does not equal service readiness. Wait for the observable state —
a responding port, a ready schema, an available healthcheck — with a bounded
timeout and clear diagnostics on expiry.

### 3. Evidence (Свидетельства)

Before deleting the resources, preserve what is needed for the review: container logs, exit
codes, test reports, state dumps, screenshots of the real output. The place is the
task's `reports/` directory per
[`pr-lifecycle.md`](../../git-workflow/references/pr-lifecycle.md), § 2 or another
one provided by the project. Preserve the evidence also when the test fails: that is exactly when
it is needed most. Secrets must not end up in the evidence.

### 4. Targeted cleanup (Адресная очистка)

At the end of the run delete **all** resources belonging to this stand:

- containers, including stopped ones;
- temporary volumes created for the stand;
- networks and temporary images built exclusively for the stand.

Do not leave resources behind just because the test finished with an error. Cleanup
is performed both on success and on failure and on a partial run; on
interruption — as far as the environment allows.

Global `docker system prune`, `docker volume prune`, `docker image prune -a` and
similar operations for cleaning up a single stand are **forbidden**. `compose down`
by itself is not proof of complete cleanup: account separately for volumes
(`down -v`) and for the images created. Do not delete all service images
unconditionally if they are shared or existed before.

Do not delete a resource whose ownership is not proven. When in doubt, leave it and
report it.

### 5. Verifying the cleanup result (Проверка результата очистки)

Verify the actual absence of exactly these resources by the same ownership marker
by which they were created. If the cleanup is not confirmed,
state the remaining resources and the reason separately. A successful test does not mean a successfully
completed lifecycle.

### 6. Resuming after a crash (Возобновление после аварии)

When resuming after an emergency termination, first check the remaining resources of the
previous run and remove only those that provably belong to it. Do not promise
guaranteed cleanup after a complete emergency termination of the environment: if the daemon
or the host is unavailable, cleanup is impossible, and that must be stated, not hidden.
