# GUI Curl Python package

<a id="table-of-contents"></a>
## Table of Contents

- [What the package does](#what-the-package-does)

## What the package does

`desktop.py` opens the native window and loads the Vue build from the app files. `desktop_api.py` translates messages from the window to requests and results. `request.py` validates the request, and `transport.py` sends it through libcurl. The request engine does not depend on Qt and no component starts an HTTP listener.

Run an extracted executable, or follow the [source setup steps](../README.md#build-and-test-from-source) and use `python -m gui_curl`.

[↑ Back to Table of Contents](#table-of-contents)
