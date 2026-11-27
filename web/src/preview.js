const PREVIEW_LENGTH = 160_000
const HIGHLIGHT_LIMIT = 8_000
const JSON_SPACES = ' \t\r\n'
const JSON_PUNCTUATION = '{}[]:,'
const BINARY_TYPE = /^(?:image\/(?!svg\+xml$)|audio\/|video\/|application\/(?:octet-stream|pdf|zip|gzip|wasm)$)/i

/**
 * Decodes a response for safe display and keeps its bytes for downloading.
 *
 * The browser validates JSON but formats the original tokens, keeping numbers,
 * repeated keys, and escapes intact. The response object is not changed.
 *
 * @param {{body_base64: string, headers: {name: string, value: string}[]}} response -
 *   Required base64-encoded body (empty for no body) and ordered response headers.
 * @returns {{kind: 'empty' | 'binary' | 'text' | 'json', bytes: Uint8Array,
 *   raw: string | null, preview: string, tokens: {kind: string, text: string}[] | null,
 *   previewTruncated: boolean}}
 *   The full bytes and raw decoded text (null for binary), a bounded preview,
 *   optional ordered segments for coloring, and whether the preview omits text.
 */
export function readResponseBody(response) {
  const bytes = Uint8Array.from(atob(response.body_base64), (char) => char.charCodeAt(0))
  const base = { bytes, raw: null, preview: '', tokens: null, previewTruncated: false }
  if (bytes.length === 0) return { ...base, kind: 'empty', raw: '' }

  const contentType = response.headers.find((header) => header.name.toLowerCase() === 'content-type')?.value ?? ''
  const mediaType = contentType.split(';', 1)[0].trim()
  if (BINARY_TYPE.test(mediaType)) return { ...base, kind: 'binary' }

  const raw = decodeText(bytes, contentType)
  if (raw === null) return { ...base, kind: 'binary' }
  try {
    JSON.parse(raw)
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error
    if (/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/.test(raw)) return { ...base, kind: 'binary' }
    return { ...base, kind: 'text', raw, preview: raw.slice(0, PREVIEW_LENGTH), previewTruncated: raw.length > PREVIEW_LENGTH }
  }
  return { ...base, kind: 'json', raw, ...formatJsonPreview(raw) }
}

/**
 * Decodes body bytes without replacing invalid text sequences.
 *
 * A usable declared charset takes precedence over UTF-8. The caller can check
 * for valid JSON before deciding whether decoded control characters are binary.
 *
 * @param {Uint8Array} bytes - Non-empty response bytes.
 * @param {string} contentType - Content-Type header value or an empty string.
 * @returns {string | null} Decoded text, or null when it should not be displayed.
 */
function decodeText(bytes, contentType) {
  const charset = /;\s*charset\s*=\s*(?:"([^"]+)"|([^;\s]+))/i.exec(contentType)
  let decoder
  try {
    decoder = new TextDecoder(charset?.[1] ?? charset?.[2] ?? 'utf-8', { fatal: true })
  } catch (error) {
    if (!(error instanceof RangeError)) throw error
    decoder = new TextDecoder('utf-8', { fatal: true })
  }
  try {
    return decoder.decode(bytes)
  } catch (error) {
    if (!(error instanceof TypeError)) throw error
    return null
  }
}

/**
 * Finds the next non-whitespace character in validated JSON source.
 *
 * JSON only permits four whitespace characters between tokens.
 *
 * @param {string} text - Source already accepted by JSON.parse.
 * @param {number} offset - Nonnegative index at which to start scanning.
 * @returns {number} Index of the next token, or the length of the source.
 */
function skipJsonSpaces(text, offset) {
  while (offset < text.length && JSON_SPACES.includes(text[offset])) offset++
  return offset
}

/**
 * Scans one token without interpreting a number or unescaping a string.
 *
 * The caller has already checked the JSON grammar. Escaped quotes do not end
 * strings, and punctuation outside strings forms one-character tokens.
 *
 * @param {string} text - Source already accepted by JSON.parse.
 * @param {number} start - Index at the first character of a token.
 * @returns {number} Index just after the token.
 */
function findTokenEnd(text, start) {
  let end = start + 1
  if (JSON_PUNCTUATION.includes(text[start])) return end
  if (text[start] === '"') {
    while (text[end] !== '"') {
      if (text[end] === '\\') end++
      end++
    }
    return end + 1
  }
  while (end < text.length && !JSON_SPACES.includes(text[end]) && !JSON_PUNCTUATION.includes(text[end])) end++
  return end
}

/**
 * Indents JSON for display and groups each colored span with its whitespace.
 *
 * The preview stops at its size limit. Large token counts switch to plain text
 * to keep the page responsive even when a response has thousands of values.
 *
 * @param {string} text - Valid JSON source, including its original token spelling.
 * @returns {{preview: string, tokens: {kind: string, text: string}[] | null, previewTruncated: boolean}}
 *   Formatted text, optional colored segments in source order, and truncation state.
 */
function formatJsonPreview(text) {
  const parts = []
  let tokens = []
  let offset = 0
  let depth = 0
  let length = 0
  let previous = ''
  while ((offset = skipJsonSpaces(text, offset)) < text.length) {
    const end = findTokenEnd(text, offset)
    const first = text[offset]
    const word = text.slice(offset, end)
    const opening = word === '{' || word === '['
    const closing = word === '}' || word === ']'
    const afterOpening = previous === '{' || previous === '['
    if (closing) depth--
    const lineBreak = previous === ',' || (afterOpening && !closing) || (closing && !afterOpening)
    const gap = previous === ':' ? ' ' : lineBreak ? '\n' + '  '.repeat(Math.min(depth, 48)) : ''
    const remaining = PREVIEW_LENGTH - length
    const segment = (gap + word).slice(0, remaining)
    parts.push(segment)
    if (tokens) {
      if (tokens.length === HIGHLIGHT_LIMIT) {
        tokens = null
      } else {
        let kind = 'punctuation'
        if (first === '"') kind = text[skipJsonSpaces(text, end)] === ':' ? 'key' : 'string'
        else if (word === 'true' || word === 'false') kind = 'boolean'
        else if (word === 'null') kind = 'null'
        else if (!JSON_PUNCTUATION.includes(first)) kind = 'number'
        tokens.push({ kind, text: segment })
      }
    }
    if (gap.length + word.length > remaining) {
      return { preview: parts.join(''), tokens, previewTruncated: true }
    }
    length += segment.length
    if (opening) depth++
    previous = word
    offset = end
  }
  return { preview: parts.join(''), tokens, previewTruncated: false }
}

export const RAW_PREVIEW_LENGTH = PREVIEW_LENGTH
