# Desktop interface source

<a id="table-of-contents"></a>
## Table of Contents

- [Source responsibilities](#source-responsibilities)

## Source responsibilities

`App.vue` sends the current form over the Qt message channel in `native.js`. It also asks the native window to copy text or save response bytes. `preview.js` decodes response bytes and formats JSON for display. `main.js` mounts the page, and `style.css` defines the layout. Follow the [web directory guide](../README.md#build-and-test-the-interface) to rebuild after editing these files.

[↑ Back to Table of Contents](#table-of-contents)
