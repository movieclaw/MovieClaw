// Host regressions for AgentExtAbility (端侧 A2A Server 胶水层): A2A method → ContinuationTarget →
// wantAgent 拉起 EntryAbility，以及任务状态/产物与回执文本。用桩替换系统 Kit，不需要真机/小艺。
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

function extractBalancedBlock(src, prefix) {
  const start = src.indexOf(prefix);
  assert.ok(start >= 0, `Could not find "${prefix}"`);
  let depth = 0;
  let i = src.indexOf('{', start);
  assert.ok(i >= 0, `Could not find opening brace for "${prefix}"`);
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') {
      depth--;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error(`Unbalanced braces for "${prefix}"`);
}

function transpile(sourceText, fileName, reqImpl) {
  const js = ts.transpileModule(sourceText, {
    fileName,
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 },
  }).outputText;
  const mod = { exports: {} };
  new Function('require', 'module', 'exports', js)(reqImpl, mod, mod.exports);
  return mod.exports;
}

function loadBridge() {
  const fileName = path.join(ETS_ROOT, 'common', 'ContinuationBridge.ets');
  const source = fs.readFileSync(fileName, 'utf8');
  const encodeBody = extractBalancedBlock(source, 'export function encodeContinueParams');
  const js = ts.transpileModule(
    `${encodeBody}\nmodule.exports.encodeContinueParams = encodeContinueParams;\n`,
    { fileName: fileName + '.encode.ts', compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 } },
  ).outputText;
  const mod = { exports: {} };
  new Function('module', 'exports', js)(mod, mod.exports);
  return { ContinuationTarget, encodeContinueParams: mod.exports.encodeContinueParams };
}

function loadAbilityHarness() {
  const bridge = loadBridge();
  const serverState = {
    onData: null, started: false, stopped: false, statuses: [], artifacts: [],
    onMessageData: null, sender: null, card: null,
  };
  const triggerLog = [];
  const kit = {
    AgentExtensionAbility: class {
      constructor() {
        this.context = {
          agentCard: { agentId: 'movieclaw_mediabutler' },
          extensionAbilityInfo: { bundleName: 'io.movieclaw.HUAWEI' },
        };
      }
    },
    common: {},
    WantAgent: class {},
    Want: class {},
    wantAgent: {
      OperationType: { START_ABILITY: 2 },
      WantAgentFlags: { UPDATE_PRESENT_FLAG: 1 },
      getWantAgent: async (info) => {
        triggerLog.push({ info });
        return { wa: true };
      },
      trigger: (agent, trigger) => {
        triggerLog.push({ agent, trigger });
      },
    },
  };
  const a2aKit = {
    createA2AServer: (card, onData, want) => {
      serverState.card = card;
      serverState.onData = onData;
      serverState.want = want;
      return {
        start: () => { serverState.started = true; },
        stop: () => { serverState.stopped = true; },
        onMessage: (data, sender) => { serverState.onMessageData = data; serverState.sender = sender; },
        updateStatus: (taskId, status) => { serverState.statuses.push({ taskId, status }); },
        addArtifact: (taskId, param) => { serverState.artifacts.push({ taskId, param }); },
      };
    },
    Role: { AGENT: 2 },
    TaskState: { SUBMITTED: 0, WORKING: 1, INPUT_REQUIRED: 2, COMPLETED: 3, CANCELED: 4, FAILED: 5 },
  };
  const deps = {
    '@kit.AbilityKit': kit,
    '@kit.AgentFrameworkKit': a2aKit,
    '@kit.PerformanceAnalysisKit': { hilog: { info() {}, warn() {}, error() {} } },
    '../common/ContinuationBridge': bridge,
  };

  const parserFile = path.join(ETS_ROOT, 'agentextability', 'AgentIntentParser.ets');
  const parser = transpile(fs.readFileSync(parserFile, 'utf8'), parserFile, (name) => {
    if (Object.hasOwn(deps, name)) return deps[name];
    throw new Error(`Unexpected import "${name}" in parser`);
  });
  deps['./AgentIntentParser'] = parser;

  const abilityFile = path.join(ETS_ROOT, 'agentextability', 'AgentExtAbility.ets');
  const abilityMod = transpile(fs.readFileSync(abilityFile, 'utf8'), abilityFile, (name) => {
    if (Object.hasOwn(deps, name)) return deps[name];
    throw new Error(`Unexpected import "${name}" in AgentExtAbility`);
  });
  const Ability = abilityMod.default;
  return { Ability, serverState, triggerLog, parser };
}

function makeContext(taskId, input) {
  return {
    getTaskId: () => taskId,
    getUserInput: () => input,
    getMessage: () => undefined,
  };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 10));

describe('AgentExtAbility', () => {
  test('lifecycle wires A2A server and proxies onData responses', () => {
    const h = loadAbilityHarness();
    const ability = new h.Ability();
    ability.onCreate({});
    assert.ok(h.serverState.onData, 'createA2AServer should receive a callback');
    ability.onConnect({}, { sendData() {}, authorize() {} });
    assert.equal(h.serverState.started, true);

    const sent = [];
    ability.onData({ sendData: (d) => sent.push(d) }, '{"method":"SendMessage"}');
    assert.equal(h.serverState.onMessageData, '{"method":"SendMessage"}');
    h.serverState.sender('{"ok":true}');
    assert.deepEqual(sent, ['{"ok":true}']);

    ability.onDisconnect({}, {});
    assert.equal(h.serverState.stopped, true);
    ability.onDestroy();
  });

  test('Execute 继续播放 opens EntryAbility with continuation params', async () => {
    const h = loadAbilityHarness();
    const ability = new h.Ability();
    ability.onCreate({});
    h.serverState.onData('Execute', makeContext('task-1', '继续播放'));
    await flush();

    assert.equal(h.triggerLog.length, 2, 'getWantAgent + trigger');
    const info = h.triggerLog[0].info;
    assert.equal(info.actionType, 2);
    assert.equal(info.wants[0].bundleName, 'io.movieclaw.HUAWEI');
    assert.equal(info.wants[0].abilityName, 'EntryAbility');
    assert.equal(info.wants[0].parameters.mcContinueKind, 'continue_latest');
    assert.equal(h.triggerLog[1].trigger.want.parameters.mcContinueKind, 'continue_latest');

    const states = h.serverState.statuses.map((s) => s.status.state);
    assert.deepEqual(states, [1, 3], 'WORKING then COMPLETED');
    assert.equal(h.serverState.artifacts.length, 1);
    assert.match(h.serverState.artifacts[0].param.parts[0].text, /继续播放/);
    assert.equal(h.serverState.statuses[1].taskId, 'task-1');
  });

  test('Execute play/search carry title or query in params', async () => {
    const h = loadAbilityHarness();
    const ability = new h.Ability();
    ability.onCreate({});
    h.serverState.onData('Execute', makeContext('task-2', '用 MovieClaw 播放《流浪地球》'));
    await flush();
    let params = h.triggerLog[1].trigger.want.parameters;
    assert.equal(params.mcContinueKind, 'play_by_title');
    assert.equal(params.mcTitle, '流浪地球');

    h.triggerLog.length = 0;
    h.serverState.onData('Execute', makeContext('task-3', '在 MovieClaw 里搜三体'));
    await flush();
    params = h.triggerLog[1].trigger.want.parameters;
    assert.equal(params.mcContinueKind, 'search');
    assert.equal(params.mcQuery, '三体');
  });

  test('Execute unknown utterance returns help without launching', async () => {
    const h = loadAbilityHarness();
    const ability = new h.Ability();
    ability.onCreate({});
    h.serverState.onData('Execute', makeContext('task-4', '今天天气怎么样'));
    await flush();
    assert.equal(h.triggerLog.length, 0);
    assert.equal(h.serverState.artifacts[0].param.parts[0].text, h.parser.AGENT_HELP_TEXT);
  });

  test('GetOpening / PerceptionSuggest / Cancel produce terminal statuses', () => {
    const h = loadAbilityHarness();
    const ability = new h.Ability();
    ability.onCreate({});
    h.serverState.onData('GetOpening', makeContext('task-5', ''));
    h.serverState.onData('PerceptionSuggest', makeContext('task-6', ''));
    h.serverState.onData('Cancel', makeContext('task-7', ''));
    const byTask = new Map(h.serverState.statuses.map((s) => [s.taskId, s.status]));
    assert.equal(byTask.get('task-5').state, 3);
    assert.equal(byTask.get('task-5').message.parts[0].text, h.parser.AGENT_OPENING_TEXT);
    assert.equal(byTask.get('task-6').state, 3);
    assert.equal(byTask.get('task-7').state, 4);
  });
});
