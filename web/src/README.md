# Browser source

<a id="table-of-contents"></a>
## Table of Contents

- [Source responsibilities](#source-responsibilities)

## Source responsibilities

`App.vue` sends the current form to the local Python service and displays the result. `preview.js` decodes response bytes, formats JSON for display, and retains the original body bytes for downloads. `main.js` mounts the page, and `style.css` defines the layout. Follow the [web directory guide](../README.md#build-and-test-the-interface) to rebuild after editing these files.

[↑ Back to Table of Contents](#table-of-contents)
