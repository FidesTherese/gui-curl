# Python tests

<a id="table-of-contents"></a>
## Table of Contents

- [Run the loopback tests](#run-the-loopback-tests)

## Run the loopback tests

From the [project root](../README.md), use the project's Python environment and run `python -m unittest discover -s tests -v`. The tests start local HTTP servers to verify the outgoing request, the response details, timeouts, cancellation, and the desktop bridge's input checks. They do not call public websites or need a graphical session or built Vue interface.

[↑ Back to Table of Contents](#table-of-contents)
