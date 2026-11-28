# GUI Curl

GUI Curl is a desktop app for sending HTTP requests. Open its executable, enter a URL, and choose a method. The same window shows the response status, connection time, headers, and a highlighted JSON preview. The packaged app does not need Python, Node.js, the `curl` command, or a separate browser. Local builds are stored in `packaging/release/`.

<a id="table-of-contents"></a>
## Table of Contents

- [Open on Windows](#open-on-windows)
- [Open on Linux](#open-on-linux)
- [Send and inspect a request](#send-and-inspect-a-request)
- [Limits and privacy](#limits-and-privacy)
- [Build and test from source](#build-and-test-from-source)

## Open on Windows

Extract `gui-curl-windows-x86_64.zip` on 64-bit Windows and double-click `gui-curl.exe` in the extracted `gui-curl` folder. Keep the `_internal` folder next to the executable. The release is unsigned, so Windows may show a warning. Use archives from a source you trust. To check that an archive arrived unchanged, compare its SHA-256 hash with the supplied checksum.

[↑ Back to Table of Contents](#table-of-contents)

## Open on Linux

Extract `gui-curl-linux-x86_64.tar.gz` and open the `gui-curl` executable inside the extracted `gui-curl` folder. The executable has no filename extension. Use the file manager or run `./gui-curl` from that folder. Keep `_internal` next to it. If your extractor dropped the execute permission, restore it with `chmod +x gui-curl`. The tar archive preserves it when extracted normally.

The release targets 64-bit Ubuntu 24.04 or later, Debian 13 or later, and current Arch Linux. Run it as a normal user in a graphical session. A minimal Linux installation may lack desktop libraries. For Ubuntu 24.04 and Debian 13, the following packages provide the required libraries on those systems:

```bash
sudo apt install libgl1 libegl1 libnss3 libnspr4 libx11-xcb1 libxcb-cursor0 libxkbcommon-x11-0 libxkbfile1 libxcb-shape0 libgbm1 libasound2t64 libpulse0 libatk-bridge2.0-0t64 libcups2t64
```

On Arch, install the corresponding packages from your desktop environment or package manager: `libglvnd`, `nss`, `nspr`, `libx11`, `xcb-util-cursor`, `libxkbcommon-x11`, `libxkbfile`, `libxcb`, `mesa`, `alsa-lib`, `libpulse`, `at-spi2-core`, and `libcups`. The embedded renderer requires the usual [Qt sandbox support](https://doc.qt.io/qtwebengine/qtwebengine-platform-notes.html#sandboxing-support). If Ubuntu's [AppArmor user namespace restriction](https://documentation.ubuntu.com/release-notes/24.04/#unprivileged-user-namespace-restrictions) prevents the app from opening, ask the administrator for a profile specific to the installed application. Keep the renderer sandbox enabled.

[↑ Back to Table of Contents](#table-of-contents)

## Send and inspect a request

1. Enter a full URL, such as `https://example.com/`, and choose **GET** or another method. Select **Custom…** to type a method that is not listed.
2. Use **Add header** to supply a name and value. Choose a **Body** format to send text. The JSON and form choices set the content type; they send the text you type without rewriting it.
3. Select **Send request**. **Preview** formats valid JSON, **Raw** shows unformatted text, and **Headers** lists response header fields in order. Use **Save body** to choose a destination in the system file picker or **Copy raw text** to copy the full decoded text.
4. If a request times out, GUI Curl shows the timeout, target, and port. It shows the HTTP status only if the target sent one.

TCP latency measures the time spent opening a network connection. It excludes domain name lookup, HTTPS negotiation, and the time spent waiting for the response. If you turn on **Follow redirects**, headers or the body may go to another host, and the timing can include more than one connection.

[↑ Back to Table of Contents](#table-of-contents)

## Limits and privacy

GUI Curl uses libcurl for HTTP and HTTPS. It does not expose every curl option, other protocols, file uploads, proxy configuration, or client certificates. It verifies HTTPS certificates and sends requests directly. The desktop window loads bundled files only: it does not listen on a network port or save request history.

Requests accept up to 1 MiB of body text. Responses accept up to 2 MiB after decompression. Long previews show less than the full body, but **Save body** keeps all decoded bytes. The headers still show what the target sent, including any original `Content-Encoding`.

[↑ Back to Table of Contents](#table-of-contents)

## Build and test from source

See the [release build guide](packaging/README.md) for the build tools, packaging commands, and archive locations. To launch from source instead, activate the build environment and run:

```text
python -m pip install --only-binary=:all: -r requirements-desktop.txt
npm --prefix web ci
npm --prefix web run build
python -m gui_curl
```

- [Python package](gui_curl/README.md) contains the desktop window and HTTP engine.
- [Vue interface](web/README.md) contains the window contents and frontend tests.
- [Python tests](tests/README.md) exercise the request engine and desktop message contract.
- [Design documents](doc/README.md) describe the request feature and desktop release.

[↑ Back to Table of Contents](#table-of-contents)
