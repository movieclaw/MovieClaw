import { ContinuationTarget } from '../common/ContinuationBridge';

const QUOTE_PATTERNS: RegExp[] = [/《([^《》]+)》/, /「([^「」]+)」/, /“([^“”]+)”/, /"([^"]+)"/];

const LEADING_FILLERS: string[] = [
  '用movieclaw', '用MovieClaw', '用电影爪', '在movieclaw里', '在MovieClaw里', '在movieclaw',
  '帮我', '请', '我想', '我要', '给我', '一下', '看看', '播放', '放一下', '放', '看',
  '订阅', '搜索', '搜一下', '搜', '查询', '查一下', '查', '打开', '的'
];

const TRAILING_FILLERS: string[] = ['吧', '啊', '呢', '好吗', '可以吗', '行吗', '谢谢'];

const PROGRESS_QUESTION_WORDS: string[] = [
  '更到第几集了', '更到第几集', '更到几集了', '更到几集', '更新到第几集了', '更新到第几集',
  '更新到哪集了', '更新到哪集', '更新到几集', '更新到第', '更新到', '更到', '更新了', '几集了', '几集'
];

function stripWords(raw: string, words: string[]): string {
  let text: string = raw;
  for (const word of words) {
    while (word.length > 0 && text.includes(word)) {
      text = text.replace(word, '').trim();
    }
  }
  return text;
}

function extractQuoted(raw: string): string {
  for (const pattern of QUOTE_PATTERNS) {
    const matched: RegExpMatchArray | null = raw.match(pattern);
    if (matched !== null && matched.length > 1) {
      const title: string = matched[1].trim();
      if (title.length > 0) {
        return title;
      }
    }
  }
  return '';
}

function stripFillers(raw: string): string {
  let text: string = raw.replace(/[，。！？、,.!?\s]/g, '').trim();
  let changed: boolean = true;
  while (changed && text.length > 0) {
    changed = false;
    for (const filler of LEADING_FILLERS) {
      if (text.length >= filler.length && text.substring(0, filler.length).toLowerCase() === filler.toLowerCase()) {
        text = text.substring(filler.length).trim();
        changed = true;
      }
    }
  }
  let tailChanged: boolean = true;
  while (tailChanged && text.length > 0) {
    tailChanged = false;
    for (const filler of TRAILING_FILLERS) {
      if (text.length > filler.length && text.endsWith(filler)) {
        text = text.substring(0, text.length - filler.length).trim();
        tailChanged = true;
      }
    }
  }
  return text;
}

/**
 * 纯函数：把小艺端侧 A2A 发来的自然语言请求翻译成统一路由中转载荷 `ContinuationTarget`。
 * 与 `XiaoyiIntentModel.intentToContinuationTarget` 产物同构，复用 MainTabsPage 的落点消费。
 */
export function parseAgentUtterance(input: string): ContinuationTarget | null {
  const raw: string = input.trim();
  if (raw.length === 0) {
    return null;
  }
  const compact: string = raw.replace(/[，。！？、,.!?\s]/g, '');
  const quoted: string = extractQuoted(raw);
  if (compact.includes('继续播放') || compact.includes('继续观看') || compact.includes('继续看')
    || compact.includes('接着播放') || compact.includes('接着看') || compact.includes('续播')) {
    return new ContinuationTarget('continue_latest');
  }
  const asksProgress: boolean = compact.includes('更到') || compact.includes('几集')
    || compact.includes('更新到') || compact.includes('更新了');
  if (compact.includes('订阅')) {
    const wantsList: boolean = compact.includes('列表') || compact.includes('我的订阅')
      || compact.includes('全部订阅') || compact.includes('订阅墙') || compact.includes('有哪些订阅');
    if (wantsList) {
      return new ContinuationTarget('open_subscriptions');
    }
    const wantsDetail: boolean = asksProgress || compact.includes('详情')
      || compact.includes('进度') || compact.includes('更新');
    let title: string = quoted.length > 0 ? quoted : stripFillers(raw);
    if (wantsDetail && quoted.length === 0) {
      title = stripWords(title, PROGRESS_QUESTION_WORDS);
    }
    if (title.length === 0) {
      return new ContinuationTarget('open_subscriptions');
    }
    if (wantsDetail) {
      return new ContinuationTarget('open_subscription_by_title', '', 0, 0, 0, 0, 0, 0, 0, '', title);
    }
    return new ContinuationTarget('subscribe_voice', '', 0, 0, 0, 0, 0, 0, 0, '', title);
  }
  if (asksProgress) {
    const title: string = quoted.length > 0 ? quoted : stripWords(stripFillers(raw), PROGRESS_QUESTION_WORDS);
    if (title.length > 0) {
      return new ContinuationTarget('open_subscription_by_title', '', 0, 0, 0, 0, 0, 0, 0, '', title);
    }
  }
  if (compact.includes('搜索') || compact.includes('搜')) {
    const keyword: string = quoted.length > 0 ? quoted : stripFillers(raw);
    if (keyword.length > 0) {
      return new ContinuationTarget('search', '', 0, 0, 0, 0, 0, 0, 0, keyword);
    }
  }
  if (compact.includes('播放') || compact.includes('放一下') || compact.includes('想看')
    || compact.includes('看') || compact.includes('打开')) {
    const title: string = quoted.length > 0 ? quoted : stripFillers(raw);
    if (title.length > 0) {
      return new ContinuationTarget('play_by_title', '', 0, 0, 0, 0, 0, 0, 0, title, title);
    }
  }
  return null;
}

/** 给用户（小艺）的一句话回执，说明刚打开的落点 */
export function replyForTarget(target: ContinuationTarget): string {
  if (target.kind === 'continue_latest') {
    return '好的，正在打开 MovieClaw 继续播放。';
  }
  if (target.kind === 'play_by_title') {
    return `好的，正在打开《${target.title}》。`;
  }
  if (target.kind === 'subscribe_voice') {
    return `正在打开《${target.title}》的订阅确认页。`;
  }
  if (target.kind === 'open_subscriptions') {
    return '正在打开订阅列表。';
  }
  if (target.kind === 'open_subscription_by_title') {
    return `正在打开《${target.title}》的订阅详情。`;
  }
  if (target.kind === 'search') {
    return `正在搜索「${target.query}」。`;
  }
  return '正在打开 MovieClaw。';
}

export const AGENT_HELP_TEXT: string =
  '我可以帮你：继续播放、播放指定影片、搜索影片、查看或创建订阅。比如对我说「继续播放」「用 MovieClaw 播放 流浪地球」「打开订阅」。';

export const AGENT_OPENING_TEXT: string =
  '我是 MovieClaw 媒体管家，可以帮你继续播放、找片、看订阅。';
