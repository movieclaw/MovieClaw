import { AgentExtensionAbility, common, wantAgent, Want, WantAgent } from '@kit.AbilityKit';
import {
  createA2AServer,
  Message,
  OnDataCallback,
  RequestContext,
  Role,
  Server,
  TaskArtifactParam,
  TaskState
} from '@kit.AgentFrameworkKit';
import { hilog } from '@kit.PerformanceAnalysisKit';
import { ContinuationTarget, encodeContinueParams } from '../common/ContinuationBridge';
import {
  AGENT_HELP_TEXT,
  AGENT_OPENING_TEXT,
  parseAgentUtterance,
  replyForTarget
} from './AgentIntentParser';

const DOMAIN = 0x0000;
const TAG = 'MovieClawAgent';

/**
 * 端侧 A2A 智能体（小艺 ↔ MovieClaw）：
 * AgentCard 在 resources/base/profile/agent_config.json；系统智能体经 AgentExtensionAbility
 * 本地 IPC 调用，不依赖云端固定域名，天然使用本机登录的实例与账号。
 *
 * 当前能力 = 路由落地（与意图框架共用 ContinuationBridge 落点）：
 * 继续播放 / 播放指定影片 / 搜索 / 订阅列表 / 订阅确认 / 订阅详情。
 */
export default class AgentExtAbility extends AgentExtensionAbility {
  private server: Server | null = null;

  onCreate(want: Want): void {
    hilog.info(DOMAIN, TAG, 'A2A onCreate agentId=%{public}s', this.context.agentCard.agentId);
    try {
      const callback: OnDataCallback = (method: string, context: RequestContext): void => {
        this.handleAgentData(method, context);
      };
      this.server = createA2AServer(this.context.agentCard, callback, want);
    } catch (error) {
      this.server = null;
      hilog.error(DOMAIN, TAG, 'createA2AServer failed: %{public}s', `${error}`);
    }
  }

  onConnect(want: Want, proxy: common.AgentHostProxy): void {
    hilog.info(DOMAIN, TAG, 'A2A onConnect');
    const server: Server | null = this.server;
    if (server !== null) {
      server.start();
    }
  }

  onData(proxy: common.AgentHostProxy, data: string): void {
    hilog.info(DOMAIN, TAG, 'A2A onData len=%{public}d', data.length);
    const server: Server | null = this.server;
    if (server === null) {
      return;
    }
    try {
      server.onMessage(data, (response: string): void => {
        try {
          proxy.sendData(response);
        } catch (error) {
          hilog.error(DOMAIN, TAG, 'A2A sendData failed: %{public}s', `${error}`);
        }
      });
    } catch (error) {
      hilog.error(DOMAIN, TAG, 'A2A onMessage failed: %{public}s', `${error}`);
    }
  }

  onDisconnect(want: Want, proxy: common.AgentHostProxy): void {
    hilog.info(DOMAIN, TAG, 'A2A onDisconnect');
    const server: Server | null = this.server;
    if (server !== null) {
      try {
        server.stop();
      } catch (error) {
        hilog.warn(DOMAIN, TAG, 'A2A stop failed: %{public}s', `${error}`);
      }
    }
  }

  onDestroy(): void {
    hilog.info(DOMAIN, TAG, 'A2A onDestroy');
    const server: Server | null = this.server;
    this.server = null;
    if (server !== null) {
      try {
        server.stop();
      } catch (error) {
        hilog.warn(DOMAIN, TAG, 'A2A stop failed: %{public}s', `${error}`);
      }
    }
  }

  private handleAgentData(method: string, context: RequestContext): void {
    const taskId: string = context.getTaskId() ?? '';
    hilog.info(DOMAIN, TAG, 'A2A method=%{public}s task=%{public}s', method, taskId);
    if (method === 'Execute') {
      const input: string = this.readUserInput(context);
      hilog.info(DOMAIN, TAG, 'A2A input=%{public}s', input);
      this.executeTask(taskId, input).catch((error: Object): void => {
        hilog.error(DOMAIN, TAG, 'A2A execute failed: %{public}s', `${error}`);
      });
      return;
    }
    if (method === 'GetOpening') {
      this.finishTask(taskId, TaskState.COMPLETED, AGENT_OPENING_TEXT);
      return;
    }
    if (method === 'PerceptionSuggest') {
      // 小艺初始化时取感知建议 chips；v1 不提供固定建议词，直接空完成
      this.finishTask(taskId, TaskState.COMPLETED, '');
      return;
    }
    if (method === 'Cancel') {
      this.finishTask(taskId, TaskState.CANCELED, '已取消');
      return;
    }
  }

  private async executeTask(taskId: string, input: string): Promise<void> {
    const target: ContinuationTarget | null = parseAgentUtterance(input);
    if (target === null) {
      this.finishTask(taskId, TaskState.COMPLETED, AGENT_HELP_TEXT);
      return;
    }
    try {
      await this.startEntry(target);
      this.finishTask(taskId, TaskState.COMPLETED, replyForTarget(target));
    } catch (error) {
      hilog.error(DOMAIN, TAG, 'A2A startEntry failed: %{public}s', `${error}`);
      this.finishTask(taskId, TaskState.COMPLETED, '没能打开 MovieClaw，请确认设备已解锁后重试。');
    }
  }

  /** 拉起 EntryAbility 并带上 ContinuationBridge 落点参数（冷启动 onCreate / 热启动 onNewWant 都会接住） */
  private async startEntry(target: ContinuationTarget): Promise<void> {
    const params: Record<string, Object> = {};
    encodeContinueParams(target, params);
    const want: Want = {
      bundleName: this.context.extensionAbilityInfo.bundleName,
      abilityName: 'EntryAbility',
      parameters: params
    };
    const info: wantAgent.WantAgentInfo = {
      wants: [want],
      actionType: wantAgent.OperationType.START_ABILITY,
      requestCode: 0,
      wantAgentFlags: [wantAgent.WantAgentFlags.UPDATE_PRESENT_FLAG]
    };
    const agent: WantAgent = await wantAgent.getWantAgent(info);
    const trigger: wantAgent.TriggerInfo = { code: 0, want: want };
    wantAgent.trigger(agent, trigger);
  }

  private readUserInput(context: RequestContext): string {
    try {
      const input: string = context.getUserInput();
      if (input !== undefined && input !== null && input.trim().length > 0) {
        return input.trim();
      }
    } catch (error) {
      hilog.warn(DOMAIN, TAG, 'getUserInput failed: %{public}s', `${error}`);
    }
    const message: Message | undefined = context.getMessage();
    if (message === undefined || message === null) {
      return '';
    }
    const texts: string[] = [];
    for (const part of message.parts) {
      if (typeof part.text === 'string' && part.text.length > 0) {
        texts.push(part.text);
      }
    }
    return texts.join(' ').trim();
  }

  private finishTask(taskId: string, state: TaskState, reply: string): void {
    const server: Server | null = this.server;
    if (server === null || taskId.length === 0) {
      return;
    }
    const stamp: string = `${Date.now()}`;
    try {
      if (state === TaskState.COMPLETED && reply.length > 0) {
        const working: Message = {
          messageId: `mc-working-${stamp}`,
          role: Role.AGENT,
          parts: [{ mediaType: 'text/plain', text: '正在处理…' }]
        };
        server.updateStatus(taskId, { state: TaskState.WORKING, message: working });
        const artifact: TaskArtifactParam = {
          artifactId: `mc-artifact-${stamp}`,
          name: 'movieclaw-result',
          parts: [{ mediaType: 'text/plain', text: reply }]
        };
        server.addArtifact(taskId, artifact);
      }
      const done: Message = {
        messageId: `mc-done-${stamp}`,
        role: Role.AGENT,
        parts: [{ mediaType: 'text/plain', text: reply.length > 0 ? reply : '完成' }]
      };
      server.updateStatus(taskId, { state: state, message: done });
    } catch (error) {
      hilog.error(DOMAIN, TAG, 'A2A finishTask failed: %{public}s', `${error}`);
    }
  }
}
