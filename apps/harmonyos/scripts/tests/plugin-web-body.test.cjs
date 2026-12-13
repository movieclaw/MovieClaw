'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require(
  process.env.HARMONY_TYPESCRIPT_PATH
    || '/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony/ets/build-tools/ets-loader/node_modules/typescript'
);

function extractStaticMethod(name) {
  const file = path.resolve(__dirname, '../../entry/src/main/ets/plugins/PluginWebPage.ets');
  const src = fs.readFileSync(file, 'utf8');
  const start = src.indexOf(`private static ${name}(`);
  assert.ok(start >= 0, `PluginWebPage.${name} not found`);
  let depth = 0;
  let i = src.indexOf('{', start);
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}' && --depth === 0) break;
  }
  const method = src.slice(start, i + 1).replace('private static ', 'static ');
  const js = ts.transpileModule(`class P { ${method} }`, {
    compilerOptions: { target: ts.ScriptTarget.ES2021 },
  }).outputText;
  const methodName = name.replace(/^async\s+/, '');
  return new Function(`${js}; return P.${methodName};`)();
}

function makeStream({ chunked = false, chunks = [], trailingZeroEof = false }) {
  const queue = chunks.map((s) => Buffer.from(s, 'utf8'));
  const total = queue.reduce((n, b) => n + b.byteLength, 0);
  let eof = false;
  return {
    async initialize() {},
    isChunked() { return chunked; },
    getSize() { return chunked ? 0 : total; },
    isEof() { return eof; },
    async read(size) {
      if (queue.length === 0) {
        eof = true;
        return new ArrayBuffer(0);
      }
      const head = queue[0];
      const take = Math.min(head.byteLength, size);
      const slice = head.subarray(0, take);
      if (take < head.byteLength) {
        queue[0] = head.subarray(take);
      } else {
        queue.shift();
      }
      if (queue.length === 0 && !trailingZeroEof) {
        eof = true;
      }
      return slice.buffer.slice(slice.byteOffset, slice.byteOffset + slice.byteLength);
    },
  };
}

const readBody = extractStaticMethod('async readBody');
const headersOf = extractStaticMethod('headersOf');

test('PluginWebPage.readBody reads non-empty chunked body with trailing 0-byte EOF', async () => {
  const buf = await readBody(makeStream({
    chunked: true,
    chunks: ['{"ok":', 'true}'],
    trailingZeroEof: true,
  }));
  assert.ok(buf instanceof ArrayBuffer);
  assert.equal(Buffer.from(buf).toString('utf8'), '{"ok":true}');
});

test('PluginWebPage.readBody returns undefined for empty chunked and empty fixed-size streams', async () => {
  assert.equal(await readBody(makeStream({ chunked: true, chunks: [], trailingZeroEof: true })), undefined);
  assert.equal(await readBody(makeStream({ chunked: false, chunks: [] })), undefined);
});

test('PluginWebPage.readBody reads multi-chunk fixed-size non-chunked stream without short-read truncation', async () => {
  const buf = await readBody(makeStream({ chunked: false, chunks: ['hel', 'lo ', 'world'] }));
  assert.equal(Buffer.from(buf).toString('utf8'), 'hello world');
});

test('PluginWebPage.readBody reads single-chunk fixed-size stream', async () => {
  const buf = await readBody(makeStream({ chunked: false, chunks: ['hello'] }));
  assert.equal(Buffer.from(buf).toString('utf8'), 'hello');
});

test('PluginWebPage.headersOf strips transfer-encoding and hop-by-hop headers', () => {
  const req = {
    getHeader() {
      return [
        { headerKey: 'Content-Type', headerValue: 'application/json' },
        { headerKey: 'Transfer-Encoding', headerValue: 'chunked' },
        { headerKey: 'Content-Length', headerValue: '12' },
        { headerKey: 'X-Plugin-Test', headerValue: '1' },
      ];
    },
  };
  const h = headersOf(req);
  assert.equal(h['Content-Type'], 'application/json');
  assert.equal(h['X-Plugin-Test'], '1');
  assert.equal(h['Transfer-Encoding'], undefined);
  assert.equal(h['Content-Length'], undefined);
  assert.equal(h['Accept-Encoding'], 'identity');
});
