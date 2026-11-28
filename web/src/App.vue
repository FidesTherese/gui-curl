<script setup>
import { computed, onMounted, ref, shallowRef } from 'vue'
import { RAW_PREVIEW_LENGTH, readResponseBody } from './preview.js'
import { connectWorkbench, runResponseAction, sendThroughWorkbench } from './native.js'

const methods = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS']
const headerLimit = 64
const bodyTypes = {
  text: 'text/plain; charset=utf-8',
  json: 'application/json',
  form: 'application/x-www-form-urlencoded',
}
const views = ['Preview', 'Raw', 'Headers']
const url = ref('')
const method = ref('GET')
const customMethod = ref('')
const headerRows = ref([])
const bodyMode = ref('none')
const bodyDraft = ref('')
const timeout = ref(30)
const followRedirects = ref(false)
const sending = ref(false)
const connected = ref(false)
const response = shallowRef(null)
const responseBody = shallowRef(null)
const failure = shallowRef(null)
const view = ref('Preview')
const actionNotice = ref('')
let nextHeaderId = 1

onMounted(() => {
  connectWorkbench().then((bridge) => {
    bridge.confirmInterfaceReady()
    connected.value = true
  }).catch(() => {
    failure.value = { message: 'Open GUI Curl from its desktop executable to send a request.' }
  })
})

const chosenMethod = computed(() => method.value === 'custom' ? customMethod.value.trim() : method.value)
const showBody = computed(() => chosenMethod.value !== 'HEAD' && bodyMode.value !== 'none')
const statusTone = computed(() => {
  const status = response.value?.status
  return status >= 400 ? 'bad' : status >= 300 ? 'notice' : 'good'
})

/**
 * Adds a blank header field to the request draft.
 *
 * The stable row number lets keyboard focus stay with the right input when
 * a different header is removed. The request engine accepts up to 64 fields.
 */
function addHeader() {
  if (headerRows.value.length < headerLimit) {
    headerRows.value.push({ id: nextHeaderId++, name: '', value: '' })
  }
}

/**
 * Removes a header from the draft before the next send.
 *
 * The remaining rows stay in their original order.
 * @param {number} id - Unique positive number assigned when the row was added.
 */
function removeHeader(id) {
  headerRows.value = headerRows.value.filter((row) => row.id !== id)
}

/**
 * Builds the request message for the native window without changing the form.
 *
 * Blank header rows are omitted. A body preset supplies Content-Type only when
 * the user did not add that header. An empty body is distinct from no body.
 * @returns {{url: string, method: string, headers: {name: string, value: string}[],
 *   body: string | null, timeout_seconds: number, follow_redirects: boolean}}
 *   The target URL, method, ordered headers, optional UTF-8 text body, timeout
 *   in seconds, and redirect choice. The request engine validates all fields.
 */
function buildRequest() {
  const headers = headerRows.value
    .map(({ name, value }) => ({ name: name.trim(), value }))
    .filter(({ name, value }) => name !== '' || value !== '')
  if (showBody.value && !headers.some(({ name }) => name.toLowerCase() === 'content-type')) {
    headers.push({ name: 'Content-Type', value: bodyTypes[bodyMode.value] })
  }
  return {
    url: url.value.trim(),
    method: chosenMethod.value,
    headers,
    body: showBody.value ? bodyDraft.value : null,
    timeout_seconds: Number(timeout.value),
    follow_redirects: followRedirects.value,
  }
}

/**
 * Sends the current request and displays a response or a readable error.
 *
 * Each send replaces the previous result. While it runs, the form does not
 * issue another request and the page announces that it is waiting.
 */
async function submitRequest() {
  if (sending.value || !connected.value) return
  sending.value = true
  response.value = null
  responseBody.value = null
  failure.value = null
  view.value = 'Preview'
  actionNotice.value = ''
  try {
    const payload = buildRequest()
    if (payload.headers.length > headerLimit) {
      failure.value = { message: 'The body format adds a Content-Type header. Remove a header or use an existing row for Content-Type.' }
      return
    }
    const result = await sendThroughWorkbench(payload)
    if (result.ok) {
      responseBody.value = readResponseBody(result.response)
      response.value = result.response
    } else {
      failure.value = result.error
    }
  } catch {
    failure.value = { message: 'GUI Curl could not read the result. Close and reopen the desktop app to try again.' }
  } finally {
    sending.value = false
  }
}

/**
 * Formats a measured duration for the response summary.
 *
 * A missing measurement is distinguished from a time rounded to zero.
 * @param {number | null} duration - Nonnegative milliseconds, or null if not measured.
 * @returns {string} The localized duration with its unit, or an availability message.
 */
function formatDuration(duration) {
  return duration === null ? 'Not measured' : `${duration.toLocaleString(undefined, { maximumFractionDigits: 3 })} ms`
}

/**
 * Copies the full decoded response text, not just the visible preview.
 *
 * The native window writes to the clipboard after the user clicks Copy.
 */
async function copyResponseText() {
  const text = responseBody.value?.raw
  if (!text) return
  try {
    const copied = await runResponseAction('copyText', text)
    actionNotice.value = copied ? 'Raw text copied.' : 'The text could not be copied. You can still save the response.'
  } catch {
    actionNotice.value = 'The text could not be copied. You can still save the response.'
  }
}

/**
 * Opens a system file picker to save the full response body.
 *
 * The native window owns the bytes and uses a locally chosen filename,
 * not a path supplied by the server or the renderer.
 */
async function saveResponseBody() {
  const body = responseBody.value
  if (!body?.bytes.length) return
  const extension = body.kind === 'json' ? 'json' : body.kind === 'text' ? 'txt' : 'bin'
  try {
    const status = await runResponseAction('saveResponse', extension)
    actionNotice.value = status === 'saved' ? 'Response saved.' : status === 'failed' ? 'The response could not be saved.' : ''
  } catch {
    actionNotice.value = 'The response could not be saved.'
  }
}
</script>

<template>
  <main class="workbench">
    <header class="masthead">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true">&gt;_</span>
        <div>
          <p class="eyebrow">HTTP WORKBENCH</p>
          <h1>GUI Curl</h1>
        </div>
      </div>
      <p class="local-badge"><span class="local-dot" aria-hidden="true"></span> Running locally</p>
    </header>

    <div class="workspace">
      <form class="panel request-panel" aria-labelledby="request-title" @submit.prevent="submitRequest">
        <div class="panel-heading">
          <div>
            <h2 id="request-title">Request</h2>
            <p>Choose a method and enter the URL you want to call.</p>
          </div>
        </div>

        <div class="target-fields">
          <div class="field">
            <label for="method">Method</label>
            <select id="method" v-model="method">
              <option v-for="item in methods" :key="item">{{ item }}</option>
              <option value="custom">Custom…</option>
            </select>
          </div>
          <div class="field">
            <label for="url">Request URL</label>
            <input id="url" v-model="url" placeholder="https://example.com" required autocomplete="off" spellcheck="false">
          </div>
        </div>
        <div v-if="method === 'custom'" class="field custom-method">
          <label for="custom-method">Custom method</label>
          <input id="custom-method" v-model="customMethod" maxlength="32" required placeholder="PROPFIND" autocomplete="off" spellcheck="false">
        </div>

        <section class="request-section" aria-labelledby="headers-title">
          <div class="section-heading">
            <h3 id="headers-title">Headers</h3>
            <button class="button secondary compact" type="button" :disabled="headerRows.length >= headerLimit" @click="addHeader">Add header</button>
          </div>
          <p v-if="headerRows.length === 0" class="hint">No custom headers. Add one to send a value such as <code>Accept: application/json</code>.</p>
          <div v-for="(row, index) in headerRows" :key="row.id" class="header-row">
            <input v-model="row.name" :aria-label="`Header name ${index + 1}`" placeholder="Name" autocomplete="off" spellcheck="false">
            <input v-model="row.value" :aria-label="`Header value ${index + 1}`" placeholder="Value" autocomplete="off" spellcheck="false">
            <button class="button icon-button" type="button" :aria-label="`Remove header ${index + 1}`" @click="removeHeader(row.id)">×</button>
          </div>
        </section>

        <section class="request-section" aria-labelledby="body-title">
          <div class="section-heading">
            <h3 id="body-title">Body</h3>
            <select v-model="bodyMode" aria-label="Body format" class="body-format" :disabled="chosenMethod === 'HEAD'">
              <option value="none">None</option>
              <option value="text">Text</option>
              <option value="json">JSON</option>
              <option value="form">Form (URL-encoded)</option>
            </select>
          </div>
          <p v-if="chosenMethod === 'HEAD'" class="hint">HEAD sends no body.</p>
          <p v-else-if="!showBody" class="hint">Select a format to add request text.</p>
          <template v-else>
            <p v-if="bodyMode === 'form'" class="hint">Enter URL-encoded text, such as <code>name=Ada&amp;city=London</code>.</p>
            <textarea v-model="bodyDraft" aria-label="Request body" rows="6" spellcheck="false" autocomplete="off" />
          </template>
        </section>

        <section class="request-section request-options" aria-label="Request options">
          <div class="field">
            <label for="timeout">Timeout (seconds)</label>
            <input id="timeout" v-model.number="timeout" type="number" step="any" min="0.001" max="120" required>
          </div>
          <div class="redirect-option">
            <label class="checkbox" for="redirects"><input id="redirects" v-model="followRedirects" type="checkbox" aria-describedby="redirect-hint"> Follow redirects</label>
            <p id="redirect-hint" class="hint">A redirect may send headers or the body to another host.</p>
          </div>
        </section>

        <div class="send-row">
          <button class="button primary" type="submit" :disabled="sending || !connected">{{ sending ? 'Sending…' : 'Send request' }}</button>
        </div>
      </form>

      <section class="panel response-panel" aria-labelledby="response-title">
        <div class="panel-heading">
          <div>
            <h2 id="response-title">Response</h2>
            <p>Inspect the status, timing, headers, and body.</p>
          </div>
          <button v-if="responseBody?.bytes.length" class="button secondary compact" type="button" @click="saveResponseBody">Save body</button>
        </div>

        <div v-if="sending" class="response-placeholder" role="status">
          <p class="placeholder-title">Waiting for the server…</p>
          <p>The request will stop if it reaches the timeout.</p>
        </div>
        <div v-else-if="failure" class="failure" role="alert">
          <h3>{{ failure.code === 'timeout' ? 'Request timed out' : 'Request did not complete' }}</h3>
          <p v-if="failure.code !== 'timeout'">{{ failure.message }}</p>
          <dl v-if="failure.url" class="failure-details">
            <dt>Target URL</dt><dd class="mono">{{ failure.url }}</dd>
            <dt>Port</dt><dd>{{ failure.port }}</dd>
            <dt>HTTP status</dt><dd>{{ failure.status ?? 'Not received' }}</dd>
            <dt>Timeout</dt><dd>{{ failure.timeout_seconds }} s</dd>
            <template v-if="failure.tcp_latency_ms != null">
              <dt>TCP latency</dt><dd>{{ formatDuration(failure.tcp_latency_ms) }}</dd>
            </template>
          </dl>
        </div>
        <template v-else-if="response">
          <div class="response-summary" role="status">
            <dl class="metrics">
              <div><dt>HTTP status</dt><dd><span class="status-chip" :class="statusTone">{{ response.status }}</span></dd></div>
              <div><dt>TCP latency</dt><dd>{{ formatDuration(response.tcp_latency_ms) }}</dd></div>
              <div><dt>Total time</dt><dd>{{ formatDuration(response.elapsed_ms) }}</dd></div>
            </dl>
            <p class="destination"><span>Final URL</span> <code>{{ response.url }}</code></p>
            <p v-if="response.redirect_count" class="hint">Redirects followed: {{ response.redirect_count }}. Timing can include more than one connection.</p>
          </div>

          <div class="response-tools">
            <div class="view-switcher" role="group" aria-label="Response view">
              <button v-for="item in views" :key="item" type="button" :aria-pressed="view === item" @click="view = item">{{ item }}</button>
            </div>
            <button v-if="responseBody.raw" class="button secondary compact" type="button" @click="copyResponseText">Copy raw text</button>
          </div>
          <p v-if="actionNotice" class="hint copy-notice" role="status">{{ actionNotice }}</p>

          <template v-if="view === 'Headers'">
            <table v-if="response.headers.length" class="response-headers" aria-label="Response headers">
              <thead><tr><th scope="col">Header</th><th scope="col">Value</th></tr></thead>
              <tbody><tr v-for="(header, index) in response.headers" :key="index"><td>{{ header.name }}</td><td>{{ header.value }}</td></tr></tbody>
            </table>
            <p v-else class="response-placeholder">No response headers were received.</p>
          </template>
          <div v-else-if="responseBody.kind === 'empty'" class="response-placeholder"><p>This response has no body.</p></div>
          <div v-else-if="responseBody.kind === 'binary'" class="response-placeholder"><p>This response is not readable as text. Save it to keep the bytes.</p></div>
          <template v-else>
            <p class="preview-caption">{{ view === 'Raw' ? 'Raw response text' : responseBody.kind === 'json' ? 'Formatted JSON' : 'Response text' }}</p>
            <pre v-if="view === 'Preview' && responseBody.tokens" class="body-preview mono" tabindex="0" aria-label="Formatted JSON"><span v-for="(token, index) in responseBody.tokens" :key="index" :class="`json-${token.kind}`">{{ token.text }}</span></pre>
            <pre v-else class="body-preview mono" tabindex="0" aria-label="Response body">{{ view === 'Raw' ? responseBody.raw.slice(0, RAW_PREVIEW_LENGTH) : responseBody.preview }}</pre>
            <p v-if="view === 'Raw' ? responseBody.raw.length > RAW_PREVIEW_LENGTH : responseBody.previewTruncated" class="hint preview-limit">The preview is shortened. Save the response for the full body.</p>
          </template>
        </template>
        <div v-else class="response-placeholder">
          <span class="placeholder-mark" aria-hidden="true">{ }</span>
          <p class="placeholder-title">No response yet</p>
          <p>Send a request to see the result here.</p>
        </div>
      </section>
    </div>

    <footer class="footer-note">GUI Curl sends HTTP and HTTPS requests from this machine. It does not save your requests.</footer>
  </main>
</template>
