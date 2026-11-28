# Desktop build workflow

<a id="table-of-contents"></a>
## Table of Contents

- [Run a build](#run-a-build)

## Run a build

In a GitHub copy of this repository, open **Actions → Build desktop executables → Run workflow**. The workflow tests the program and builds one archive on Windows and one on Linux. Download each archive and its checksum from the completed run. The workflow does not publish a GitHub Release. The [packaging guide](../../packaging/README.md) explains local builds.

Keep this guide in `.github/workflows/`. If you add a `README.md` directly inside `.github/`, GitHub will show it on the repository home page instead of the [project README](../../README.md).

[↑ Back to Table of Contents](#table-of-contents)
