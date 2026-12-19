# SYNWAVE-RF-ANALYZER architecture

Acquisition and measurement on a coupled sample of the output signal.

Results travel to the server with their quality. Measuring never grants permission to transmit, and no receiver or converter has been chosen.

Flow: Coupled sample (synthetic today) -> SYNWAVE-RF-ANALYZER (level metrics) -> Server (results with quality).

## Today

RMS and peak level of synthetic samples, in Python and in C++, with tests.

![Architecture](../images/architecture.svg)
