# Evidence-based diagnosis (Доказательная диагностика)

## Establish the violation and its boundaries (Определи нарушение и его границы)

Before a separate investigation, classify the observation yourself by the skill's entry route; for the classification itself establish only the necessary facts. After classifying an assigned defect, investigate it to a justified decision or to the exhaustion of permissible ways according to `AGENTS.md`, without extending the right to make changes. On an obstacle read [scope and escalation](scope-and-escalation.md) immediately. Do not investigate or fix an unrelated non-blocking anomaly separately.

For permissible diagnosis, record the expected and the actual behaviour, the substantive error, the command and the reproduction conditions. Check the current revision, the affected contract and the relevant changes. Start with likely cheap checks; do not read the whole project unnecessarily. For an obvious cause a short confirming check is enough.

Distinguish the goal of the assignment, the area of necessary reading, the permitted changes and the external boundaries of the system. Find the owner of the behaviour, the callers that are needed, the inputs, the outputs, the state and the side effects exactly as far as needed for localisation. Being able to read a neighbouring component does not authorise changing it.

Compare the inputs, the outputs and the expected state at the component boundaries; where necessary trace the erroneous value from the symptom to the owner of the rule. Distinguish defects of the implementation, the test and the data, an unclear contract, configuration, tooling, a dependency, the network or an external service, access, resources and non-determinism. Do not attribute a failure to the environment without evidence and do not treat any external deviation as a defect in your own code.

## Cycle and fix (Цикл и исправление)

Use the cycle **observation → testable hypothesis → minimal experiment → assessment of evidence → decision**. For a non-trivial experiment define in advance the hypothesis, the distinguishable outcomes and the action for each outcome. Prefer safe reading, a minimal reproducing input, comparison with a known correct state and changing one significant variable. Separate observation, assumption, confirmed cause and refutation: correlation and the disappearance of the symptom after a restart do not prove the cause.

Keep significant actions and results briefly in the current context so as not to repeat them and to be able to hand the work over. Where needed, use the local area for artefacts provided by the project — `AGENTS.md`, section "Local workspace"; the specifics are in the [artefact contract](../../git-workflow/references/pr-lifecycle.md), § 2. A local task without Git may also use these artefacts. A helper does not replace the implementation under test or a mandatory check. A mandatory log and new tools are not needed. The conditions for stopping the search and turning to the user are in [scope and escalation](scope-and-escalation.md).

Do not pick a fix by trial and error. Once the cause and the powers are established, fix the shared rule at its owner with the smallest complete change, preserve the guarantees and apply the language practices and checks of the project. Compare the result with the original failure and the neighbouring contracts; do not change the reference to match the result and do not weaken the checks for the sake of success. Delete only your own temporary diagnostic changes. If the original failure was not reproduced, state the degree of confirmation and the available evidence, and do not declare the fix proven.

The method of hypotheses and controlled experiments relies on [Google SRE: Effective Troubleshooting](https://sre.google/sre-book/effective-troubleshooting/); finding the cause and limiting unproductive fixes also draws on the ideas of [Superpowers: systematic-debugging](https://github.com/obra/superpowers/tree/main/skills/systematic-debugging).
