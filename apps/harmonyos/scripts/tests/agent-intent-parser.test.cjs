// Host regressions for AgentIntentParser (小艺端侧 A2A 自然语言 → ContinuationTarget 落点).
// Transpiles the production ArkTS parser without the Harmony runtime; ContinuationTarget is stubbed.
'use strict';
const { test, describe } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const tsCandidates = [
  process.env.HARMONY_TYPESCRIPT_PATH,
  path.join(
    process.env.DEVECO_SDK_HOME || 'C:/Program Files/Huawei/DevEco Studio/sdk',
    'default/openharmony/ets/build-tools/ets-loader/node_modules/typescript',
  ),
  'D:/DevEco Studio/sdk/default/openharmony/ets/build-tools/ets-loader/node_modules/typescript',
  path.resolve(__dirname, '../../../../node_modules/typescript'),
].filter(Boolean);
const tsPath = tsCandidates.find((p) => fs.existsSync(p));
assert.ok(tsPath, 'TypeScript compiler not found for host tests');
const ts = require(tsPath);

const ETS_ROOT = path.resolve(__dirname, '../../entry/src/main/ets');

class ContinuationTarget {
  constructor(kind, origin = '', libraryId = 0, mediaItemId = 0, fileId = 0, season = 0, episode = 0,
    positionMs = 0, subscriptionId = 0, query = '', title = '') {
    this.kind = kind;
    this.origin = origin;
    this.libraryId = libraryId;
    this.mediaItemId = mediaItemId;
    this.fileId = fileId;
    this.season = season;
    this.episode = episode;
    this.positionMs = positionMs;
    this.subscriptionId = subscriptionId;
    this.query = query;
    this.title = title;
  }
}

function loadParser() {
  const fileName = path.join(ETS_ROOT, 'agentextability', 'AgentIntentParser.ets');
  const source = fs.readFileSync(fileName, 'utf8');
  const js = ts.transpileModule(source, {
    fileName,
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 },
  }).outputText;
  const mod = { exports: {} };
  function req(name) {
    if (name === '../common/ContinuationBridge') {
      return { ContinuationTarget };
    }
    throw new Error(`Unexpected import "${name}"`);
  }
  new Function('require', 'module', 'exports', js)(req, mod, mod.exports);
  return mod.exports;
}

const parser = loadParser();

describe('AgentIntentParser.parseAgentUtterance', () => {
  test('continue play phrases map to continue_latest', () => {
    for (const phrase of ['继续播放', '继续看', '接着看', '帮我续播']) {
      const target = parser.parseAgentUtterance(phrase);
      assert.equal(target?.kind, 'continue_latest', phrase);
    }
  });

  test('play by quoted or plain title', () => {
    const quoted = parser.parseAgentUtterance('用 MovieClaw 播放《流浪地球》');
    assert.equal(quoted?.kind, 'play_by_title');
    assert.equal(quoted?.title, '流浪地球');

    const plain = parser.parseAgentUtterance('用MovieClaw播放流浪地球吧');
    assert.equal(plain?.kind, 'play_by_title');
    assert.equal(plain?.title, '流浪地球');

    const watch = parser.parseAgentUtterance('我想在 MovieClaw 看三体');
    assert.equal(watch?.kind, 'play_by_title');
    assert.equal(watch?.title, '三体');
  });

  test('search keeps keyword in query', () => {
    const target = parser.parseAgentUtterance('在 MovieClaw 里搜三体');
    assert.equal(target?.kind, 'search');
    assert.equal(target?.query, '三体');
  });

  test('subscription list / create / detail', () => {
    assert.equal(parser.parseAgentUtterance('打开 MovieClaw 的订阅列表')?.kind, 'open_subscriptions');
    const create = parser.parseAgentUtterance('用 MovieClaw 订阅三体');
    assert.equal(create?.kind, 'subscribe_voice');
    assert.equal(create?.title, '三体');
    const detail = parser.parseAgentUtterance('三体更到几集了');
    assert.equal(detail?.kind, 'open_subscription_by_title');
    assert.equal(detail?.title, '三体');
  });

  test('unrelated or empty text returns null', () => {
    assert.equal(parser.parseAgentUtterance(''), null);
    assert.equal(parser.parseAgentUtterance('今天天气怎么样'), null);
  });

  test('replyForTarget always returns text', () => {
    const target = new ContinuationTarget('play_by_title', '', 0, 0, 0, 0, 0, 0, 0, '', '三体');
    assert.match(parser.replyForTarget(target), /三体/);
    assert.ok(parser.AGENT_HELP_TEXT.length > 0);
    assert.ok(parser.AGENT_OPENING_TEXT.length > 0);
  });
});
