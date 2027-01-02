"use client";

import { useLocale } from "next-intl";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { ACTIVE_JOB_STATUSES, listJobs, type JobView } from "@/lib/api/jobs";
import { selectLatestResourceJob } from "@/lib/job-attention";
import { resolveRequestUrl } from "@/lib/http";
import { useSession } from "@/lib/session";

interface JobsContextValue {
  jobs: JobView[];
  activeJobs: JobView[];
  refresh: () => void;
  upsert: (job: JobView) => void;
  latestFor: (resourceType: string, resourceId: string | number, jobType?: string) => JobView | null;
}

const JobsContext = createContext<JobsContextValue | null>(null);
/** 事件流不通时靠它更新 */
const FALLBACK_POLL_MS = 15_000;
/** 快照最多等事件流这么久 */
const STREAM_READY_WAIT_MS = 1_000;

/**
 * 全站唯一后台任务数据源：首次进页面取快照，之后 SSE 即时刷新；反代不支持
 * 流式传输或网络断开时，用低频轮询兜底。任一入口（Web、CLI、Agent、调度器）
 * 创建的任务都会进入这里，业务组件不再各自猜测何时开始轮询。
 */
export function JobsProvider({ children }: { children: React.ReactNode }) {
  const locale = useLocale();
  const { session } = useSession();
  const enabled = session.role !== "member";
  const [jobs, setJobs] = useState<JobView[]>([]);
  const requestSeq = useRef(0);
  const refreshInFlight = useRef(false);
  const refreshQueued = useRef(false);
  const upsert = useCallback((job: JobView) => {
    setJobs((current) =>
      [job, ...current.filter((item) => item.id !== job.id)].toSorted(
        (left, right) => Date.parse(right.updated_at) - Date.parse(left.updated_at),
      ),
    );
  }, []);
  const refresh = useCallback(() => {
    refreshQueued.current = true;
    if (refreshInFlight.current) return;
    refreshInFlight.current = true;
    void (async () => {
      try {
        // SSE 可能在一个翻译批次内连续推送多条进度。串行排空并把期间的
        // 多次通知合为至多一次补充请求，避免前端制造重叠查询风暴。
        while (refreshQueued.current) {
          refreshQueued.current = false;
          const seq = ++requestSeq.current;
          try {
            // 活跃任务与最近历史并行取：即使近期记录很多，运行较久的旧任务
            // 也不会被新完成记录挤出全局状态。
            const [active, recent] = await Promise.all([
              listJobs({ activeOnly: true, limit: 200 }),
              listJobs({ limit: 50 }),
            ]);
            if (seq !== requestSeq.current) continue;
            const merged = new Map([...recent, ...active].map((job) => [job.id, job]));
            setJobs(
              [...merged.values()].sort(
                (left, right) => Date.parse(right.updated_at) - Date.parse(left.updated_at),
              ),
            );
          } catch {
            // 瞬时断线保留最近快照；SSE 重连或下一轮轮询会自动校准。
          }
        }
      } finally {
        refreshInFlight.current = false;
      }
    })();
  }, []);

  useEffect(() => {
    if (!enabled) {
      setJobs([]);
      return;
    }
    let source: EventSource | null = null;
    // 事件确实送到过才算通：反代可能攒着不发，光连上不算
    let streaming = false;
    let refreshTimer: number | null = null;
    const scheduleRefresh = (delayMs: number) => {
      refreshTimer ??= window.setTimeout(() => {
        refreshTimer = null;
        refresh();
      }, delayMs);
    };
    const cancelRefresh = () => {
      if (refreshTimer !== null) window.clearTimeout(refreshTimer);
      refreshTimer = null;
    };
    const connect = () => {
      // 快照等事件流就绪再取：服务端先立好游标，两者之间没有空档，不必前后各取一遍。
      // 一秒还没就绪（反代攒流、WebView 没有 EventSource）就先取，就绪后再校准
      scheduleRefresh(STREAM_READY_WAIT_MS);
      try {
        source = new EventSource(resolveRequestUrl("/jobs/stream"), { withCredentials: true });
        source.addEventListener("ready", () => {
          streaming = true;
          cancelRefresh();
          refresh();
        });
        source.addEventListener("job", () => {
          streaming = true;
          // 服务端一次读取可能连续推送多个事件，合为一次快照校准。
          scheduleRefresh(120);
        });
        source.addEventListener("error", () => { streaming = false; });
      } catch {
        // 部分 WebView 没有 EventSource，低频轮询仍能提供完整能力。
      }
    };
    const disconnect = () => {
      cancelRefresh();
      source?.close();
      source = null;
      streaming = false;
    };
    // 看不见的页面不留连接：浏览器对同一地址最多开六条，后台标签页和离开后留在往返缓存里的
    // 旧页面各挂一条的话，开到第六个就一个请求也发不出去。回到眼前再接上，并补一份快照
    const onVisibilityChange = () => {
      disconnect();
      if (!document.hidden) connect();
    };
    onVisibilityChange();
    document.addEventListener("visibilitychange", onVisibilityChange);
    let ticks = 0;
    const poll = window.setInterval(() => {
      ticks += 1;
      // 事件流通着时四次里只取一次：只为兜住看着还连着、其实已断的连接（如睡眠唤醒后）
      if (!document.hidden && (!streaming || ticks % 4 === 0)) refresh();
    }, FALLBACK_POLL_MS);
    return () => {
      requestSeq.current += 1;
      refreshQueued.current = false;
      disconnect();
      window.clearInterval(poll);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [enabled, refresh, locale]);

  const activeJobs = useMemo(
    () => jobs.filter((job) => ACTIVE_JOB_STATUSES.has(job.status)),
    [jobs],
  );
  const latestFor = useCallback(
    (resourceType: string, resourceId: string | number, jobType?: string) =>
      selectLatestResourceJob(jobs, resourceType, resourceId, jobType),
    [jobs],
  );
  const value = useMemo(
    () => ({ jobs, activeJobs, refresh, upsert, latestFor }),
    [jobs, activeJobs, refresh, upsert, latestFor],
  );
  return <JobsContext.Provider value={value}>{children}</JobsContext.Provider>;
}

export function useJobs(): JobsContextValue {
  const value = useContext(JobsContext);
  if (!value) throw new Error("useJobs 必须在 JobsProvider 内使用");
  return value;
}
