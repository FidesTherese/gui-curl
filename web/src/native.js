let channelPromise

/**
 * Resolves the platform bridge after Qt has registered its workbench object.
 *
 * Qt injects QWebChannel into the installed document. A regular browser has no
 * Qt transport, so it cannot send the form or invoke native clipboard actions.
 * @returns {Promise<object>} The Qt-owned workbench proxy. Its exposed API has
 *   `confirmInterfaceReady`, `startTransfer`, `transferFinished`, `copyText`,
 *   and `saveResponse` members.
 */
export function connectWorkbench() {
  channelPromise ??= new Promise((resolve, reject) => {
    if (!window.qt?.webChannelTransport || typeof window.QWebChannel !== 'function') {
      reject(new Error('The native app connection is missing.'))
      return
    }
    new window.QWebChannel(window.qt.webChannelTransport, ({ objects }) => {
      if (objects.workbench) resolve(objects.workbench)
      else reject(new Error('The native workbench is unavailable.'))
    })
  })
  return channelPromise
}

/**
 * Sends one request and waits for its result from the Python worker.
 *
 * The form permits only one pending request. The listener attaches before
 * submission so a fast result cannot arrive before the form is ready for it.
 * @param {{url: string, method: string, headers: {name: string, value: string}[],
 *   body: string | null, timeout_seconds: number, follow_redirects: boolean}} payload -
 *   Full request draft, with headers in order and an optional body.
 * @returns {Promise<object>} A result with `ok: true` and `response` (status, final
 *   URL, header pairs, base64 body, timings and redirect count), or `ok: false`
 *   and `error` (code, message, and optional target URL, port, status and timings).
 */
export async function sendThroughWorkbench(payload) {
  const bridge = await connectWorkbench()
  return new Promise((resolve, reject) => {
    const receive = (encoded) => {
      bridge.transferFinished.disconnect(receive)
      try {
        resolve(JSON.parse(encoded))
      } catch (error) {
        reject(error)
      }
    }
    bridge.transferFinished.connect(receive)
    bridge.startTransfer(JSON.stringify(payload), (accepted) => {
      if (!accepted) {
        bridge.transferFinished.disconnect(receive)
        resolve({ ok: false, error: { code: 'busy', message: 'A request is already running.' } })
      }
    })
  })
}

/**
 * Asks the native window to copy or save after the user clicks a control.
 *
 * The app hands raw text to the clipboard or opens a file dialog itself. The
 * renderer never gives Python a destination path.
 * @param {'copyText' | 'saveResponse'} action - An installed bridge slot.
 * @param {string} value - Decoded response text for copy, or `json`, `txt`, or `bin` for save.
 * @returns {Promise<boolean | string>} Copy success or one of `saved`, `cancelled`, `failed`.
 */
export async function runResponseAction(action, value) {
  const bridge = await connectWorkbench()
  return new Promise((resolve) => bridge[action](value, resolve))
}
