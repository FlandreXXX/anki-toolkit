# Reproducible benchmarks (Воспроизводимые бенчмарки)

Measure the project's standard operation, prepare fixtures separately and check the result.
For mutations restore the same initial state before each round.
Distinguish a cold start, warm accesses and batch processing. In ordinary
functional tests do not demand measurements, external data or a GUI.

Keep the source JSON separately from the code and the input data. Record the version
and SHA of the program, the interpreter, the tools, the OS, the CPU, the container mode,
the identity and size of the inputs, the round parameters and the run conditions. Compare
repeatable measurements in one environment, with the same inputs and the same mode.
Look at the median, the spread and the repeatability. If the conditions diverge, state the
limitation and establish a new reference. A regression threshold requires its own
justification.

Time measurements do not replace a functional check, a stress run, a check of
resources or confirmation that the application starts. The run commands and the sets of
operations belong to the documentation of the project under test.
