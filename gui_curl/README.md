# GUI Curl Python package

<a id="table-of-contents"></a>
## Table of Contents

- [What the package does](#what-the-package-does)

## What the package does

`request.py` checks and normalizes the request form. `transport.py` sends it through libcurl and returns the status, headers, body bytes, and timings. `server.py` serves the Vue build and accepts requests from its own browser page. The local service calls the request engine, not the other way around.

Run `python -m gui_curl` from the project root after completing the [setup steps](../README.md#requirements).

[↑ Back to Table of Contents](#table-of-contents)
