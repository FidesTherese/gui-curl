import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readResponseBody } from '../src/preview.js'

/**
 * Creates a browser response for the preview tests without changing its bytes.
 *
 * @param {string | Buffer} body - Text to encode as UTF-8, or explicit response bytes.
 * @param {string} [contentType] - Optional Content-Type header value.
 * @returns {{body_base64: string, headers: {name: string, value: string}[]}}
 *   The base64-encoded body and optional Content-Type field, with no other headers.
 */
function responseWithBody(body, contentType) {
  return {
    body_base64: Buffer.from(body).toString('base64'),
    headers: contentType ? [{ name: 'Content-Type', value: contentType }] : [],
  }
}

test('pretty prints and highlights JSON without changing large numbers or duplicate fields', () => {
  const raw = '{"id":9007199254740993,"id":-1e-10,"other":[true,null,"a\\nb"],"empty":[]}'
  const body = readResponseBody(responseWithBody(raw, 'text/plain'))
  assert.equal(body.kind, 'json')
  assert.equal(body.raw, raw)
  assert.equal(body.preview, [
    '{', '  "id": 9007199254740993,', '  "id": -1e-10,', '  "other": [',
    '    true,', '    null,', '    "a\\nb"', '  ],', '  "empty": []', '}',
  ].join('\n'))
  assert.deepEqual(body.tokens.filter(({ kind }) => kind === 'key').map(({ text }) => text.trim()), [
    '"id"', '"id"', '"other"', '"empty"',
  ])
  assert.equal(body.tokens.map(({ text }) => text).join(''), body.preview)
})

test('renders malformed JSON and HTML as text and honors a declared text encoding', () => {
  for (const [input, expected, type] of [
    ['{"message":', '{"message":', 'application/json'],
    ['<script>globalThis.executed = true</script>', '<script>globalThis.executed = true</script>', 'text/html'],
    [Buffer.from([0x63, 0x61, 0x66, 0xe9]), 'café', 'text/plain; charset="ISO-8859-1"'],
  ]) {
    const body = readResponseBody(responseWithBody(input, type))
    assert.equal(body.kind, 'text')
    assert.equal(body.preview, expected)
    assert.equal(body.tokens, null)
  }
})

test('formats JSON that contains a literal delete character inside a string', () => {
  const raw = '{"message":"a\u007fb"}'
  const body = readResponseBody(responseWithBody(raw))
  assert.equal(body.kind, 'json')
  assert.equal(body.preview, '{\n  "message": "a\u007fb"\n}')
})

test('keeps binary bytes intact and distinguishes an empty response', () => {
  const body = readResponseBody(responseWithBody(Buffer.from([0x00, 0xff, 0x80])))
  assert.equal(body.kind, 'binary')
  assert.deepEqual([...body.bytes], [0x00, 0xff, 0x80])
  assert.equal(body.raw, null)
  assert.equal(readResponseBody(responseWithBody('42', 'application/octet-stream')).kind, 'binary')
  assert.equal(readResponseBody(responseWithBody('')).kind, 'empty')
})

test('bounds the preview without cutting bytes from the download', () => {
  const raw = JSON.stringify({ detail: 'u'.repeat(180_000) })
  const body = readResponseBody(responseWithBody(raw))
  assert.equal(body.kind, 'json')
  assert.equal(body.previewTruncated, true)
  assert.equal(body.preview.length, 160_000)
  assert.equal(new TextDecoder().decode(body.bytes), raw)
})

test('skips syntax colors on dense JSON while keeping its formatted preview', () => {
  const body = readResponseBody(responseWithBody(JSON.stringify(new Array(4500).fill(0))))
  assert.equal(body.kind, 'json')
  assert.equal(body.previewTruncated, false)
  assert.equal(body.tokens, null)
  assert.ok(body.preview.startsWith('[\n  0,\n  0,'))
})
