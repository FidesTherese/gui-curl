# Vue interface

<a id="table-of-contents"></a>
## Table of Contents

- [Build and test the interface](#build-and-test-the-interface)

## Build and test the interface

The [source directory](src/README.md) contains the request form and response views. From the [project root](../README.md) run `npm --prefix web ci`, followed by `npm --prefix web run build`. The build writes `dist/`, which the native desktop window loads from its app files. Build again after editing the interface. Run `npm --prefix web test` to execute the [preview tests](tests/README.md).

[↑ Back to Table of Contents](#table-of-contents)
