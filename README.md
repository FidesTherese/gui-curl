# GUI Curl

GUI Curl sends HTTP requests without a command line. Enter a URL, choose a method, and add any headers or body text you want to send. The response pane shows the status, connection time, headers, and a highlighted JSON preview when the body is valid JSON.

<a id="table-of-contents"></a>
## Table of Contents

- [Requirements](#requirements)
- [Start on Windows](#start-on-windows)
- [Start on Linux](#start-on-linux)
- [Send and inspect a request](#send-and-inspect-a-request)
- [Limits and privacy](#limits-and-privacy)
- [Checks and project layout](#checks-and-project-layout)

## Requirements

Use CPython 3.11 or newer, Node.js 22.12 or newer with npm, and a current browser. Node.js is only needed to build the Vue interface. The Python dependencies include libcurl, so you do not need to install or run the `curl` command separately. The first setup needs internet access to install dependencies; the built interface does not load anything from a public website.

[↑ Back to Table of Contents](#table-of-contents)

## Start on Windows

Open PowerShell in this directory and run:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
npm.cmd --prefix web ci
npm.cmd --prefix web run build
.\.venv\Scripts\python.exe -m gui_curl
```

The program prints its local address and tries to open it in your default browser. Press Ctrl+C in the terminal to stop the program. To reopen it later, run the last command again.

[↑ Back to Table of Contents](#table-of-contents)

## Start on Linux

On Ubuntu and Debian, install `python3` and `python3-venv` for your distribution. On Arch, install `python` and `python-pip`. If your package repository supplies an older version of Node.js or Python, install a supported version before running these commands. From this directory:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
npm --prefix web ci
npm --prefix web run build
.venv/bin/python -m gui_curl
```

The last command launches the program after the first setup. If there is no browser launcher, open the printed address manually in a browser on the same machine. Add `--no-browser` to print the address without opening a tab, or `--port 8765` to use a fixed local port.

[↑ Back to Table of Contents](#table-of-contents)

## Send and inspect a request

1. Enter a full URL, such as `https://example.com/`, and select **GET** or another method. Select **Custom…** to type a method that is not listed.
2. Use **Add header** to supply a name and value. To send text, choose a **Body** format and enter the text. The JSON and form choices set the corresponding content type; they send what you type without rewriting it.
3. Select **Send request**. **Preview** formats valid JSON, **Raw** shows unformatted response text, and **Headers** lists response header fields in order. Use **Download** to save the complete response body or **Copy raw text** to copy the full decoded text.
4. Adjust the timeout in seconds if needed. If a request times out, GUI Curl shows the configured timeout, target and port. It shows the target's HTTP status only if the server sent one.

TCP latency measures the time spent opening a network connection. It excludes domain name lookup, HTTPS negotiation, and the time spent waiting for the response. If you turn on **Follow redirects**, headers or the body may go to another host, and the timing can include more than one connection.

[↑ Back to Table of Contents](#table-of-contents)

## Limits and privacy

GUI Curl uses libcurl for HTTP and HTTPS. It is not a full curl command-line replacement: it does not expose all flags, other protocols, file uploads, proxy configuration, or client certificates. It verifies HTTPS certificates, sends requests directly rather than through environment proxies, and does not save request history. Do not expose the local service through a shared proxy or port forward.

Requests accept up to 1 MiB of body text. Responses accept up to 2 MiB after decompression. Long previews show less than the full body; downloading keeps the decoded response bytes. Headers show what the target sent, so `Content-Encoding` can still name the original compression.

[↑ Back to Table of Contents](#table-of-contents)

## Checks and project layout

Run these checks from this directory. Use your virtual environment's Python executable in place of `python` if the environment is not active.

```text
python -m unittest discover -s tests -v
npm --prefix web test
npm --prefix web run build
```

- [Python package](gui_curl/README.md) sends requests and serves the page.
- [Vue interface](web/README.md) contains the browser code and build instructions.
- [Python tests](tests/README.md) use local HTTP fixtures.
- [Design documents](doc/README.md) describe the program and its implementation.

This directory has its own Git history. Run `git log --oneline` here or `git -C outputs/gui_curl log --oneline` from the workspace root.

[↑ Back to Table of Contents](#table-of-contents)
