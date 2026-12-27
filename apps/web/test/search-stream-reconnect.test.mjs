import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";
import { appTranslator } from "../lib/i18n/translate.ts";

class HttpError extends Error {
  constructor(message, status, details) {
    super(message);
    this.status = status;
    this.details = details;
  }
}

function loadSearchApi(fetchImpl) {
  const imports = {
    "@/lib/i18n/translate": { appTranslator: () => appTranslator("zh-Hans") },
    "@/lib/http": {
      HttpError,
      request: async () => {
        throw new Error("unexpected request()");
      },
      unwrap: async (p) => p,
      resolveRequestUrl: (path) => "http://127.0.0.1/api/v1" + path,
      redirectToLoginOn401: () => {},
      withUiLocale: (headers) => new Headers(headers),
    },
  };
  const source = readFileSync(new URL("../lib/api/search.ts", import.meta.url), "utf8");
  const exports = {};
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;

  // 立刻触发重连定时器，避免单元测试白等退避秒数；仍保留 cancel 语义验证 AbortSignal
  const fastSetTimeout = (fn) => {
    const id = setTimeout(fn, 0);
    return id;
  };

  vm.runInNewContext(compiled, {
    exports,
    require: (key) => imports[key] ?? {},
    URL,
    URLSearchParams,
    Headers,
    Response,
    TextDecoder,
    DOMException,
    setTimeout: fastSetTimeout,
    clearTimeout,
    fetch: fetchImpl,
  });
  return exports;
}

function sseResponse(steps) {
  const encoder = new TextEncoder();
  let index = 0;
  const stream = new ReadableStream({
    pull(controller) {
      if (index >= steps.length) {
        controller.close();
        return;
      }
      const step = steps[index++];
      if (step instanceof Error) {
        controller.error(step);
        return;
      }
      controller.enqueue(encoder.encode(step));
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

function frame(id, event, data) {
  return `id: ${id}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

test("streamSearchTorrents 在读流抛 Load failed 后带 Last-Event-ID 续传、去掉 fresh 并忽略心跳与重复事件", async () => {
  const requests = [];
  const { streamSearchTorrents } = loadSearchApi(async (url, init) => {
    const headers = new Headers(init?.headers);
    requests.push({ url: String(url), lastEventId: headers.get("Last-Event-ID") });

    if (requests.length === 1) {
      return sseResponse([
        frame(1, "start", { keyword: "向野的我们", label: null, categories: [], page: 1, sites: [] }),
        ": heartbeat\n\n",
        frame(2, "site_result", { site_id: "mteam", site_name: "M-Team", count: 0, elapsed_ms: 100, items: [] }),
        new TypeError("Load failed"),
      ]);
    }
    return sseResponse([
      // 模拟服务端或代理重复推了一条旧 id，客户端应按 id 去重
      frame(2, "site_result", { site_id: "mteam", site_name: "M-Team", count: 0, elapsed_ms: 100, items: [] }),
      ": heartbeat\n\n",
      frame(3, "site_result", { site_id: "keepfrds", site_name: "朋友", count: 1, elapsed_ms: 42000, items: [] }),
      frame(4, "done", { total: 1, elapsed_ms: 42000, sites: [] }),
    ]);
  });

  const received = [];
  await streamSearchTorrents({ keyword: "向野的我们", fresh: true }, (event) => received.push(event));

  assert.equal(requests.length, 2);
  assert.match(requests[0].url, /fresh=true/);
  assert.equal(requests[0].lastEventId, null);
  assert.doesNotMatch(requests[1].url, /fresh=true/);
  assert.equal(requests[1].lastEventId, "2");
  assert.deepEqual(
    received.map((e) => (e.type === "site_result" ? `${e.type}:${e.data.site_id}` : e.type)),
    ["start", "site_result:mteam", "site_result:keepfrds", "done"],
  );
});

test("streamSearchTorrents 在未收到 done 的提前断流后自动续传直至完成", async () => {
  const requests = [];
  const { streamSearchTorrents } = loadSearchApi(async (url, init) => {
    const headers = new Headers(init?.headers);
    requests.push({ url: String(url), lastEventId: headers.get("Last-Event-ID") });
    if (requests.length === 1) {
      return sseResponse([
        frame(1, "start", { keyword: "沙丘", label: null, categories: [], page: 1, sites: [] }),
      ]);
    }
    return sseResponse([frame(2, "done", { total: 0, elapsed_ms: 500, sites: [] })]);
  });

  const received = [];
  await streamSearchTorrents({ keyword: "沙丘" }, (event) => received.push(event));

  assert.equal(requests.length, 2);
  assert.equal(requests[1].lastEventId, "1");
  assert.deepEqual(received.map((e) => e.type), ["start", "done"]);
});

test("streamSearchTorrents 遇到 HTTP 错误不重试，直接抛出 HttpError", async () => {
  let calls = 0;
  const { streamSearchTorrents } = loadSearchApi(async () => {
    calls += 1;
    return new Response(JSON.stringify({ message: "站点不可用" }), {
      status: 500,
      headers: { "Content-Type": "application/json" },
    });
  });

  await assert.rejects(
    streamSearchTorrents({ keyword: "沙丘" }, () => {}),
    (err) => err instanceof HttpError && err.status === 500 && err.message === "站点不可用",
  );
  assert.equal(calls, 1);
});

test("streamSearchTorrents 遇到 AbortController 取消时立即停止、不再重连", async () => {
  const controller = new AbortController();
  let calls = 0;
  const { streamSearchTorrents } = loadSearchApi(async () => {
    calls += 1;
    controller.abort();
    throw new DOMException("Aborted", "AbortError");
  });

  await assert.rejects(
    streamSearchTorrents({ keyword: "沙丘" }, () => {}, { signal: controller.signal }),
    (err) => err.name === "AbortError",
  );
  assert.equal(calls, 1);
});

test("streamSearchTorrents 持续网络失败达到重连上限后上报原错，不无限死循环", async () => {
  let calls = 0;
  const { streamSearchTorrents } = loadSearchApi(async () => {
    calls += 1;
    throw new TypeError("Load failed");
  });

  await assert.rejects(
    streamSearchTorrents({ keyword: "沙丘" }, () => {}),
    (err) => err instanceof TypeError && err.message === "Load failed",
  );
  assert.equal(calls, 6); // 首次 + 5 次退避重连
});
