# Build desktop releases

<a id="table-of-contents"></a>
## Table of Contents

- [Build on the target operating system](#build-on-the-target-operating-system)
- [Release contents](#release-contents)
- [Check the extracted app](#check-the-extracted-app)

## Build on the target operating system

On Windows, use the official 64-bit CPython 3.14 distribution. On Linux, use Ubuntu 24.04 with its Python 3.12 for the release baseline and install the [desktop libraries](../README.md#open-on-linux). Install Node.js 22.12 or newer on either build host. Activate a virtual environment and run these commands from the project root:

```text
python -m pip install --only-binary=:all: -r requirements-release.txt
python packaging/build_desktop.py
```

The builder installs the locked frontend packages, builds Vue, and bundles Python and Qt with PyInstaller. Pass `--skip-web` to use an existing `web/dist`. Build separately on Windows and Linux; one host does not produce both binaries. The [manual GitHub workflow](../.github/workflows/README.md) builds and archives both platforms without publishing them.

[↑ Back to Table of Contents](#table-of-contents)

## Release contents

The builder writes the launcher folder, archive, and SHA-256 checksum inside `packaging/release/`. The Windows ZIP contains `gui-curl/gui-curl.exe`. The Linux tar archive contains the executable `gui-curl/gui-curl`. Keep `_internal/` next to the executable. Linux tar keeps the execute permission, unlike some ZIP extractors. Generated artifacts and build work files are not tracked by Git.

The builder copies [third-party notices](NOTICES.txt) and the license files supplied by the installed packages. The app keeps its Qt libraries in separate files. Review the dependency terms and source distribution obligations before publishing an archive to other users.

[↑ Back to Table of Contents](#table-of-contents)

## Check the extracted app

Run the launcher with `--check-startup` in a graphical session. It closes with exit status `0` after the Vue form can communicate with the native window, or a nonzero status if startup fails.

```powershell
$app = Start-Process .\gui-curl.exe -ArgumentList '--check-startup' -PassThru -Wait
$app.ExitCode
```

```bash
./gui-curl --check-startup
echo $?
```

Then open the app without the flag and send a request to a server you control. Check that the response appears in the same window and that **Save body** writes the expected file.

[↑ Back to Table of Contents](#table-of-contents)
