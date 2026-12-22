"use client";

import type { Route } from "next";
import { useRouter } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";

import { useMessageState } from "@/lib/i18n/use-message-state";
import { LanguageSettings } from "@/components/language-picker";
import { LiquidGlassButton } from "@/components/liquid-glass";

import { AppPushSection } from "@/components/app-push-section";
import { AppStorageSection } from "@/components/app-storage-section";
import { PluginDetailView } from "@/components/plugin-detail";
import { PluginsPage } from "@/components/plugins-section";
import {
  ReelClipsPreferenceRow,
  ReelClipsPreferenceSection,
} from "@/components/reel-clips-preference-row";
import { ReelClipsToggleRow } from "@/components/reel-clips-toggle-section";
import { ScheduledTasksSection } from "@/components/scheduled-tasks-section";
import { AppUpdateDot, usePendingUpdate } from "@/components/app-update-entry";
import { AppUpdateSection } from "@/components/app-update-section";
import { AvatarBadge } from "@/components/avatar-badge";
import { CloudSection } from "@/components/cloud-section";
import { DevicesSection } from "@/components/devices-section";
import { DownloaderConfigSection } from "@/components/downloader-config-section";
import { ErrorBanner } from "@/components/cloud-push-ui";
import { useConfirm, useToast } from "@/components/feedback";
import { ImportWatchSection } from "@/components/import-watch-section";
import { SettingsOverviewSection } from "@/components/settings-overview-section";
import { McpSection } from "@/components/mcp-section";
import { MembersSection } from "@/components/members-section";
import { AiSettingsSection } from "@/components/ai-settings-section";
import { LlmConfigSection } from "@/components/llm-config-section";
import { CloudStreamModeSection } from "@/components/cloud-stream-mode-section";
import { PlaybackCompletionSection } from "@/components/playback-completion-section";
import { DrivesSection } from "@/components/drives-section";
import { ImPushSection } from "@/components/im-push-section";
import { NetworkConfigSection } from "@/components/network-config-section";
import { NotificationsSection } from "@/components/notifications-section";
import { RemoteTranscodeSection } from "@/components/remote-transcode-section";
import { ScrapeSettingsSection } from "@/components/scrape-settings-section";
import { SiteConfigSection, SitesSectionSubtitle } from "@/components/site-config-section";
import { SubscriptionSettingsSection } from "@/components/subscription-settings-section";
import { SystemLogsSection } from "@/components/system-logs-section";
import { TranscodeCacheToggleRow } from "@/components/transcode-cache-toggle-section";
import { TrickplayToggleRow } from "@/components/trickplay-toggle-section";
import { WebhookSection } from "@/components/webhook-section";
import { GlassPanel } from "@/components/glass-panel";
import {
  SETTINGS_BUTTON_CLASS,
  SETTINGS_DANGER_BUTTON_CLASS,
  SETTINGS_INPUT_CLASS,
  SETTINGS_PRIMARY_BUTTON_CLASS,
  SettingsCard,
  SettingsList,
  SettingsRow,
  SettingsSection,
  SettingsTabs,
} from "@/components/settings-ui";
import {
  CheckIcon,
  ChevronDownIcon,
  ChevronLeftIcon,
  GripIcon,
  PlusIcon,
  XIcon,
} from "@/components/icons";
import { useVisibleNavItems } from "@/components/sidebar";
import { fileToCompressedJpeg, useBackdrop } from "@/lib/backdrop";
import { BACKDROP, sidebarGlass } from "@/lib/glass";
import { changePassword, updateProfile, uploadAvatar } from "@/lib/api/auth";
import { listLoginDevices } from "@/lib/api/devices";
import { clearPlaybackHistory } from "@/lib/api/playback";
import { DEFAULT_UI_PREFS } from "@/lib/api/ui";
import type { ConfiguredSite } from "@/lib/api/extension";
import { HttpError } from "@/lib/http";
import { catalogTheme, subscribeThemeCatalog, themeCatalogVersion } from "@/lib/theme-catalog";
import { refreshThemeCatalog } from "@/lib/theme-catalog-sync";
import { ensureThemeStylesheet, loadTheme, themeLoadError } from "@/lib/theme-runtime";
import { availableThemes, normalizeThemeId } from "@/lib/themes";
import { useSession } from "@/lib/session";
import { appNavId, isAppNavId, pruneAppNavIds } from "@/lib/plugin-apps";
import { usePluginApps } from "@/lib/plugin-apps-context";
import { applyNavOrder, mergeNavOrder, sameNavOrder } from "@/lib/sidebar-nav";
import { settingsSectionGroupsFor } from "@/lib/mock-data";
import { useActiveExtensionPoints } from "@/lib/use-extension-points";
import { useIsPhone, useLayout, useUiPrefs } from "@/lib/ui-prefs";
import { useResolvedTheme } from "@/themes/registry";
import { useTabParam } from "@/lib/use-tab-param";

/**
 * 设置模式的左栏：替换掉工作台侧边栏。
 * 顶部是「返回」按钮（回到主区域 / 工作台），下面是设置分区列表。
 */
export interface SettingsSidebarProps {
  active: string;
  onSelect: (id: string) => void;
  onBack: () => void;
}

export function SettingsSidebar({ active, onSelect, onBack }: SettingsSidebarProps) {
  const t = useTranslations();
  const locale = useLocale();
  const { backdrop } = useBackdrop();
  // 成员只看到「账号」组（个人信息/设备/通知/外观）；管理分区后端一律 403，前端不给入口
  const { session } = useSession();
  const extensionPoints = useActiveExtensionPoints(session.role === "admin");
  const sectionGroups = settingsSectionGroupsFor(session.role, extensionPoints, locale);
  // 与工作台侧栏共用同一份用户偏好（透明度/明暗）；外观分区拖动滑杆时，
  // 这块面板就是实时预览的对象。
  const { prefs } = useUiPrefs();
  const glass = sidebarGlass(prefs.sidebar);
  // 有可用更新时给「更新与维护」分区行点一颗小蓝点：从别的入口进了设置，
  // 也能一眼看出更新在哪一栏（与侧栏更新入口同一份快照数据）
  const pendingUpdate = usePendingUpdate(session.role !== "member");
  return (
    <GlassPanel
      backgroundImage={backdrop}
      variant={glass.variant}
      className="panel--sidebar h-full"
      contentClassName="flex h-full flex-col"
      sampleBackground={glass.sampleBackground}
      settings={glass.settings}
      hairlineAlpha={glass.hairlineAlpha}
      fallbackAlpha={glass.fallbackAlpha}
    >
      {/* 顶部：返回按钮（玻璃胶囊，轮廓明确的「可点」入口） */}
      <div className="px-3 pb-3 pt-3.5">
        <button
          type="button"
          onClick={onBack}
          className="btn-glass px-3.5 py-1.5 text-sub font-medium text-[var(--text-muted)] hover:text-[var(--text)]"
        >
          <ChevronLeftIcon className="size-4" />
          <span>{t("nav.actions.workspace")}</span>
        </button>
      </div>

      {/* 分区列表：标准 SaaS 设置菜单——紧凑单行（小图标内联 + 标签），
          描述只在右侧面板头部展示，选中态仍用亮胶囊表达 */}
      <nav className="scroll-thin flex-1 space-y-4 overflow-y-auto px-3 pb-4">
        {sectionGroups.map((group) => (
          // 概览组不设标题（label 为空串），空标题不渲染小节头；key 落到首个分区 id
          <div key={group.label || group.items[0]?.id}>
            {group.label && <h3 className="group-label mb-1.5 px-2">{group.label}</h3>}
            <div className="space-y-0.5">
              {group.items.map((section) => {
                const Icon = section.icon;
                return (
                  <button
                    key={section.id}
                    type="button"
                    data-active={active === section.id}
                    onClick={() => onSelect(section.id)}
                    className="glass-row nav-item gap-2.5 px-2.5 py-[7px]"
                  >
                    <Icon className="size-4 shrink-0" />
                    <span className="flex-1 truncate text-ui font-medium">
                      {section.label}
                    </span>
                    {section.id === "app" && pendingUpdate && <AppUpdateDot />}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </nav>
    </GlassPanel>
  );
}

/**
 * 设置模式的右区：展示当前分区的内容（骨架）。
 * 返回主页统一交给左栏顶部的「返回」入口，这里的头部只做面包屑标题，不再放返回按钮。
 */
export interface SettingsPanelProps {
  active: string;
  /** 分区内的子页面（现在只有插件详情：/settings/plugins/<条目 id>） */
  item?: string;
}

export function SettingsPanel({ active, item }: SettingsPanelProps) {
  const locale = useLocale();
  const [sites, setSites] = useState<ConfiguredSite[] | null>(null);
  // 成员直达管理分区地址（书签/手输 URL，含裸 /settings 服务端兜底到的概览）
  // 时回退到首个可见分区——界面兜底，真正的安全边界在后端 403
  const { session } = useSession();
  const router = useRouter();
  // 内容列在设置 main 区（右侧分区菜单之后的剩余空间）内水平居中，两主题一致；
  // 银玻璃无分区菜单，居中即全宽居中（mx-auto px-6）。分区菜单固定 300px 宽
  // （见 app-shell 的设置分支），列不与菜单重叠
  const cinema = useLayout() === "cinema";
  const allowed = settingsSectionGroupsFor(session.role, "all", locale).flatMap((g) => g.items);
  const section =
    allowed.find((s) => s.id === active) ?? allowed[0] ?? settingsSectionGroupsFor("admin", "all", locale)[0].items[0];
  const Icon = section.icon;
  // 手机端页顶的返回条已有分区名：订阅分区自带头部，子详情页（插件详情）有自己的标题
  const hideHeadOnMobile = section.id === "subscription" || item != null;

  // 兜底展示的同时把地址替换成实际分区：URL 与内容一致、侧栏高亮不落空，
  // 刷新/分享当前页也不会再落回一个自己看不到的地址
  useEffect(() => {
    if (section.id !== active) {
      router.replace(`/settings/${section.id}` as Route);
    }
  }, [active, section.id, router]);

  return (
    // 无外框、无玻璃卡片：内容直接铺在全屏深色蒙版（.page-scrim）之上，
    // 背景透明，让蒙版透上来。沉浸式深色底，不再有圆角/描边/透出雪原的大卡片。
    // 头部与内容同列（同一 max-w 容器内），避免「标题贴左上、内容居中」的割裂感。
    <div className="scroll-thin scroll-safe h-full overflow-y-auto">
      {/* 分区按信息密度给宽度：日志行最密（4xl）；MCP 服务是开发者控制台形态——
          端点表格要并排放工具数/令牌/最近活跃，详情页是「配置 + 实时预览」两栏，
          2xl 会把两栏压成竖排（4xl）；资源站点一行要放名称 + 状态 + 刷流读数 +
          操作，展开后还有成排统计，2xl 太挤（3xl）；下载器展开后是地址/目录长值 +
          路径映射对照表，同给 3xl；其余表单类分区维持 2xl 的舒适阅读宽度 */}
      <div
        className={`w-full pb-20 pt-12 max-md:pb-12 max-md:pt-6 ${
          cinema ? "mx-auto pl-12 pr-12 max-md:px-4" : "mx-auto px-6 max-md:px-4"
        } ${
          section.id === "logs" || section.id === "mcp"
            ? "max-w-4xl"
            : section.id === "sites" || section.id === "downloaders"
              ? "max-w-3xl"
              : "max-w-2xl"
        }`}
      >
        {/* Netflix 移动端：分区名已由页顶的 NetflixSettingsNav（返回键 + 分区
            名）呈现，这里的大图标头在窄屏上重复占位（globals.css 按主题隐藏） */}
        <header className={`settings-panel-head flex items-center gap-4 ${hideHeadOnMobile ? "max-md:hidden" : ""}`}>
          <span className="icon-chip size-12 !rounded-2xl">
            <Icon className="size-[22px]" />
          </span>
          <div className="min-w-0">
            {/* 实色 + 暗投影（不用 text-sheen 渐变裁切——全站蒙版默认轻档、
                背景大图透上来时，半透明渐变字压在亮背景上会发灰，实色白字最稳） */}
            <h1 className="text-on-image text-[22px] font-semibold tracking-tight text-[var(--text)] max-md:text-title-lg">
              {section.label}
            </h1>
            <p className="text-on-image mt-0.5 text-ui text-[var(--text-muted)]">
              {/* 资源站点分区的副标题是活的：有站点时显示健康统计，无站点回落介绍 */}
              {section.id === "sites" ? (
                <SitesSectionSubtitle fallback={section.description} sites={sites} />
              ) : (
                section.description
              )}
            </p>
          </div>
        </header>

        {/* 发丝分隔线：左亮右隐的渐变，呼应玻璃边缘的受光 */}
        <div className={`settings-panel-head mb-8 mt-7 h-px bg-gradient-to-r from-white/[0.14] via-white/[0.06] to-transparent ${hideHeadOnMobile ? "max-md:hidden" : ""}`} />

        {section.id === "overview" ? (
          <SettingsOverviewSection />
        ) : section.id === "profile" ? (
          <ProfileSection />
        ) : section.id === "appearance" ? (
          <AppearanceSection />
        ) : section.id === "subscription" ? (
          <SubscriptionSettingsSection />
        ) : section.id === "sites" ? (
          <SiteConfigSection onSitesChange={setSites} />
        ) : section.id === "downloaders" ? (
          <DownloaderConfigSection />
        ) : section.id === "import-watch" ? (
          <ImportWatchSection />
        ) : section.id === "scrape" ? (
          <ScrapeSettingsSection />
        ) : section.id === "playback" ? (
          <PlaybackSection />
        ) : section.id === "drives" ? (
          <DrivesSection />
        ) : section.id === "llm" ? (
          <LlmConfigSection />
        ) : section.id === "ai" ? (
          <AiSettingsSection />
        ) : section.id === "im-push" ? (
          <ImPushSection />
        ) : section.id === "app-push" ? (
          <AppPushSection />
        ) : section.id === "members" ? (
          <MembersSection />
        ) : section.id === "devices" ? (
          <DevicesSection />
        ) : section.id === "notifications" ? (
          <NotificationsSection />
        ) : section.id === "cloud" ? (
          <CloudSection />
        ) : section.id === "app" ? (
          <AppSection />
        ) : section.id === "plugins" ? (
          item ? <PluginDetailView id={item} /> : <PluginsPage />
        ) : section.id === "mcp" ? (
          <McpSection />
        ) : section.id === "webhook" ? (
          <WebhookSection />
        ) : section.id === "network" ? (
          <NetworkConfigSection />
        ) : section.id === "logs" ? (
          <SystemLogsSection />
        ) : (
          <GenericSection sectionId={section.id} />
        )}
      </div>
    </div>
  );
}

/* —— 个人信息分区（真实账号数据，来自登录会话） —— */
function ProfileSection() {
  const t = useTranslations();
  const { session } = useSession();
  return (
    <div className="space-y-10">
      <SettingsSection title={t("settings.profile.details")}>
        <SettingsList>
          <AvatarRow />
          <NicknameRow />
          <SettingsRow label={t("auth.fields.username")} description={t("settings.profile.usernameHint")}>
            <span className="text-ui text-[var(--text-muted)]">{session.username}</span>
          </SettingsRow>
          <SettingsRow label={t("settings.profile.role")}>
            <span className="text-ui text-[var(--text-muted)]">
              {session.role === "member" ? t("auth.role.member") : t("auth.role.superAdmin")}
            </span>
          </SettingsRow>
        </SettingsList>
      </SettingsSection>

      <ReelClipsPreferenceSection />

      <SettingsSection title={t("settings.profile.security")}>
        <ChangePasswordCard />
      </SettingsSection>

      <SettingsSection title={t("settings.profile.danger")}>
        <WatchHistoryCard />
      </SettingsSection>
    </div>
  );
}

/** 头像行：点头像选图，前端压到 512px JPEG 再上传（头像不需要大图），成功即同步
 *  会话上下文——avatar_url 带新版本号，侧栏用户菜单等所有展示处立即换新图。 */
function AvatarRow() {
  const t = useTranslations();
  const { session, setSession } = useSession();
  const toast = useToast();
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useMessageState();

  const handlePick = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    // 清空 value：否则再次选择同一张图不会触发 change 事件。
    e.target.value = "";
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const blob = await fileToCompressedJpeg(file, 512);
      setSession(await uploadAvatar(blob));
      toast.success(t("settings.profile.avatarUpdated"));
    } catch (err) {
      setError(err instanceof Error ? err.message : { key: "settings.profile.uploadFailed" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <SettingsRow label={t("settings.profile.avatar")} description={t("settings.profile.avatarHint")} error={error}>
      <button
        type="button"
        onClick={() => inputRef.current?.click()}
        disabled={busy}
        aria-label={t("settings.profile.changeAvatar")}
        className="group relative rounded-full outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-ring)]"
      >
        <AvatarBadge
          nickname={session.nickname}
          avatarUrl={session.avatar_url}
          className="size-10 text-base"
        />
        <span
          className={`absolute inset-0 flex items-center justify-center rounded-full bg-black/55 text-micro font-semibold text-white transition-opacity ${
            busy ? "opacity-100" : "touch-reveal opacity-0 group-hover:opacity-100"
          }`}
        >
          {busy ? t("settings.profile.uploading") : t("settings.profile.change")}
        </span>
      </button>
      <input
        ref={inputRef}
        type="file"
        accept="image/*"
        hidden
        onChange={(e) => void handlePick(e)}
      />
    </SettingsRow>
  );
}

/**
 * 昵称行：输入框常驻，失焦或回车即保存（单值即时生效，不配保存按钮），
 * Esc 放弃修改。保存后同步会话上下文，侧栏立即更新。
 */
function NicknameRow() {
  const locale = useLocale();
  const t = useTranslations();
  const { session, setSession } = useSession();
  const toast = useToast();
  const [draft, setDraft] = useState(session.nickname);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useMessageState();
  // Esc 放弃：随后的失焦不再提交（失焦回调读到的还是改过的 draft）
  const discardRef = useRef(false);

  // 别处（如另一个标签页登录态刷新）改了昵称时跟上
  useEffect(() => setDraft(session.nickname), [session.nickname]);

  const commit = async () => {
    if (discardRef.current) {
      discardRef.current = false;
      return;
    }
    const nickname = draft.trim();
    if (nickname === session.nickname) {
      setDraft(session.nickname);
      return;
    }
    if (!nickname) {
      setError({ key: "settings.profile.nicknameEmpty" });
      setDraft(session.nickname);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setSession(await updateProfile(nickname));
      toast.success(t("settings.profile.nicknameUpdated"));
    } catch (err) {
      setError(err instanceof HttpError ? err.message : { key: "common.networkRetry" });
      setDraft(session.nickname);
    } finally {
      setBusy(false);
    }
  };

  return (
    <SettingsRow label={t("settings.profile.nickname")} error={error} stackOnMobile={locale !== "zh-Hans"}>
      <input
        type="text"
        aria-label={t("settings.profile.nickname")}
        value={draft}
        onChange={(e) => {
          setDraft(e.target.value);
          setError(null);
        }}
        onBlur={() => void commit()}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
          if (e.key === "Escape") {
            discardRef.current = true;
            setDraft(session.nickname);
            setError(null);
            e.currentTarget.blur();
          }
        }}
        maxLength={32}
        disabled={busy}
        className={`${SETTINGS_INPUT_CLASS} w-48${locale !== "zh-Hans" ? " max-sm:w-full" : ""}`}
      />
    </SettingsRow>
  );
}

/**
 * 修改密码卡片（docs/design/login-devices.md「失效联动」）。
 *
 * 改密后用密码登录的其他设备（网页、App、播放器）全部下线，当前这台保留；
 * 配对出来的命令行、转码器与手工令牌默认保留——转码器常年无人值守，改个密码
 * 就停转码很难排查。怀疑密码泄露时，勾上「同时注销命令行和转码器」一并收回。
 * 没有这类设备时不出现勾选项：没东西可注销，多一个选项只会让人犹豫。
 *
 * 三个字段一起提交：页脚右侧唯一的提交按钮，没填全时置灰。
 */
function ChangePasswordCard() {
  const demo = useSession().session.demo === true;
  const t = useTranslations();
  const toast = useToast();
  const [oldPassword, setOldPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useMessageState();
  const [signOutPaired, setSignOutPaired] = useState(false);
  // 配对类设备（命令行、转码器、手工令牌）的台数
  const [pairedCount, setPairedCount] = useState(0);

  useEffect(() => {
    // 拿不到就按 0 台处理、不显示勾选项：这是附属信息，不该挡住改密
    void listLoginDevices()
      .then((devices) => setPairedCount(devices.filter((d) => d.family === "paired").length))
      .catch(() => undefined);
  }, []);

  const submit = async () => {
    if (newPassword.length < 8) {
      setError({ key: "settings.profile.shortPassword" });
      return;
    }
    if (newPassword !== confirm) {
      setError({ key: "settings.profile.passwordMismatch" });
      return;
    }
    setBusy(true);
    setError(null);
    const withPaired = pairedCount > 0 && signOutPaired;
    try {
      // 成功回执用后端的话：它会写明这次注销了几台
      const message = await changePassword(oldPassword, newPassword, withPaired);
      setOldPassword("");
      setNewPassword("");
      setConfirm("");
      setSignOutPaired(false);
      if (withPaired) setPairedCount(0);
      toast.success(message);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : { key: "common.networkRetry" });
    } finally {
      setBusy(false);
    }
  };

  const field = (
    label: string,
    value: string,
    onChange: (v: string) => void,
    autoComplete: string,
  ) => (
    <label className="block">
      <span className="mb-1.5 block text-sub font-medium text-[var(--text-muted)]">{label}</span>
      <input
        type="password"
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          setError(null);
        }}
        onKeyDown={(e) => e.key === "Enter" && void submit()}
        autoComplete={autoComplete}
        className={`${SETTINGS_INPUT_CLASS} w-full max-w-xs`}
      />
    </label>
  );

  if (demo) {
    return (
      <SettingsCard
        title="密码"
        description="这是公开演示站：演示账号由所有访客共用，密码不能修改。"
      />
    );
  }

  return (
    <SettingsCard
      title={t("settings.profile.changePassword")}
      description={t("settings.profile.passwordHint")}
      hint={t("settings.profile.shortPassword")}
      action={
        <button
          type="button"
          onClick={() => void submit()}
          disabled={busy || !oldPassword || !newPassword || !confirm}
          className={SETTINGS_PRIMARY_BUTTON_CLASS}
        >
          {busy ? t("settings.profile.submitting") : t("settings.profile.changePassword")}
        </button>
      }
    >
      <div className="space-y-3.5">
        {field(t("settings.profile.currentPassword"), oldPassword, setOldPassword, "current-password")}
        {field(t("settings.profile.newPassword"), newPassword, setNewPassword, "new-password")}
        {field(t("settings.profile.confirmPassword"), confirm, setConfirm, "new-password")}
        {pairedCount > 0 && (
          <label className="flex cursor-pointer items-start gap-2.5 pt-1">
            <input
              type="checkbox"
              checked={signOutPaired}
              onChange={(e) => setSignOutPaired(e.target.checked)}
              className="mt-0.5 size-4 shrink-0 accent-[var(--accent)]"
            />
            <span className="min-w-0">
              <span className="block text-sub text-[var(--text)]">
                {t("settings.profile.revokePaired", { count: pairedCount })}
              </span>
              <span className="mt-0.5 block text-caption leading-5 text-[var(--text-faint)]">
                {t("settings.profile.pairedHint")}
              </span>
            </span>
          </label>
        )}
        {error && <p className="text-sub text-[var(--danger)]">{error}</p>}
      </div>
    </SettingsCard>
  );
}

/** 清空自己全部观看记录（docs/design/library-access.md 2.6）：只删当前登录身份自己的行。 */
function WatchHistoryCard() {
  const t = useTranslations();
  const confirm = useConfirm();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const clearAll = async () => {
    const ok = await confirm({
      title: t("settings.profile.clearHistoryTitle"),
      description:
        t("settings.profile.clearHistoryDescription"),
      confirmLabel: t("common.clear"),
      tone: "danger",
    });
    if (!ok) return;
    setBusy(true);
    try {
      const { message } = await clearPlaybackHistory("all");
      toast.success(message);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <SettingsCard
      tone="danger"
      title={t("settings.profile.clearHistory")}
      description={t("settings.profile.historyHint")}
      hint={t("settings.profile.historyOwnOnly")}
      action={
        <button
          type="button"
          onClick={() => void clearAll()}
          disabled={busy}
          className={SETTINGS_DANGER_BUTTON_CLASS}
        >
          {busy ? t("settings.profile.clearing") : t("settings.profile.clearHistoryAction")}
        </button>
      }
    />
  );
}

/**
 * —— 更新与维护分区：三类设置，SettingsTabs 页签切换 ——
 *
 *   - 版本与更新：当前版本、检查/执行更新、NER 模型、回退、重启应用
 *     （AppUpdateSection）；
 *   - 缓存管理：data/ 各目录的占用与清理（AppStorageSection，内容来自后端登记表）；
 *   - 定时任务：后台任务的周期与启停（ScheduledTasksSection）。
 *
 * 曾经还有「模块」（内置插件状态）与「插件」（插件包管理）两个标签，已独立成
 * 「系统 → 插件」分区（PluginsPage）；带 ?tab=plugins / extensions 的老链接在路由层重定向。
 * 设置页按功能重组前这里叫「应用」，还塞着外部访问地址与远程转码——前者迁去
 * 「网络」分区（网络配置只留一个家），后者升级为「媒体库」组的「播放」分区。
 * 曾经还有第三个「维护」标签，但它从头到尾只有一颗「重启应用」按钮：为一个
 * 动作单开一个标签既难找又多一次点击，已并入「版本与更新」的末尾（重启与
 * 更新/回退本就是同一类"让应用重来一次"的动作）。
 *
 * 为什么「版本与更新」是默认标签：这一页的高频入口是侧栏的更新徽标（有新版
 * 才出现），用户带着"来更新"的意图落地，第一屏就该是更新卡片。有可用更新时
 * 标签上点一颗小蓝点，与设置侧栏的「更新与维护」行同款。
 */
function AppSection() {
  const t = useTranslations();
  // ?tab=storage 深链直达缓存管理，切换时写回地址栏（见 useTabParam）。旧的
  // ?tab=maintain 不再是合法值，会落到默认的「版本与更新」——重启入口正好在那；
  // 旧的 ?tab=remote 深链在路由层重定向到 /settings/playback，到不了这里。
  const [tab, setTab] = useTabParam(["update", "storage", "tasks"] as const, "update");
  // 本分区只对管理员渲染（成员的分区清单里没有 app），无需再按角色关轮询
  const pendingUpdate = usePendingUpdate();
  const tabs = [
    {
      id: "update" as const,
      label: (
        <>
          {t("settings.app.versionUpdates")}{pendingUpdate && <AppUpdateDot />}
        </>
      ),
    },
    { id: "storage" as const, label: t("settings.app.cache") },
    { id: "tasks" as const, label: t("settings.app.tasks") },
  ];

  return (
    <div className="space-y-8">
      <SettingsTabs tabs={tabs} value={tab} onChange={setTab} />
      {tab === "update" && <AppUpdateSection />}
      {tab === "storage" && <AppStorageSection />}
      {tab === "tasks" && <ScheduledTasksSection />}
    </div>
  );
}

/**
 * —— 播放分区（媒体库组）——
 *
 * 住户：进度条预览、转码缓存、片段预切三颗开关（合成「播放体验」一组）、远程转码
 * （原「应用 → 远程转码」标签迁来）。
 * 按功能命名为「播放」而不是按实现叫「远程转码」：转码策略、字幕偏好等
 * 播放域设置都落在这里，分区不用再改名。Worker 的审批与吊销仍在
 * 「设备」分区，靠 onOpenDevices 一键直达。
 */
function PlaybackSection() {
  const t = useTranslations();
  const router = useRouter();
  const [reelClipsAllowed, setReelClipsAllowed] = useState<boolean | null>(null);
  return (
    <div className="space-y-10">
      <PlaybackCompletionSection />
      {/* 进度条预览与转码缓存各只有一颗开关：同属「拿服务器资源换播放体验」，并成一组 */}
      <SettingsSection
        title={t("settings.playback.experience")}
        description={t("settings.playback.experienceHint")}
      >
        <SettingsList>
          <TrickplayToggleRow />
          <TranscodeCacheToggleRow />
          <ReelClipsToggleRow onEnabledChange={setReelClipsAllowed} />
          <ReelClipsPreferenceRow allowed={reelClipsAllowed} />
        </SettingsList>
      </SettingsSection>
      <CloudStreamModeSection />
      <RemoteTranscodeSection
        onOpenDevices={() => router.push("/settings/devices" as Route)}
      />
    </div>
  );
}

/**
 * —— 外观分区：主题 + 两类设置，胶囊标签切换 ——
 *
 *   - 主题：整档切换（银玻璃 / Netflix），置顶独立成组（见 ThemeGroup）；
 *   - 背景图：首页背景图库的管理（见 BackdropGroup）；
 *   - 界面质感：侧栏玻璃 + 背景蒙版的滑杆（见 InterfaceTextureGroup）。
 *
 * 全站蒙版默认就是「浅暗 + 轻模糊」的轻档（背景大图隐约透出），因此两类
 * 设置在本分区内即所见即所得：换图立刻全屏生效，调玻璃/蒙版滑杆也对着
 * 真实背景实时预览。效果本身就是提示，不再放文字说明条。
 * 标签用设置页统一的 SettingsTabs；切走界面质感时未保存的滑杆
 * 草稿自动撤销（组件卸载即触发既有的清理逻辑）。
 */
function AppearanceSection() {
  const t = useTranslations();
  // ?tab= 深链 + 切换写回地址栏，与其余胶囊标签分区同一套（useTabParam）
  const [tab, setTab] = useTabParam(["backdrop", "texture", "nav"] as const, "backdrop");
  const tabs = [
    { id: "backdrop" as const, label: t("settings.appearance.backdropTab") },
    { id: "texture" as const, label: t("settings.appearance.textureTab") },
    { id: "nav" as const, label: t("settings.appearance.navTab") },
  ] as const;
  // Netflix 主题是纯色平铺设计（docs/design/web-themes.md §3.5）：背景大图与
  // 玻璃/蒙版整体停用，这两组设置置灰标注，prefs 字段保留不丢。
  // 纯色平铺主题（capabilities.glass = false）不渲染背景大图与玻璃/蒙版，
  // 这两组设置置灰标注，prefs 字段保留不丢
  const glassDisabled = !useResolvedTheme().capabilities.glass;

  return (
    <div className="space-y-10">
      <LanguageSettings />
      <ThemeGroup />
      <div className="space-y-6">
        <SettingsTabs tabs={tabs} value={tab} onChange={setTab} />
        {tab === "backdrop" ? (
          glassDisabled ? (
            <DisabledGlassGroup label={t("settings.appearance.homeBackground")}>
              <BackdropGroup />
            </DisabledGlassGroup>
          ) : (
            <BackdropGroup />
          )
        ) : tab === "texture" ? (
          glassDisabled ? (
            <DisabledGlassGroup label={t("settings.appearance.textureTab")}>
              <InterfaceTextureGroup />
            </DisabledGlassGroup>
          ) : (
            <InterfaceTextureGroup />
          )
        ) : (
          <NavOrderGroup />
        )}
      </div>
    </div>
  );
}

/**
 * 「仅银玻璃主题生效」的置灰壳：停用玻璃的主题下包住背景图 / 界面质感两组设置。
 * 置灰 + 挡指针（不只是禁用单个控件——整组交互都无意义），对应偏好字段保留，
 * 切回银玻璃后原样恢复可调。
 */
function DisabledGlassGroup({ label, children }: { label: string; children: React.ReactNode }) {
  const t = useTranslations();
  const themeLabel = useResolvedTheme().meta.label;
  return (
    <div>
      {/* inert 而不是只有 pointer-events-none：后者只挡鼠标，键盘 Tab 照样能
          进去把里面的控件按下去、还会真的存下来（实测组里有 3 个可聚焦控件）。
          inert 把整棵子树移出无障碍树与焦点序列，才是真的禁用。 */}
      <div inert aria-disabled className="pointer-events-none select-none opacity-45">
        {children}
      </div>
      <p className="mt-2.5 px-1 text-caption text-[var(--text-faint)]">
        {t("settings.appearance.glassDisabled", { label, theme: themeLabel })}
      </p>
    </div>
  );
}

/**
 * —— 主题：整档切换卡（多主题框架的设置入口，docs/design/web-themes.md §3.6）——
 *
 * 可选卡（缩略预览 = 预览色块 + 主题名），点击即保存：savePrefs 乐观更新
 * 让全站（token 层 + 外壳结构层）立即按新主题渲染，「保存中/失败回滚」复用
 * 偏好通道的既有语义；主题跟随账号存储，全设备同步。
 *
 * **按当前设备语境设置**（2026-09-24 用户拍板：UI 不分「桌面端 / 移动端」两组）：
 * 在桌面端打开设置，改的就是桌面端主题（theme_desktop）；在移动端改的就是
 * 移动端主题（theme_mobile）。「移动端」指手机设备类，含横过来拿的手机（判据见
 * lib/themes.ts 的 PHONE_THEME_QUERY）。解析规则见 lib/ui-prefs.tsx 的 resolveThemeId；
 * 组内高亮的是当前端实际生效的主题——没单独设置过时跟随通用 theme 字段
 * （升级前老账号的唯一数据），点了卡才落当前端的覆盖字段。
 *
 * 预览不再单独走 setPreview 草稿：主题切换是原子操作（没有连续微调的滑杆），
 * 点击即所见即所得，无需「拖动预览 → 保存落库」的两段式。
 */
function ThemeGroup() {
  const t = useTranslations();
  const { savedPrefs, savePrefs, loading } = useUiPrefs();
  const phone = useIsPhone();
  // 在哪个设备类上设置，就落哪个端的覆盖字段
  const field = phone ? ("theme_mobile" as const) : ("theme_desktop" as const);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useMessageState();
  const current = normalizeThemeId(savedPrefs[field] ?? savedPrefs.theme);
  // 打开外观设置就重拉一次主题目录：刚在插件页装上的主题立刻出卡
  useEffect(() => {
    refreshThemeCatalog().catch(() => {});
  }, []);

  /** 选定当前端的主题。已是该值时跳过（比较覆盖字段本身而非生效值——生效值
   *  可能来自通用字段的回落，点了卡才真正落覆盖）。 */
  const pick = async (id: string) => {
    if (savedPrefs[field] === id || busyId) return;
    setBusyId(id);
    setError(null);
    try {
      // 带外框组件的主题先加载、成功了再保存：切换是原子的，不会出现「新配色 + 旧外框」，
      // 加载失败就留在原主题（docs/design/theme-plugins.md §4.3）
      const entry = catalogTheme(id);
      // 用户主动选：之前失败过的也再试一次（网络抖动、慢盘超时不该让它永远选不上）
      if (entry?.script && !(await loadTheme(id, entry.script, { retry: true }))) {
        const reason = themeLoadError(id);
        setError({ key: "settings.appearance.themeFailed", values: { theme: entry.label, reason: reason ?? "", hasReason: reason ? "yes" : "no" } });
        return;
      }
      // 本页加载后才装的主题不在聚合样式表里：先挂上样式，不画出「有外框没样式」的一帧
      if (entry?.css) await ensureThemeStylesheet(entry.css);
      await savePrefs({ ...savedPrefs, [field]: id });
    } catch (err) {
      setError(err instanceof HttpError ? err.message : { key: "settings.appearance.saveFailedGeneral" });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <SettingsSection
      title={t("settings.appearance.theme")}
      footnote={t("settings.appearance.themeHint", { device: phone ? "mobile" : "desktop" })}
    >
      <ThemeCards
        current={current}
        loading={loading}
        busyId={busyId}
        onPick={(id) => void pick(id)}
      />
      {error && <p className="mt-2 px-1 text-sub text-[var(--danger)]">{error}</p>}
    </SettingsSection>
  );
}

/** 主题选择卡网格（桌面端 / 移动端两组共用同一副卡片规格）。 */
function ThemeCards({
  current,
  loading,
  busyId,
  onPick,
}: {
  current: string;
  loading: boolean;
  busyId: string | null;
  onPick: (id: string) => void;
}) {
  // 已装主题的目录变了（拉到服务端的整表）就重画：内置主题之外，装了的插件主题也出卡
  const locale = useLocale();
  useSyncExternalStore(subscribeThemeCatalog, themeCatalogVersion, () => 0);
  return (
    <div className="grid grid-cols-2 gap-3 max-[420px]:grid-cols-1">
      {availableThemes(locale).map((theme) => {
        const active = theme.id === current;
        const busy = busyId === theme.id;
        return (
          <button
            key={theme.id}
            type="button"
            onClick={() => onPick(theme.id)}
            disabled={loading || busyId != null}
            aria-pressed={active}
            className={`group relative overflow-hidden rounded-xl border p-4 text-left outline-none transition focus-visible:ring-2 focus-visible:ring-[var(--accent-ring)] ${
              active
                ? "border-transparent ring-2 ring-[var(--accent)]"
                : "border-white/[0.12] hover:border-white/[0.35]"
            } ${busyId && !busy ? "opacity-50" : ""}`}
          >
            {/* 预览缩略：底色块 + 一条强调色，两个主色即可拼出主题观感 */}
            <span
              className="mb-3 flex h-14 items-end rounded-lg p-2"
              style={{ background: theme.preview.bg }}
            >
              <span
                className="h-1.5 w-10 rounded-full"
                style={{ background: theme.preview.accent }}
              />
            </span>
            <span className="flex items-center gap-1.5">
              <span className="text-body font-semibold text-[var(--text)]">{theme.label}</span>
              {active && <CheckIcon className="size-4 text-[var(--accent)]" />}
            </span>
            <span className="mt-0.5 block text-caption leading-4 text-[var(--text-muted)]">
              {theme.description}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/**
 * —— 背景图：首页背景图库 ——
 *
 * 交互对齐 macOS 壁纸 / iOS 锁屏编辑的三个手法：
 *   1) 实时预览：全站蒙版默认轻档、背景大图隐约透出，换图立刻全屏生效；
 *   2) 画廊瓷砖：默认图 + 图库里的每张自定义图排成可横滑的缩略图行，点选即切换，
 *      当前项带高亮环 + 对勾；hover 自定义瓷砖浮出 × 可单独删除；上传是「+」瓷砖；
 *   3) 大预览即投放区：hover 浮出更换按钮，拖图片进来直接换，点击任意处打开文件选择。
 *
 * 上传的图**全部保留**在当前账号的服务端图库，成员之间互不可见；每个账号
 * 最多 20 张，可随时点选切换。切回默认不删图，只有点瓷砖上的 × 才真正删除。
 * 生效图同时驱动 body::before 铺底与所有液态玻璃面板的折射纹理（见 lib/backdrop.tsx）。
 */
function BackdropGroup() {
  const t = useTranslations();
  const { backdrop, isCustom, loading, items, activeId, uploadBackdrop, selectBackdrop, deleteBackdrop } =
    useBackdrop();
  const confirm = useConfirm();
  const inputRef = useRef<HTMLInputElement>(null);
  const [error, setError] = useMessageState();
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);

  /** 统一的写操作包装：清错误 + busy 防抖 + 中文错误回显。 */
  const guard = async (fn: () => Promise<void>, fallback: string) => {
    setError(null);
    setBusy(true);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : fallback);
    } finally {
      setBusy(false);
    }
  };

  const handleFile = (file: File) => guard(() => uploadBackdrop(file), t("settings.appearance.uploadFailed"));

  const handlePick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    // 清空 value：否则再次选择同一张图不会触发 change 事件。
    e.target.value = "";
    if (file) void handleFile(file);
  };

  /** 点选切换生效图（含切回默认）：不删任何图，无需确认。 */
  const handleSelect = (backdropId: string | null) =>
    guard(() => selectBackdrop(backdropId), t("settings.appearance.switchFailed"));

  /** 删除图库中的一张图：不可恢复，需二次确认；删的是生效图时后端自动回退默认。 */
  const handleDelete = async (backdropId: string) => {
    const ok = await confirm({
      title: t("settings.appearance.deleteBackdropTitle"),
      description: t("settings.appearance.deleteBackdropHint"),
      confirmLabel: t("common.delete"),
      tone: "danger",
    });
    if (!ok) return;
    void guard(() => deleteBackdrop(backdropId), t("settings.appearance.deleteFailed"));
  };

  return (
    // 页签名就是标题：页签下不再套同名小节，说明放到内容下方
    <div>
      <div className="space-y-4">
        {/* 大预览 = 投放区：点击换图 / 拖入换图 / hover 浮出操作 */}
        <div
          role="button"
          tabIndex={0}
          aria-label={t("settings.appearance.changeBackdrop")}
          onClick={() => !busy && !loading && inputRef.current?.click()}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              inputRef.current?.click();
            }
          }}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={(e) => {
            // 只在真正离开容器时收起投放态（进入子元素也会触发 dragleave）
            if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false);
          }}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            const file = e.dataTransfer.files?.[0];
            if (file && !busy) void handleFile(file);
          }}
          className="group relative aspect-[16/9] cursor-pointer overflow-hidden rounded-2xl border border-white/[0.14] bg-black/30 shadow-[0_28px_70px_-18px_rgba(0,0,0,0.7)] outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-ring)]"
        >
          <img
            src={backdrop}
            alt={t("settings.appearance.currentPreview")}
            loading="lazy"
            decoding="async"
            /* object-top：与真实背景（globals.css 的 body::before）同一锚点。
               这块叫"预览"就得真的能预览——默认的居中裁切会让预览里看得好好的
               画面，铺到全屏后从另一个位置切开 */
            className="h-full w-full object-cover object-top transition-transform duration-500 ease-out group-hover:scale-[1.03]"
          />
          {/* 底部信息渐变 + 当前背景名 */}
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-28 bg-gradient-to-t from-black/65 to-transparent" />
          <div className="pointer-events-none absolute bottom-4 left-5 text-white">
            <p className="text-on-image text-body font-semibold">
              {isCustom ? t("settings.appearance.customBackdrop") : t("settings.appearance.defaultBackdropTone")}
            </p>
            <p className="text-on-image mt-0.5 text-caption text-white/75">
              {t("settings.appearance.dropHint")}
            </p>
          </div>
          {/* hover：轻压暗 + 中央浮出更换按钮 */}
          <div className="touch-reveal pointer-events-none absolute inset-0 flex items-center justify-center bg-black/0 opacity-0 transition duration-300 group-hover:bg-black/25 group-hover:opacity-100">
            <span className="btn-accent rounded-full px-4.5 py-2 text-sub font-semibold">
              {t("settings.appearance.changeImage")}
            </span>
          </div>
          {/* 拖拽投放态 */}
          {dragging && (
            <div className="absolute inset-2 z-10 flex items-center justify-center rounded-xl border-2 border-dashed border-[var(--accent)] bg-black/50 backdrop-blur-sm">
              <p className="text-body font-semibold text-[var(--accent-strong)]">
                {t("settings.appearance.dropToApply")}
              </p>
            </div>
          )}
          {/* 上传 / 加载中的遮罩 */}
          {(busy || loading) && (
            <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/50 backdrop-blur-sm">
              <p className="text-body font-medium text-white/90">
                {busy ? t("settings.appearance.applying") : t("common.loading")}
              </p>
            </div>
          )}
        </div>

        {/* 画廊瓷砖：默认常驻 + 图库全部图 + 上传，可横滑；点选即切换，hover 浮出 × 删除 */}
        {/* 负外边距 + 等量内边距：给选中环（ring-2，画在瓷砖外侧）留出溢出空间，
            否则会被 overflow-x-auto 容器的上/左边缘裁掉 */}
        <div className="scroll-none -mx-1.5 -mt-1.5 flex items-start gap-3.5 overflow-x-auto px-1.5 pt-1.5 pb-1">
          <BackdropTile
            src={BACKDROP}
            label={t("settings.appearance.defaultBackdrop")}
            active={!isCustom}
            disabled={busy || loading}
            onSelect={() => void handleSelect(null)}
          />
          {items.map((item, i) => (
            <BackdropTile
              key={item.id}
              src={item.url}
              label={t("settings.appearance.customBackdropNumber", { number: i + 1 })}
              active={item.id === activeId}
              disabled={busy}
              onSelect={() => void handleSelect(item.id)}
              onDelete={() => void handleDelete(item.id)}
            />
          ))}
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            disabled={busy || loading}
            className="group/tile shrink-0 disabled:opacity-50"
          >
            <span className="flex h-[68px] w-[120px] items-center justify-center rounded-lg border border-dashed border-white/[0.22] bg-black/25 backdrop-blur-md transition-colors group-hover/tile:border-white/[0.4] group-hover/tile:bg-white/[0.06]">
              <PlusIcon className="size-5 text-[var(--text-muted)] transition-colors group-hover/tile:text-[var(--text)]" />
            </span>
            <span className="text-on-image mt-1.5 block text-center text-caption text-[var(--text-muted)]">
              {t("common.upload")}
            </span>
          </button>
        </div>

        <input ref={inputRef} type="file" accept="image/*" hidden onChange={handlePick} />

        {error && <ErrorBanner>{error}</ErrorBanner>}
      </div>
      <p className="mt-2 px-1 text-caption leading-5 text-[var(--text-faint)]">
        {t("settings.appearance.backdropHint")}
      </p>
    </div>
  );
}

/**
 * —— 界面质感：侧栏玻璃 + 背景蒙版的滑杆 ——
 *
 * 两组设定都存 ui.preferences 配置域：
 *   - 侧栏玻璃（sidebar 分组）：透明度 / 明暗 / 厚度三根滑杆，参数与 WebGL
 *     着色器的映射见 lib/glass.ts 的 sidebarGlass()；预览对象是左侧设置侧栏
 *     （与工作台侧栏同源），拖动即实时变化。
 *   - 背景蒙版（scrim 分组）：模糊度 / 暗度两根滑杆，驱动全站统一蒙版的
 *     backdrop-filter 与底色（--scrim-blur / --scrim-dark，见 lib/ui-prefs.tsx
 *     与 globals.css 的 .page-scrim）。本分区自己也铺着这层蒙版，拖动滑杆
 *     当场可见。
 *
 * 交互：拖动滑杆 → 写入 UiPrefs 预览草稿 → 侧栏 / 蒙版即时跟随（未落库）；
 * 「保存」才落库，离开本分区时未保存的草稿自动撤销；「恢复默认」一键回默认并保存。
 */
function InterfaceTextureGroup() {
  const t = useTranslations();
  const { savedPrefs, savePrefs, setPreview, loading } = useUiPrefs();
  // 草稿覆盖本组管理的两个分组（侧栏玻璃 + 蒙版），其余分组保持 savedPrefs 原样
  const saved = { sidebar: savedPrefs.sidebar, scrim: savedPrefs.scrim };
  const [draft, setDraft] = useState(saved);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useMessageState();

  // 已保存值变化（首次拉取完成 / 保存成功）时，把草稿对齐到最新落库值
  useEffect(() => setDraft(saved), [saved.sidebar, saved.scrim]); // eslint-disable-line react-hooks/exhaustive-deps

  // 离开外观分区时撤销未保存的预览，侧栏 / 蒙版回到已保存的样式
  useEffect(() => () => setPreview(null), [setPreview]);

  /** 拖动滑杆：更新草稿并作为预览即时应用（未落库） */
  const update = (patch: { sidebar?: Partial<typeof saved.sidebar>; scrim?: Partial<typeof saved.scrim> }) => {
    const next = {
      sidebar: { ...draft.sidebar, ...patch.sidebar },
      scrim: { ...draft.scrim, ...patch.scrim },
    };
    setDraft(next);
    setPreview({ ...savedPrefs, ...next });
  };

  const save = async (next: typeof saved) => {
    setBusy(true);
    setError(null);
    try {
      await savePrefs({ ...savedPrefs, ...next });
    } catch (err) {
      setError(err instanceof HttpError ? err.message : { key: "settings.appearance.saveFailedGeneral" });
    } finally {
      setBusy(false);
    }
  };

  /** 恢复默认：滑杆回到内置默认值并直接保存（侧栏 / 蒙版即刻恢复默认观感） */
  const reset = () => {
    const defaults = { sidebar: DEFAULT_UI_PREFS.sidebar, scrim: DEFAULT_UI_PREFS.scrim };
    setDraft(defaults);
    setPreview({ ...savedPrefs, ...defaults });
    void save(defaults);
  };

  const same = (a: typeof saved, b: typeof saved) =>
    a.sidebar.transparency === b.sidebar.transparency &&
    a.sidebar.brightness === b.sidebar.brightness &&
    a.sidebar.depth === b.sidebar.depth &&
    a.scrim.blur === b.scrim.blur &&
    a.scrim.dark === b.scrim.dark;
  const dirty = !same(draft, saved);
  const isDefault = same(draft, { sidebar: DEFAULT_UI_PREFS.sidebar, scrim: DEFAULT_UI_PREFS.scrim });

  return (
    // 页签名就是标题：页签下直接是行组，不再套同名小节
    <div className="overflow-hidden rounded-xl">
      <SettingsList>
        <SliderRow
          label={t("settings.appearance.sidebarTransparency")}
          hint={t("settings.appearance.sidebarTransparencyHint")}
          minLabel={t("settings.appearance.standard")}
          maxLabel={t("settings.appearance.transparent")}
          value={Math.round(draft.sidebar.transparency * 100)}
          disabled={loading || busy}
          onChange={(v) => update({ sidebar: { transparency: v / 100 } })}
        />
        <SliderRow
          label={t("settings.appearance.sidebarBrightness")}
          hint={t("settings.appearance.sidebarBrightnessHint")}
          minLabel={t("settings.appearance.dark")}
          maxLabel={t("settings.appearance.bright")}
          value={Math.round(((draft.sidebar.brightness + 1) / 2) * 100)}
          disabled={loading || busy}
          onChange={(v) => update({ sidebar: { brightness: (v / 100) * 2 - 1 } })}
        />
        <SliderRow
          label={t("settings.appearance.sidebarDepth")}
          hint={t("settings.appearance.sidebarDepthHint")}
          minLabel={t("settings.appearance.thin")}
          maxLabel={t("settings.appearance.thick")}
          min={10}
          max={90}
          unit=""
          value={Math.round(draft.sidebar.depth)}
          disabled={loading || busy}
          onChange={(v) => update({ sidebar: { depth: v } })}
        />
        <SliderRow
          label={t("settings.appearance.scrimBlur")}
          hint={t("settings.appearance.scrimBlurHint")}
          minLabel={t("settings.appearance.sharp")}
          maxLabel={t("settings.appearance.blurred")}
          min={0}
          max={40}
          unit=""
          value={Math.round(draft.scrim.blur)}
          disabled={loading || busy}
          onChange={(v) => update({ scrim: { blur: v } })}
        />
        <SliderRow
          label={t("settings.appearance.scrimDarkness")}
          hint={t("settings.appearance.scrimDarknessHint")}
          minLabel={t("settings.appearance.clear")}
          maxLabel={t("settings.appearance.black")}
          value={Math.round(draft.scrim.dark * 100)}
          disabled={loading || busy}
          onChange={(v) => update({ scrim: { dark: v / 100 } })}
        />

        <DraftFooter
          hint={dirty ? t("settings.appearance.previewHint") : t("settings.appearance.savedHint")}
          error={error}
          busy={busy}
          resetDisabled={loading || busy || isDefault}
          saveDisabled={loading || busy || !dirty}
          onReset={reset}
          onSave={() => void save(draft)}
        />
      </SettingsList>
    </div>
  );
}

/**
 * —— 导航顺序：侧栏主导航的个人排序 ——
 *
 * 存 `ui.preferences.nav.order`，超管与成员各存各的（`/ui/preferences` 按主体
 * 分流）。排的是**主导航**那一列，含「活动」——它虽然带角标，但对管理员是常驻
 * 一行，位置可以由人定。待处理与更新入口则不参与排序：这两个常态零渲染、有事
 * 才亮起，让用户给一个时有时无的行指定位置，排完的次序反而不可预期。
 *
 * 交互与「界面质感」同一套语言：改动即写入 UiPrefs 预览草稿 → 左侧真实侧栏
 * 当场重排（未落库），「保存」才落库，离开分区自动撤销草稿。
 *
 * 两种改序方式并存不是冗余：拖拽是桌面端的直觉操作，但 HTML5 拖放在触屏上
 * 根本不触发，键盘用户也用不了——上/下移按钮既是触屏与键盘的唯一入口，
 * 也是拖拽失手时的兜底。这也是本方案不做"侧栏内长按拖拽"的同一个理由：
 * 窄屏侧栏是抽屉，长按拖拽要和纵向滚动、抽屉滑动关闭抢同一串触摸事件。
 */
function NavOrderGroup() {
  const t = useTranslations();
  const { savedPrefs, savePrefs, setPreview, loading } = useUiPrefs();
  const items = useVisibleNavItems();
  // 还装着的插件网页项（含没加到侧边栏的）：保存时据此清掉已卸载插件留下的 id
  const { apps } = usePluginApps();
  const knownAppIds = useMemo(
    () =>
      apps === null
        ? null
        : new Set(apps.flatMap((app) => app.entries.map((_, index) => appNavId(app.id, index)))),
    [apps],
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useMessageState();
  // 拖拽中的行下标；null = 没在拖
  const [dragIndex, setDragIndex] = useState<number | null>(null);

  // 依赖用拼接后的字符串而不是数组本身：items 每次渲染都是新数组（filter 的结果），
  // 直接进依赖会让下面的 useEffect 每帧都把草稿重置一遍
  const itemsKey = items.map((item) => item.id).join("|");
  const orderKey = savedPrefs.nav.order.join("|");
  const savedOrder = useMemo(
    () => applyNavOrder(items, savedPrefs.nav.order).map((item) => item.id),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [itemsKey, orderKey],
  );
  const defaultOrder = useMemo(
    () => items.map((item) => item.id),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [itemsKey],
  );
  const [draft, setDraft] = useState(savedOrder);
  // 移出侧边栏的插件网页项（内置项不能移出，docs/design/plugin-web-pages.md §4.2）
  const savedHidden = useMemo(() => savedPrefs.nav.hidden ?? [], [savedPrefs.nav.hidden]);
  const [hiddenDraft, setHiddenDraft] = useState<string[]>(savedHidden);

  // 已保存值变化（首次拉取完成 / 保存成功）时把草稿对齐到最新落库值
  useEffect(() => setDraft(savedOrder), [savedOrder]);
  useEffect(() => setHiddenDraft(savedHidden), [savedHidden]);
  // 离开外观分区时撤销未保存的预览，侧栏顺序回到已保存状态
  useEffect(() => () => setPreview(null), [setPreview]);

  const byId = new Map(items.map((item) => [item.id, item]));
  const rows = draft.map((id) => byId.get(id)).filter((item) => item != null);

  /** 顺序落到草稿并即时预览（未落库）。不可见项的 id 在这里一并保留。 */
  const apply = (nextOrder: string[], nextHidden: string[] = hiddenDraft) => {
    setDraft(nextOrder);
    setHiddenDraft(nextHidden);
    setPreview({
      ...savedPrefs,
      nav: { order: mergeNavOrder(nextOrder, savedPrefs.nav.order), hidden: nextHidden },
    });
  };

  const toggleHidden = (id: string) =>
    apply(
      draft,
      hiddenDraft.includes(id) ? hiddenDraft.filter((h) => h !== id) : [...hiddenDraft, id],
    );

  const move = (from: number, to: number) => {
    if (to < 0 || to >= draft.length || from === to) return;
    const next = [...draft];
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    apply(next);
  };

  const save = async (nextOrder: string[]) => {
    setBusy(true);
    setError(null);
    try {
      await savePrefs({
        ...savedPrefs,
        nav: {
          order: pruneAppNavIds(mergeNavOrder(nextOrder, savedPrefs.nav.order), knownAppIds),
          hidden: pruneAppNavIds(hiddenDraft, knownAppIds),
        },
      });
    } catch (err) {
      setError(err instanceof HttpError ? err.message : { key: "settings.appearance.saveFailedGeneral" });
    } finally {
      setBusy(false);
    }
  };

  /** 恢复默认：存空列表而不是存一份"恰好等于默认"的顺序——这样将来默认顺序
   *  调整、或新增导航入口时，没自定义过的人自动跟随新的默认排布。 */
  const reset = () => {
    setDraft(defaultOrder);
    setHiddenDraft([]);
    setPreview({ ...savedPrefs, nav: { order: [], hidden: null } });
    setBusy(true);
    setError(null);
    savePrefs({ ...savedPrefs, nav: { order: [], hidden: null } })
      .catch((err) => setError(err instanceof HttpError ? err.message : { key: "settings.appearance.saveFailedGeneral" }))
      .finally(() => setBusy(false));
  };

  const dirty =
    !sameNavOrder(draft, savedOrder) || !sameNavOrder([...hiddenDraft].sort(), [...savedHidden].sort());
  const isDefault = sameNavOrder(draft, defaultOrder) && hiddenDraft.length === 0;
  const disabled = loading || busy;

  return (
    // 页签名就是标题：页签下直接是说明 + 行组，不再套同名小节
    <div>
      <p className="mb-3 px-1 text-sub leading-5 text-[var(--text-muted)]">
        {t("settings.appearance.navHint")}
      </p>
      <div className="overflow-hidden rounded-xl">
        <SettingsList>
          <ul className="divide-y divide-[var(--line)]">
            {rows.map((item, index) => {
              const Icon = item.icon;
              const removable = isAppNavId(item.id);
              const hidden = removable && hiddenDraft.includes(item.id);
              return (
                <li
                  key={item.id}
                  draggable={!disabled}
                  onDragStart={() => setDragIndex(index)}
                  onDragEnd={() => setDragIndex(null)}
                  // 拖到哪就换到哪（跟手实时重排），而不是松手才生效：
                  // 侧栏预览同步跟着变，所见即所得
                  onDragEnter={() => {
                    if (dragIndex == null || dragIndex === index) return;
                    move(dragIndex, index);
                    setDragIndex(index);
                  }}
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => e.preventDefault()}
                  className={`flex items-center gap-3 px-4 py-2.5 transition ${
                    dragIndex === index ? "bg-white/[0.1] opacity-60" : ""
                  } ${disabled ? "opacity-50" : "cursor-grab active:cursor-grabbing"}`}
                >
                  <GripIcon className="size-4 shrink-0 text-[var(--text-faint)]" />
                  <Icon
                    className={`size-[18px] shrink-0 text-[var(--text-muted)] ${hidden ? "opacity-40" : ""}`}
                  />
                  <span
                    className={`flex-1 truncate text-ui font-medium ${
                      hidden ? "text-[var(--text-faint)]" : "text-[var(--text)]"
                    }`}
                  >
                    {item.label}
                    {hidden && <span className="ml-2 text-caption font-normal">{t("settings.appearance.removed")}</span>}
                  </span>
                  {removable && (
                    <button
                      type="button"
                      disabled={disabled}
                      onClick={() => toggleHidden(item.id)}
                      className="shrink-0 rounded-md px-2 py-1 text-caption text-[var(--text-muted)] transition hover:bg-[var(--glass-fill-hover)] hover:text-[var(--text)] disabled:opacity-25"
                    >
                      {hidden ? t("settings.appearance.restoreNav") : t("common.remove")}
                    </button>
                  )}
                  <span className="tnum shrink-0 text-caption text-[var(--text-faint)]">
                    {index + 1}
                  </span>
                  <div className="flex shrink-0 items-center gap-1">
                    <MoveButton
                      label={t("settings.appearance.moveUp", { item: item.label })}
                      disabled={disabled || index === 0}
                      up
                      onClick={() => move(index, index - 1)}
                    />
                    <MoveButton
                      label={t("settings.appearance.moveDown", { item: item.label })}
                      disabled={disabled || index === rows.length - 1}
                      onClick={() => move(index, index + 1)}
                    />
                  </div>
                </li>
              );
            })}
          </ul>

          <DraftFooter
            hint={dirty ? t("settings.appearance.navPreviewHint") : t("settings.appearance.savedHint")}
            error={error}
            busy={busy}
            resetDisabled={disabled || isDefault}
            saveDisabled={disabled || !dirty}
            onReset={reset}
            onSave={() => void save(draft)}
          />
        </SettingsList>
      </div>
    </div>
  );
}

/**
 * 「预览草稿 → 保存」类设置的页脚（界面质感、导航顺序共用），样式对齐 SettingsCard
 * 的页脚：左边提示当前是预览还是已保存，右边「恢复默认」与唯一的提交按钮。
 * 拖滑杆、拖排序是连续调节，逐次即存会把半途的值同步到所有设备，所以保留显式保存。
 */
function DraftFooter({
  hint,
  error,
  busy,
  resetDisabled,
  saveDisabled,
  onReset,
  onSave,
}: {
  hint: string;
  error: string | null;
  busy: boolean;
  resetDisabled: boolean;
  saveDisabled: boolean;
  onReset: () => void;
  onSave: () => void;
}) {
  const t = useTranslations();
  return (
    <div className="bg-black/20 px-4 py-2.5">
      {error && <p className="pb-2 text-sub text-[var(--danger)]">{error}</p>}
      <div className="flex min-h-8 items-center justify-between gap-3">
        <p className="min-w-0 text-caption leading-5 text-[var(--text-faint)]">{hint}</p>
        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={onReset}
            disabled={resetDisabled}
            className={SETTINGS_BUTTON_CLASS}
          >
            {t("settings.appearance.restoreDefaults")}
          </button>
          <button
            type="button"
            onClick={onSave}
            disabled={saveDisabled}
            className={SETTINGS_PRIMARY_BUTTON_CLASS}
          >
            {busy ? t("settings.appearance.saving") : t("common.save")}
          </button>
        </div>
      </div>
    </div>
  );
}

/** 上/下移一格。触屏与键盘用户改序**只能**靠它——HTML5 拖放在触屏上不触发。 */
function MoveButton({
  label,
  up = false,
  disabled,
  onClick,
}: {
  label: string;
  up?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
      // 窄屏放大到 44px（iOS HIG 最小可点目标）：触屏上 HTML5 拖放根本不触发，
      // 这两颗键是触屏用户改序的唯一入口，不能按普通图标键的密度做
      className="glass-row !size-8 justify-center !p-0 disabled:opacity-25 max-md:!size-11"
    >
      <ChevronDownIcon className={`size-4 ${up ? "rotate-180" : ""}`} />
    </button>
  );
}

/** 一行滑杆：标题 + 当前值 + 两端刻度提示。默认量程 0~100、以 % 展示；
 *  非百分比量（如厚度的 px 值）传 min/max 自定量程、unit 传空串展示裸数值。 */
function SliderRow({
  label,
  hint,
  minLabel,
  maxLabel,
  min = 0,
  max = 100,
  unit = "%",
  value,
  disabled,
  onChange,
}: {
  label: string;
  hint: string;
  minLabel: string;
  maxLabel: string;
  min?: number;
  max?: number;
  unit?: string;
  value: number;
  disabled?: boolean;
  onChange: (value: number) => void;
}) {
  return (
    <div className="px-4 py-3.5">
      <div className="flex items-baseline justify-between">
        <p className="text-body font-medium text-[var(--text)]">{label}</p>
        <span className="tnum text-sub text-[var(--text-muted)]">
          {value}
          {unit}
        </span>
      </div>
      <p className="mt-0.5 text-caption text-[var(--text-faint)]">{hint}</p>
      <div className="mt-2.5 flex items-center gap-3">
        <span className="w-10 shrink-0 text-right text-caption text-[var(--text-faint)]">
          {minLabel}
        </span>
        <input
          type="range"
          min={min}
          max={max}
          step={1}
          value={value}
          disabled={disabled}
          aria-label={label}
          onChange={(e) => onChange(Number(e.target.value))}
          className="range-glass flex-1"
        />
        <span className="w-10 shrink-0 text-caption text-[var(--text-faint)]">{maxLabel}</span>
      </div>
    </div>
  );
}

/**
 * 背景画廊瓷砖：小尺寸缩略图 + 底部标签。
 * 当前生效项带银色高亮环 + 右上角对勾徽标（对齐 macOS 壁纸画廊的选中态），
 * 点击非选中项即切换；可删除的瓷砖（图库自定义图）hover 时左上角浮出 × 按钮。
 *
 * 结构上瓷砖本体是 div[role=button] 而非 <button>：删除 × 是内嵌的真按钮，
 * HTML 不允许 button 嵌套 button（会导致水合告警与不可预期的点击行为）。
 */
function BackdropTile({
  src,
  label,
  active,
  disabled = false,
  onSelect,
  onDelete,
}: {
  src: string;
  label: string;
  active: boolean;
  disabled?: boolean;
  onSelect?: () => void;
  onDelete?: () => void;
}) {
  const t = useTranslations();
  const selectable = !active && !disabled;
  return (
    <div className={`group/tile w-[120px] shrink-0 ${disabled && !active ? "opacity-50" : ""}`}>
      <div
        role="button"
        tabIndex={selectable ? 0 : -1}
        aria-label={t("settings.appearance.useBackdrop", { label })}
        aria-disabled={!selectable}
        onClick={selectable ? onSelect : undefined}
        onKeyDown={(e) => {
          if (selectable && (e.key === "Enter" || e.key === " ")) {
            e.preventDefault();
            onSelect?.();
          }
        }}
        className={`relative block h-[68px] w-[120px] overflow-hidden rounded-lg border outline-none transition focus-visible:ring-2 focus-visible:ring-[var(--accent-ring)] ${
          active
            ? "cursor-default border-transparent ring-2 ring-[var(--accent)] shadow-[0_6px_20px_-6px_rgba(180,198,230,0.35)]"
            : "cursor-pointer border-white/[0.14] group-hover/tile:border-white/[0.35]"
        }`}
      >
        <img
          src={src}
          alt={t("settings.appearance.backdropThumbnail", { label })}
          loading="lazy"
          decoding="async"
          /* object-top：同大预览，与真实背景同一锚点，挑图时看到的就是铺上去的样子 */
          className="h-full w-full object-cover object-top"
        />
        {active && (
          <span className="absolute right-1.5 top-1.5 flex size-[18px] items-center justify-center rounded-full bg-[var(--accent-strong)] text-[#141821] shadow">
            <CheckIcon className="size-3" />
          </span>
        )}
        {onDelete && !disabled && (
          <button
            type="button"
            aria-label={t("settings.appearance.deleteBackdrop", { label })}
            onClick={(e) => {
              // 阻止冒泡到瓷砖本体的「点选切换」
              e.stopPropagation();
              onDelete();
            }}
            className="absolute left-1.5 top-1.5 hidden size-[18px] items-center justify-center rounded-full bg-black/60 text-white/90 backdrop-blur transition-colors hover:bg-[var(--danger-solid)] hover:text-white group-hover/tile:flex"
          >
            <XIcon className="size-3" />
          </button>
        )}
      </div>
      <span
        className={`text-on-image mt-1.5 block truncate text-center text-caption ${
          active ? "font-semibold text-[var(--text)]" : "text-[var(--text-muted)]"
        }`}
      >
        {label}
      </span>
    </div>
  );
}

/* —— 其它分区：通用骨架（含真实液态玻璃开关，展示 WebGL 控件） —— */
function GenericSection({ sectionId }: { sectionId: string }) {
  const t = useTranslations();
  const { backdrop } = useBackdrop();
  const toggles = [t("settings.placeholder.enableModule"), t("settings.placeholder.auditLog")];

  return (
    <div className="space-y-5">
      <SettingsSection title={t("settings.placeholder.preferences")}>
        <div className="css-glass divide-y divide-white/[0.055] !rounded-2xl">
          {toggles.map((label, i) => (
            <div
              key={label}
              className="flex items-center justify-between gap-4 px-5 py-3.5"
            >
              <span className="text-body font-medium text-[var(--text)]">{label}</span>
              {/* LiquidGlassButton 本质是一个真实 WebGL 的开关控件 */}
              <LiquidGlassButton
                backgroundImage={backdrop}
                variant="dark"
                defaultChecked={i === 0}
                aria-label={label}
                className="!min-h-0 !w-auto !bg-transparent !p-0"
              >
                <span className="sr-only">{label}</span>
              </LiquidGlassButton>
            </div>
          ))}
        </div>
      </SettingsSection>

      <p className="text-sub leading-6 text-[var(--text-faint)]">
        {t("settings.placeholder.description", { section: sectionId })}
      </p>
    </div>
  );
}
