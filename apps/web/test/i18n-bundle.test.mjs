import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { relative } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import ts from "typescript";

/**
 * 网页按语言下载文字（lib/i18n/messages.client.ts），由此有两条规矩。违反了类型检查、单元测试和
 * 服务端渲染都看不出来（那边四种语言都在），只有浏览器里会出事，所以在这里拦。
 */

const root = fileURLToPath(new URL("..", import.meta.url));
const config = ts.getParsedCommandLineOfConfigFile(`${root}tsconfig.json`, { noEmit: true }, {
  ...ts.sys,
  onUnRecoverableConfigFileDiagnostic: (d) => assert.fail(ts.flattenDiagnosticMessageText(d.messageText, "\n")),
});
const program = ts.createProgram(config.fileNames, config.options);
const checker = program.getTypeChecker();
const sources = program.getSourceFiles().filter((f) => !f.isDeclarationFile && !f.fileName.includes("node_modules"));
const where = (node) => {
  const file = node.getSourceFile();
  return `${relative(root, file.fileName)}:${file.getLineAndCharacterOfPosition(node.getStart()).line + 1}`;
};

const hasBody = (node) => ts.isFunctionLike(node) && Boolean(node.body);
const callee = (call) => {
  const name = ts.isPropertyAccessExpression(call.expression) ? call.expression.name : call.expression;
  const symbol = checker.getSymbolAtLocation(name);
  return symbol && symbol.flags & ts.SymbolFlags.Alias ? checker.getAliasedSymbol(symbol) : symbol;
};
/** 这个符号对应的函数体：函数声明、赋给变量的函数，以及 useCallback(fn) 这类包了一层的。 */
function bodyOf(symbol) {
  for (const declaration of symbol.declarations ?? []) {
    if (hasBody(declaration)) return declaration;
    let value = ts.isVariableDeclaration(declaration) ? declaration.initializer : undefined;
    while (value && (ts.isAsExpression(value) || ts.isParenthesizedExpression(value))) value = value.expression;
    if (value && hasBody(value)) return value;
    if (value && ts.isCallExpression(value)) return value.arguments.find(hasBody);
  }
  return undefined;
}
/** 函数 → 它执行时调用的函数。写在里面但没当参数传出去的函数不算，要等有人调用才执行。 */
const calls = new Map();
function collectCalls(symbol) {
  const targets = calls.get(symbol) ?? new Set();
  if (calls.has(symbol)) return targets;
  calls.set(symbol, targets);
  const body = bodyOf(symbol);
  const visit = (node) => {
    if (node !== body && hasBody(node) && !ts.isCallExpression(node.parent)) return;
    if (ts.isCallExpression(node) || ts.isNewExpression(node)) targets.add(callee(node));
    ts.forEachChild(node, visit);
  };
  if (body) visit(body);
  return targets;
}
/** 调用它会不会（直接或间接）取翻译文字 */
function readsMessages(symbol) {
  const seen = new Set([undefined]);
  const queue = [symbol];
  while (queue.length) {
    const next = queue.pop();
    if (seen.has(next)) continue;
    if (next.name === "appTranslator" || next.name === "messagesFor") return true;
    seen.add(next);
    queue.push(...collectCalls(next));
  }
  return false;
}

/** 写下来就立刻执行的函数：列表遍历的回调（`KINDS.map((kind) => …)`）与当场调用的函数。 */
function runsAtOnce(fn) {
  const { parent } = fn;
  if (ts.isParenthesizedExpression(parent)) return ts.isCallExpression(parent.parent) && parent.parent.expression === parent;
  return ts.isCallExpression(parent) && ts.isPropertyAccessExpression(parent.expression)
    && /^(map|flatMap|forEach|filter|find|some|every|reduce|sort|toSorted|from)$/.test(parent.expression.name.text);
}

test("模块加载时不取翻译文字：那时当前语言的文字还没下载完，整页会打不开", () => {
  assert.ok(sources.length > 300, `只找到 ${sources.length} 个源文件`);
  const offenders = [];
  const visit = (node) => {
    if (hasBody(node) && !runsAtOnce(node)) return; // 函数体要等有人调用才执行
    if ((ts.isCallExpression(node) || ts.isNewExpression(node)) && readsMessages(callee(node))) offenders.push(`${where(node)} ${node.getText().slice(0, 60)}`);
    ts.forEachChild(node, visit);
  };
  sources.forEach(visit);
  assert.deepEqual(offenders, []);
});

test("浏览器端代码只经 #i18n-messages 取文字：直接引用会把四种语言全打进每个页面", () => {
  const allowed = new Set(["lib/i18n/messages.ts", "lib/i18n/messages.client.ts", "lib/i18n/request.ts"]);
  const offenders = [];
  for (const file of sources) {
    const path = relative(root, file.fileName);
    if (allowed.has(path) || path.startsWith("typechecks/")) continue;
    for (const { text } of file.imports ?? []) {
      if (/(^|\/)(messages|messages\.client)(\.ts)?$|\/catalogs\/|\/messages\/.*\.json$/.test(text)) offenders.push(`${path} ← ${text}`);
    }
  }
  assert.deepEqual(offenders, []);
});

test("浏览器里用没下载的语言取文字，不带偏正在用的语言的复数规则", () => {
  const script = `
    import { loadMessages } from "#i18n-messages";
    import { appTranslator } from "./lib/i18n/translate.ts";
    await loadMessages("en");
    console.log(JSON.stringify(["zh-Hans", "en"].map((locale) => appTranslator(locale)("library.status.titleCount", { count: 1 }))));`;
  const output = execFileSync(process.execPath, ["--conditions=browser", "--input-type=module", "-e", script], { cwd: root, encoding: "utf8" });
  assert.equal(JSON.parse(output)[1], "1 title");
});
