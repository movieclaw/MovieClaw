package io.movieclaw.android.feature.subscriptions

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.ui.draw.alpha
import io.movieclaw.android.core.designsystem.Accent
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.zIndex
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import io.movieclaw.android.core.designsystem.Danger
import io.movieclaw.android.core.designsystem.FeedbackTone
import io.movieclaw.android.core.designsystem.LineSoft
import io.movieclaw.android.core.designsystem.LocalFeedback
import io.movieclaw.android.core.designsystem.McMetrics
import io.movieclaw.android.core.designsystem.McNavButton
import io.movieclaw.android.core.designsystem.McNotice
import io.movieclaw.android.core.designsystem.McType
import io.movieclaw.android.core.designsystem.Ok
import io.movieclaw.android.core.designsystem.RemoteImage
import io.movieclaw.android.core.designsystem.Success
import io.movieclaw.android.core.designsystem.TextFaint
import io.movieclaw.android.core.designsystem.TextMuted
import io.movieclaw.android.core.designsystem.TextPrimary
import io.movieclaw.android.core.designsystem.Bg
import io.movieclaw.android.core.designsystem.Warn
import io.movieclaw.android.core.model.SubActivityView
import io.movieclaw.android.core.model.TrackingStateRequest
import io.movieclaw.android.core.model.WantedView
import io.movieclaw.android.core.network.ApiFactory
import io.movieclaw.android.core.network.dataOrThrow
import io.movieclaw.android.core.network.friendlyMessage
import io.movieclaw.android.core.session.SessionRepository
import io.movieclaw.android.i18n.MobileStrings
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

/* 订阅详情（iOS SubscriptionDetailView 同构）：
   摘要卡（四段收录进度条 + 图例）→ 操作行（立即搜索/手动选种/更多）
   → 追踪明细（按季）→ 排查记录；⋯ 菜单：调整订阅/洗一轮版/自动续订/规则组/暂停追踪/取消订阅 */

data class SubDetailState(
    val loading: Boolean = true,
    val error: String? = null,
    val busy: Boolean = false,
    val sub: io.movieclaw.android.core.model.SubscriptionView? = null,
    val wanted: List<WantedView> = emptyList(),
    val activities: List<SubActivityView> = emptyList(),
    /** 在途种子的实时下载快照（按 info_hash 索引；5 秒轮询，无在途时为零请求） */
    val downloads: Map<String, io.movieclaw.android.core.model.SubscriptionDownloadView> = emptyMap(),
    /** 「这次先下原版」之后追问看不看得懂这种语言（只问管理员） */
    val askUnderstood: io.movieclaw.android.core.model.SmartSubtitleView? = null,
)

@HiltViewModel
class SubscriptionDetailViewModel @Inject constructor(
    savedStateHandle: SavedStateHandle,
    private val apiFactory: ApiFactory,
    private val repository: SessionRepository,
) : ViewModel() {

    val id: Long = savedStateHandle.get<String>("subscriptionId")?.toLongOrNull() ?: -1

    private val _ui = MutableStateFlow(SubDetailState())
    val ui = _ui.asStateFlow()

    val origin: String? get() = repository.ui.value.origin

    private val _notice = MutableStateFlow<McNotice?>(null)
    val notice = _notice.asStateFlow()

    private var pollJob: kotlinx.coroutines.Job? = null

    init { load() }

    fun load() {
        viewModelScope.launch {
            val origin = origin
            if (origin == null) { _ui.update { it.copy(loading = false, error = MobileStrings.subsCommonNotConnectedToServer()) }; return@launch }
            _ui.update { it.copy(loading = true, error = null) }
            try {
                val api = apiFactory.forOrigin(origin)
                val sub = api.subscription(id).dataOrThrow()
                val acts = runCatching { api.subscriptionActivities(id, 50).dataOrThrow() }.getOrDefault(emptyList())
                _ui.update { it.copy(loading = false, sub = sub, wanted = sub.wanted, activities = acts) }
                // 在途下载的实时进度：有在途工单时才起轮询（同 iOS `.polling(every: 5)` +
                // `if hasInFlight` 的门控），进页先立刻拉一次，别等满一个周期
                if (hasInFlight()) {
                    refreshDownloads()
                    startPolling()
                } else {
                    stopPolling()
                }
            } catch (e: Exception) {
                _ui.update { it.copy(loading = false, error = friendlyMessage(e)) }
            }
        }
    }

    /** 有单元锚定了种子且还没入库 = 有在途投递（iOS `hasInFlight` 同口径） */
    private fun hasInFlight(): Boolean =
        _ui.value.wanted.any { it.infoHash != null && it.importedAt == null }

    /** 纯读快照：只给进度/速度/剩余时间，成员拿到的种子名与下载器名是空的 */
    fun refreshDownloads() {
        viewModelScope.launch {
            val origin = origin ?: return@launch
            if (!hasInFlight()) return@launch
            runCatching { apiFactory.forOrigin(origin).activeDownloads(id).dataOrThrow() }
                .onSuccess { list ->
                    _ui.update { it.copy(downloads = list.associateBy { d -> d.infoHash }) }
                }
        }
    }

    private fun startPolling() {
        if (pollJob?.isActive == true) return
        pollJob = viewModelScope.launch {
            while (true) {
                kotlinx.coroutines.delay(5_000)
                if (!hasInFlight()) break
                refreshDownloads()
            }
        }
    }

    private fun stopPolling() {
        pollJob?.cancel()
        pollJob = null
        _ui.update { it.copy(downloads = emptyMap()) }
    }

    override fun onCleared() {
        pollJob?.cancel()
        super.onCleared()
    }

    private fun act(onDone: (() -> Unit)? = null, block: suspend (io.movieclaw.android.core.api.McApi) -> String) {
        viewModelScope.launch {
            val origin = origin ?: return@launch
            _ui.update { it.copy(busy = true) }
            try {
                val msg = block(apiFactory.forOrigin(origin))
                _notice.value = McNotice(msg)
                load()
                onDone?.invoke()
            } catch (e: Exception) {
                _notice.value = McNotice(friendlyMessage(e), FeedbackTone.Error)
            } finally {
                _ui.update { it.copy(busy = false) }
            }
        }
    }

    fun searchNow() = act { api ->
        api.searchMissingResources(id)
        MobileStrings.subsDetailNoticeRequeuedSearch()
    }

    // ── 管理态用到的数据（规则组、选季） ──

    private val _ruleSets = MutableStateFlow<List<io.movieclaw.android.core.model.RuleSetView>>(emptyList())
    val ruleSets = _ruleSets.asStateFlow()

    fun loadRuleSets() {
        // 规则组只有超管可读（`GET /rule-sets` 是 require_admin）：成员别打这一枪
        // （member-permissions-v2 §3.7；成员洗版沿用订阅当前的规则组）
        if (!io.movieclaw.android.core.session.Permissions.of(repository.ui.value.session).canManageSubscriptions) return
        viewModelScope.launch {
            val origin = origin ?: return@launch
            runCatching { apiFactory.forOrigin(origin).ruleSets().dataOrThrow() }
                .onSuccess { list -> _ruleSets.value = list }
        }
    }

    /** 调整订阅（换选季）：`PATCH /subscriptions/{id}`，只带要改的字段 */
    fun updateSeasons(seasons: List<Int>) = act { api ->
        api.updateSubscription(
            id,
            kotlinx.serialization.json.buildJsonObject {
                put("selected_seasons", kotlinx.serialization.json.JsonArray(seasons.sorted().map { kotlinx.serialization.json.JsonPrimitive(it) }))
            },
        )
        MobileStrings.subsDetailNoticeSeasonsUpdated()
    }

    /** 更换规则组：同上，只带 rule_set_id（超管专属；成员这一层后端也会拒） */
    fun updateRuleSet(ruleSetId: Long) = act { api ->
        api.updateSubscription(
            id,
            kotlinx.serialization.json.buildJsonObject {
                put("rule_set_id", kotlinx.serialization.json.JsonPrimitive(ruleSetId))
            },
        )
        MobileStrings.subsDetailNoticeRuleSetChanged()
    }

    /** 洗版：成员不带 rule_set_id（服务端会忽略非超管传来的组，沿用订阅当前的） */
    fun upgradeRun(ruleSetId: Long? = null) = act { api ->
        api.upgradeRun(id, io.movieclaw.android.core.model.UpgradeRunPayload(ruleSetId))
        MobileStrings.subsDetailNoticeUpgradeStarted()
    }

    fun setFollowFuture(v: Boolean) = act { api ->
        api.setFollowFuture(id, io.movieclaw.android.core.model.FollowFutureRequest(v))
        if (v) MobileStrings.subsDetailNoticeAutoRenewOn() else MobileStrings.subsDetailNoticeAutoRenewOff()
    }

    fun setTracking(paused: Boolean) = act { api ->
        api.setTrackingState(id, TrackingStateRequest(if (paused) "paused" else "active"))
        if (paused) MobileStrings.subsDetailNoticeTrackingPaused() else MobileStrings.subsDetailNoticeTrackingResumed()
    }

    fun unsubscribe(onDone: () -> Unit) = act(onDone = onDone) { api ->
        api.deleteSubscription(id)
        // 列表页在另一个导航目标里，不会自己重建：发个信号让它重新拉一次
        // （否则"取消后返回卡片还在，冷启动才消失"）
        SubscriptionEvents.notifyChanged()
        MobileStrings.subsDetailNoticeUnsubscribed()
    }

    fun consumeNotice() { _notice.value = null }

    /** 智能等待：立即下载某个候选（含「这次先下原版」）或延长等待；成功或冲突都重新读取 */
    fun changeSmartWait(wanted: WantedView, candidateKey: String? = null, extendSeconds: Int? = null) {
        val awaiting = wanted.selectionState?.text("reason")?.endsWith("awaiting_subtitles") == true
        viewModelScope.launch {
            val origin = origin ?: return@launch
            _ui.update { it.copy(busy = true) }
            runCatching {
                apiFactory.forOrigin(origin).changeSmartWait(
                    id, wanted.id,
                    io.movieclaw.android.core.model.SmartWaitPayload(wanted.selectionVersion, extendSeconds, candidateKey),
                ).dataOrThrow()
            }
                .onSuccess {
                    val subtitle = _ui.value.sub?.smartSubtitle
                    val admin = io.movieclaw.android.core.session.Permissions.of(repository.ui.value.session).isAdmin
                    if (candidateKey != null && awaiting && admin && subtitle != null && !subtitle.understood) {
                        _ui.update { it.copy(askUnderstood = subtitle) }
                    }
                }
                .onFailure { e -> _notice.value = McNotice(friendlyMessage(e), FeedbackTone.Error) }
            _ui.update { it.copy(busy = false) }
            load()
        }
    }

    fun dismissUnderstood() = _ui.update { it.copy(askUnderstood = null) }

    /** 「看得懂」：把这种语言加进看得懂的语言，以后同语言作品直接下原版 */
    fun markUnderstood() {
        val subtitle = _ui.value.askUnderstood ?: return
        _ui.update { it.copy(askUnderstood = null) }
        act { api ->
            val memory = api.smartMemory().dataOrThrow()
            api.updateSmartMemory(io.movieclaw.android.core.model.SmartMemoryPatch(memory.revision, subtitle.language, true)).dataOrThrow()
            MobileStrings.subsDetailNoticeLanguageMarkedUnderstood(subtitle.languageLabel)
        }
    }
}

@Composable
fun SubscriptionDetailScreen(
    onBack: () -> Unit,
    /** 「手动选种」：带订阅标题与类型进搜索页的收窄分类手动选种模式（搜索页把结果投给这条订阅） */
    onOpenSearch: (String, String?) -> Unit = { _, _ -> },
    /**
     * 进页面就跑一轮洗版（详情页 ⋯ 菜单的「洗版…」：iOS `.subscription(id:upgradeRun: true)`）。
     * 订阅加载好之后跑一次，之后用户自己再点菜单里的洗版不受影响。
     */
    autoUpgradeRun: Boolean = false,
    vm: SubscriptionDetailViewModel = hiltViewModel(),
) {
    val state by vm.ui.collectAsStateWithLifecycle()
    val ruleSets by vm.ruleSets.collectAsStateWithLifecycle()
    val feedback = LocalFeedback.current
    var menuOpen by remember { mutableStateOf(false) }
    var cancelOpen by remember { mutableStateOf(false) }
    val sub = state.sub

    LaunchedEffect(autoUpgradeRun, sub?.id) {
        if (autoUpgradeRun && sub != null) vm.upgradeRun()
    }

    LaunchedEffect(vm) {
        vm.notice.collect { n ->
            if (n != null) {
                feedback.show(n)
                vm.consumeNotice()
            }
        }
    }

    @OptIn(androidx.compose.ui.ExperimentalComposeUiApi::class)
    val exposeTags = Modifier.semantics { testTagsAsResourceId = true }
    Box(Modifier.fillMaxSize().background(Bg).then(exposeTags)) {
        if (sub != null) {
            // 调整类动作（立即搜索 / 手动选种）只给发起人与超管——后端按同一口径下发
            // `can_manage`，只关注的成员只剩取消关注（member-permissions-v2 §3.7；授权仍以服务端校验为准）。
            // 手动选种另需「订阅 + 资源搜索 + 一键下载」三项能力。
            val permissions = io.movieclaw.android.core.session.LocalPermissions.current
            val canTune = permissions.canSubscribe && sub.canManage
            SubscriptionDetailContent(
                sub = sub,
                wanted = state.wanted,
                activities = state.activities,
                downloads = state.downloads,
                origin = vm.origin,
                busy = state.busy,
                showSearchNow = canTune && sub.progress.wanted > 0 && sub.status != "paused",
                showManual = permissions.canGrabForSubscription && canTune &&
                    (sub.progress.wanted > 0 || state.wanted.any { it.upgrade != null }),
                showMore = permissions.canSubscribe || permissions.canManageSubscriptions,
                onBack = onBack,
                onSearchNow = { vm.searchNow() },
                onManual = { onOpenSearch(sub.media.title, sub.media.kind) },
                onMore = { menuOpen = true },
                smartActionable = canTune && sub.status == "active" && sub.smartStatus == "active",
                onSmartDownload = { w, key -> vm.changeSmartWait(w, candidateKey = key) },
                onSmartExtend = { w, seconds -> vm.changeSmartWait(w, extendSeconds = seconds) },
            )
            state.askUnderstood?.let { subtitle ->
                androidx.compose.material3.AlertDialog(
                    onDismissRequest = { vm.dismissUnderstood() },
                    title = { Text(MobileStrings.subsDetailAskUnderstoodTitle(subtitle.languageLabel)) },
                    text = { Text(MobileStrings.subsDetailAskUnderstoodBody(subtitle.languageLabel)) },
                    confirmButton = { TextButton(onClick = { vm.markUnderstood() }) { Text(MobileStrings.subsDetailIUnderstand(), color = TextPrimary) } },
                    dismissButton = { TextButton(onClick = { vm.dismissUnderstood() }) { Text(MobileStrings.subsDetailJustThisTime(), color = TextMuted) } },
                )
            }
        } else {
            Column(Modifier.fillMaxSize()) {
                Row(Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 12.dp, vertical = 6.dp)) {
                    McNavButton(icon = Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = MobileStrings.subsCommonBack(), onClick = onBack)
                }
                when {
                    state.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator(color = TextMuted)
                    }
                    state.error != null -> Column(Modifier.padding(24.dp)) {
                        Text(state.error!!, color = TextMuted)
                        Spacer(Modifier.height(8.dp))
                        TextButton(onClick = { vm.load() }) { Text(MobileStrings.subsCommonRetry(), color = TextPrimary) }
                    }
                }
            }
        }

        // ── 更多：底部抽屉（网页移动端就是底部弹出，不是右上角下拉） ──
        if (menuOpen && sub != null) {
            var pickSeasons by remember { mutableStateOf(false) }
            var pickRule by remember { mutableStateOf(false) }
            if (pickSeasons) {
                val current = sub.selectedSeasons.toSet()
                var chosen by remember { mutableStateOf(current) }
                SeasonPickerSheet(
                    title = MobileStrings.subsDetailAdjustSeasonsTitle(),
                    seasons = (sub.seasonCollection.map { it.seasonNumber } + sub.selectedSeasons).distinct().sorted(),
                    selected = chosen,
                    onToggle = { n -> chosen = if (n in chosen) chosen - n else chosen + n },
                    onConfirm = { vm.updateSeasons(chosen.toList()); pickSeasons = false; menuOpen = false },
                    onDismiss = { pickSeasons = false },
                )
            } else if (pickRule) {
                RuleSetPickerSheet(
                    ruleSets = ruleSets,
                    currentId = sub.ruleSetId,
                    onPick = { rid -> vm.updateRuleSet(rid); pickRule = false; menuOpen = false },
                    onDismiss = { pickRule = false },
                )
            } else {
                val permissions = io.movieclaw.android.core.session.LocalPermissions.current
                ManageSheet(
                    followFuture = if (sub.media.kind == "movie") null else sub.followFuture,
                    paused = sub.status == "paused",
                    completed = sub.status == "completed",
                    canTune = permissions.canSubscribe && sub.canManage,
                    canManage = permissions.canManageSubscriptions,
                    onAdjust = { pickSeasons = true },
                    onUpgradeRun = { vm.upgradeRun(); menuOpen = false },
                    onToggleFollowFuture = { vm.setFollowFuture(!sub.followFuture); menuOpen = false },
                    onSwitchRule = {
                        vm.loadRuleSets()
                        pickRule = true
                    },
                    // 参数是**目标**状态：已暂停 → 恢复（以前传的是当前状态，暂停的订阅点「恢复追踪」又被暂停一次）
                    onTogglePause = { vm.setTracking(paused = sub.status != "paused"); menuOpen = false },
                    onRemove = { menuOpen = false; cancelOpen = true },
                    onDismiss = { menuOpen = false },
                )
            }
        }

        // ── 取消订阅确认 ──
        if (cancelOpen && sub != null) {
            AlertDialog(
                onDismissRequest = { cancelOpen = false },
                containerColor = Color(0xFF1E212B),
                title = { Text(MobileStrings.subsCommonUnsubscribe(), color = TextPrimary) },
                text = {
                    Text(
                        MobileStrings.subsDetailConfirmUnsubscribeBody(sub.media.title),
                        color = TextMuted, fontSize = 14.sp,
                    )
                },
                confirmButton = {
                    TextButton(onClick = { cancelOpen = false; vm.unsubscribe { onBack() } }) {
                        Text(MobileStrings.subsCommonUnsubscribe(), color = Danger)
                    }
                },
                dismissButton = { TextButton(onClick = { cancelOpen = false }) { Text(MobileStrings.subsDetailNotNow(), color = TextPrimary) } },
            )
        }
    }
}

/** 「S1E2」/「S1」/「全片」（电影为 0/0）；SP 用两位补零口径同 iOS */
internal fun unitLabel(unit: WantedView): String {
    if (unit.seasonNumber == 0 && unit.episodeNumber == 0) return MobileStrings.subsDetailFullMovieUnit()
    if (unit.episodeNumber == 0) return if (unit.seasonNumber == 0) "SP" else "S${unit.seasonNumber}"
    return "S${unit.seasonNumber}E${unit.episodeNumber}"
}

/**
 * 在途下载一行进度说明 —— 口径照 iOS `WantedLogic.downloadNote`。
 * 成员拿到的快照里种子名、下载器名与报错原文由服务端置空：出错时没有原文就不叫成员
 * 「去下载器处理」（成员进不了下载器），改为提示由管理员处理（member-permissions-v2 §3.2）。
 */
internal fun downloadNote(d: io.movieclaw.android.core.model.SubscriptionDownloadView): String {
    if (d.state == "missing") return MobileStrings.subsDetailDlMissing()
    val pct = d.progress?.let { "${((it * 100).toInt()).coerceAtLeast(0)}%" } ?: ""
    return when (d.state) {
        "completed" -> MobileStrings.subsDetailDlCompleted()
        "paused" -> MobileStrings.subsDetailDlPaused(pct)
        "error" -> {
            val message = d.errorMessage?.takeIf { it.isNotBlank() }
            if (message == null) {
                MobileStrings.subsDetailDlErrorNeedsAdmin(pct)
            } else {
                MobileStrings.subsDetailDlErrorWithMessage(pct, message)
            }
        }
        "stalled" -> MobileStrings.subsDetailDlStalled(pct)
        else -> {
            val parts = mutableListOf(pct)
            d.dlspeedBytes?.takeIf { it > 0 }?.let { parts += "${io.movieclaw.android.core.designsystem.McFormat.bytes(it)}/s" }
            // 剩余超过 3 天基本就是死种速度：写「速度很慢」，不报「剩余约 1769.4 小时」这种数
            d.etaSeconds?.let { parts += if (it > 72 * 3600) MobileStrings.subsDetailDlVerySlow() else MobileStrings.subsDetailDlEtaRemaining(etaText(it)) }
            if (parts.size == 1) d.sizeBytes?.let { parts += io.movieclaw.android.core.designsystem.McFormat.bytes(it) }
            parts.filter { it.isNotEmpty() }.joinToString(" · ")
        }
    }
}

/** 剩余时间：「45 秒」/「3 分钟」/「1.5 小时」（同 iOS `SubsFormat.duration`） */
private fun etaText(seconds: Long): String = when {
    seconds <= 0 -> "—"
    seconds < 60 -> MobileStrings.subsTimeSeconds(seconds)
    seconds < 3600 -> MobileStrings.subsTimeMinutes(Math.round(seconds / 60.0))
    else -> {
        val hours = seconds / 3600.0
        if (hours == hours.toLong().toDouble()) MobileStrings.subsTimeHoursInt(hours.toLong()) else MobileStrings.subsTimeHoursDecimal(hours)
    }
}

@Composable
private fun MenuRow(text: String, danger: Boolean = false, onClick: () -> Unit) {
    Text(
        text,
        fontSize = 15.sp, color = if (danger) Danger else TextPrimary,
        modifier = Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 12.dp, vertical = 11.dp),
    )
}

/**
 * 「更多」底部抽屉（网页移动端范式）：条目与网页 `SubscriptionManageMenu` 一一对应，
 * 且每一项都真的打接口（此前「调整订阅」「更换规则组」是演示占位）。
 * 调整类动作只给发起人与超管（[canTune]）；「更换规则组」是超管专属（[canManage]）——
 * 只关注的成员只剩「取消订阅」（= 取消关注，服务端 404 之外唯一放行的动作）。
 */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
private fun ManageSheet(
    followFuture: Boolean?,
    paused: Boolean,
    completed: Boolean,
    canTune: Boolean,
    canManage: Boolean,
    onAdjust: () -> Unit,
    onUpgradeRun: () -> Unit,
    onToggleFollowFuture: () -> Unit,
    onSwitchRule: () -> Unit,
    onTogglePause: () -> Unit,
    onRemove: () -> Unit,
    onDismiss: () -> Unit,
) {
    androidx.compose.material3.ModalBottomSheet(
        onDismissRequest = onDismiss,
        containerColor = Color(0xFF15161A),
        contentColor = TextPrimary,
    ) {
        Column(Modifier.fillMaxWidth().padding(bottom = 20.dp)) {
            if (canTune) {
                SheetRow(MobileStrings.subsDetailMenuAdjust(), onClick = onAdjust)
                SheetRow(MobileStrings.subsDetailMenuUpgradeRun(), onClick = onUpgradeRun)
                if (followFuture != null) {
                    SheetRow(if (followFuture) MobileStrings.subsDetailMenuDisableAutoRenew() else MobileStrings.subsDetailMenuEnableAutoRenew(), onClick = onToggleFollowFuture)
                }
            }
            if (canManage) {
                SheetRow(MobileStrings.subsDetailMenuChangeRuleSet(), onClick = onSwitchRule)
            }
            if (canTune) {
                SheetRow(
                    if (paused) MobileStrings.subsDetailMenuResumeTracking() else MobileStrings.subsDetailMenuPauseTracking(),
                    enabled = !completed,
                    onClick = onTogglePause,
                )
            }
            Box(Modifier.fillMaxWidth().height(1.dp).background(Color.White.copy(alpha = 0.07f)))
            SheetRow(MobileStrings.subsCommonUnsubscribe(), danger = true, onClick = onRemove)
        }
    }
}

@Composable
private fun SheetRow(
    label: String,
    enabled: Boolean = true,
    danger: Boolean = false,
    onClick: () -> Unit,
) {
    Text(
        label,
        fontSize = 15.sp,
        color = when {
            !enabled -> TextFaint
            danger -> Danger
            else -> TextPrimary
        },
        modifier = Modifier
            .fillMaxWidth()
            .then(if (enabled) Modifier.clickable(onClick = onClick) else Modifier)
            .padding(horizontal = 20.dp, vertical = 15.dp),
    )
}

/** 调整订阅的选季抽屉：对应网页 `SubscriptionAdjustDialog` 的选季部分 */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
private fun SeasonPickerSheet(
    title: String,
    seasons: List<Int>,
    selected: Set<Int>,
    onToggle: (Int) -> Unit,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
) {
    androidx.compose.material3.ModalBottomSheet(
        onDismissRequest = onDismiss,
        containerColor = Color(0xFF15161A),
        contentColor = TextPrimary,
    ) {
        Column(Modifier.fillMaxWidth().padding(bottom = 20.dp)) {
            Text(title, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(start = 20.dp, bottom = 8.dp))
            if (seasons.isEmpty()) {
                Text(MobileStrings.subsDetailNoSelectableSeasons(), fontSize = 12.sp, color = TextFaint, modifier = Modifier.padding(start = 20.dp))
            }
            seasons.forEach { n ->
                val on = n in selected
                Row(
                    Modifier.fillMaxWidth().clickable { onToggle(n) }.padding(horizontal = 20.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(Modifier.width(22.dp)) {
                        Icon(
                            Icons.Rounded.Check,
                            contentDescription = null,
                            tint = TextPrimary,
                            modifier = Modifier.size(16.dp).alpha(if (on) 1f else 0f),
                        )
                    }
                    Text(if (n == 0) MobileStrings.subsCommonSpecials() else MobileStrings.subsCommonSeasonNumber(n), fontSize = 14.sp)
                }
            }
            Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 6.dp), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = onConfirm) { Text(MobileStrings.subsCommonSave(), color = Accent, fontWeight = FontWeight.Bold) }
            }
        }
    }
}

/** 更换规则组抽屉（`GET /rule-sets` → `PATCH /subscriptions/{id}` 带 rule_set_id） */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
private fun RuleSetPickerSheet(
    ruleSets: List<io.movieclaw.android.core.model.RuleSetView>,
    currentId: Long?,
    onPick: (Long) -> Unit,
    onDismiss: () -> Unit,
) {
    androidx.compose.material3.ModalBottomSheet(
        onDismissRequest = onDismiss,
        containerColor = Color(0xFF15161A),
        contentColor = TextPrimary,
    ) {
        Column(Modifier.fillMaxWidth().padding(bottom = 20.dp)) {
            Text(MobileStrings.subsDetailChangeRuleSetTitle(), fontSize = 15.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.padding(start = 20.dp, bottom = 8.dp))
            if (ruleSets.isEmpty()) {
                CircularProgressIndicator(color = TextMuted, modifier = Modifier.padding(20.dp).size(18.dp))
            }
            ruleSets.forEach { rs ->
                Row(
                    Modifier.fillMaxWidth().clickable { onPick(rs.id) }.padding(horizontal = 20.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(Modifier.width(22.dp)) {
                        Icon(
                            Icons.Rounded.Check,
                            contentDescription = null,
                            tint = TextPrimary,
                            modifier = Modifier.size(16.dp).alpha(if (rs.id == currentId) 1f else 0f),
                        )
                    }
                    Column(Modifier.weight(1f)) {
                        Text(rs.name, fontSize = 14.sp)
                        if (rs.isDefault) Text(MobileStrings.subsDetailDefaultRuleSet(), fontSize = 11.sp, color = TextFaint)
                    }
                }
            }
        }
    }
}
