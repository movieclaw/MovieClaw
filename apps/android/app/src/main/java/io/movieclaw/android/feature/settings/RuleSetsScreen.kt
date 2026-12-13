package io.movieclaw.android.feature.settings

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import io.movieclaw.android.core.designsystem.Accent
import io.movieclaw.android.core.designsystem.Danger
import io.movieclaw.android.core.designsystem.GlassCard
import io.movieclaw.android.core.designsystem.LocalFeedback
import io.movieclaw.android.core.designsystem.McType
import io.movieclaw.android.core.designsystem.TextFaint
import io.movieclaw.android.core.designsystem.TextMuted
import io.movieclaw.android.core.designsystem.TextPrimary
import io.movieclaw.android.core.designsystem.formSheetScroll
import io.movieclaw.android.core.model.RoutingOptionsView
import io.movieclaw.android.core.model.RuleSetPayload
import io.movieclaw.android.core.model.RuleSetView
import io.movieclaw.android.core.model.SmartPreferences
import io.movieclaw.android.core.model.SmartProfilePayload
import io.movieclaw.android.core.model.SmartProfileView
import io.movieclaw.android.core.network.ApiFactory
import io.movieclaw.android.core.network.dataOrThrow
import io.movieclaw.android.core.session.SessionRepository
import io.movieclaw.android.feature.subscriptions.parseRuleSetSpec
import io.movieclaw.android.feature.subscriptions.specSummary
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import javax.inject.Inject
import io.movieclaw.android.core.designsystem.formSheetScroll
import io.movieclaw.android.i18n.MobileStrings

/*
 * 设置 → 订阅规则（规则组；原生页，参照移动网页端 `rule-sets-panel.tsx`）：
 * 列表（名称 / 默认 / 适用范围 / 摘要芯片）+ 编辑器（适用范围、分辨率与片源偏好序、编码、HDR、
 * 平台、制作组、字幕与音轨、免费/H&R、体积与做种、洗版）+ 复制 / 设默认 / 删除。
 */

@HiltViewModel
class RuleSetsViewModel @Inject constructor(
    private val repository: SessionRepository,
    private val apiFactory: ApiFactory,
) : ViewModel() {

    data class Ui(
        val loading: Boolean = true,
        val error: String? = null,
        val list: List<RuleSetView> = emptyList(),
        /** 适用范围选项（电影/剧集类型、国家码、区域预设）；取不到时编辑器只留作品类型 */
        val routing: RoutingOptionsView? = null,
        /** 智能选择：movie / tv 各自一份（null = 还没设置） */
        val smart: Map<String, SmartProfileView?> = emptyMap(),
        val smartLoading: Boolean = true,
    )

    private val _ui = MutableStateFlow(Ui())
    val ui: StateFlow<Ui> = _ui.asStateFlow()
    private fun api() = repository.ui.value.origin?.let { apiFactory.forOrigin(it) }

    init {
        load()
        loadSmart()
        loadRouting()
    }

    fun load() {
        viewModelScope.launch {
            val api = api() ?: run {
                _ui.value = _ui.value.copy(loading = false, error = MobileStrings.setbCommonNotConnected())
                return@launch
            }
            _ui.value = _ui.value.copy(loading = true, error = null)
            runCatching { api.ruleSets().dataOrThrow() }
                .onSuccess { _ui.value = _ui.value.copy(loading = false, list = it) }
                .onFailure { _ui.value = _ui.value.copy(loading = false, error = it.message ?: MobileStrings.setbRulesLoadFailed()) }
        }
    }

    fun loadRouting() {
        viewModelScope.launch {
            val api = api() ?: return@launch
            runCatching { api.routingOptions().dataOrThrow() }
                .onSuccess { _ui.value = _ui.value.copy(routing = it) }
        }
    }

    fun loadSmart() {
        viewModelScope.launch {
            val api = api() ?: run {
                _ui.value = _ui.value.copy(smartLoading = false)
                return@launch
            }
            val movie = runCatching { api.smartProfile("movie").dataOrThrow() }.getOrNull()
            val tv = runCatching { api.smartProfile("tv").dataOrThrow() }.getOrNull()
            _ui.value = _ui.value.copy(
                smart = mapOf("movie" to movie, "tv" to tv),
                smartLoading = false,
            )
        }
    }

    fun saveSmart(kind: String, prefs: SmartPreferences, onDone: (String?) -> Unit) {
        viewModelScope.launch {
            val api = api() ?: return@launch onDone(MobileStrings.setbCommonNotConnected())
            val revision = _ui.value.smart[kind]?.revision ?: 0
            runCatching { api.saveSmartProfile(kind, SmartProfilePayload(revision, prefs)).dataOrThrow() }
                .onSuccess { view ->
                    _ui.value = _ui.value.copy(smart = _ui.value.smart + (kind to view))
                    onDone(null)
                }
                .onFailure { onDone(it.message ?: MobileStrings.setbRulesSaveFailed()) }
        }
    }

    fun save(editingId: Long?, payload: RuleSetPayload, onDone: (String?) -> Unit) {
        viewModelScope.launch {
            val api = api() ?: return@launch onDone(MobileStrings.setbCommonNotConnected())
            runCatching {
                if (editingId == null) api.createRuleSet(payload).dataOrThrow()
                else api.updateRuleSet(editingId, payload).dataOrThrow()
            }.onSuccess { onDone(null); load() }
                .onFailure { onDone(it.message ?: MobileStrings.setbRulesSaveFailed()) }
        }
    }

    fun setDefault(item: RuleSetView, onDone: (String?) -> Unit) {
        viewModelScope.launch {
            val api = api() ?: return@launch onDone(MobileStrings.setbCommonNotConnected())
            runCatching { api.setDefaultRuleSet(item.id).dataOrThrow() }
                .onSuccess {
                    onDone(null)
                    load()
                }
                .onFailure { onDone(it.message ?: MobileStrings.setbRulesDefaultFailed()) }
        }
    }

    fun delete(item: RuleSetView, onDone: (String?) -> Unit) {
        viewModelScope.launch {
            val api = api() ?: return@launch onDone(MobileStrings.setbCommonNotConnected())
            runCatching { api.deleteRuleSet(item.id).dataOrThrow() }
                .onSuccess { _ui.value = _ui.value.copy(list = _ui.value.list.filterNot { it.id == item.id }); onDone(null) }
                .onFailure { onDone(it.message ?: MobileStrings.setbRulesDeleteFailed()) }
        }
    }
}

private val RESOLUTIONS = listOf("2160p", "1080p", "720p")
private val SOURCES: List<Pair<String, String>>
    get() = listOf(
        "remux" to "Remux",
        "blu-ray" to MobileStrings.setbRulesSourceBluray(),
        "web-dl" to "WEB-DL",
        "rip" to MobileStrings.setbRulesSourceRip(),
        "tv" to MobileStrings.setbRulesSourceTv(),
    )
private val CODECS = listOf("H.265" to listOf("x265", "H.265", "HEVC"), "H.264" to listOf("x264", "H.264", "AVC"), "AV1" to listOf("AV1"))
private val HDRS = listOf("DV", "HDR10+", "HDR10", "HLG", "SDR")
// 只能「排除」的 HDR 项：「DV P5」= 只标 DV、没有 HDR10 兼容层的杜比视界（Profile 5），转码会偏色。
// 后端按命名约定与站点标记判定，「只要 P5」没有意义，所以不进三态循环。
private val HDR_BLOCK_ONLY = listOf("DV P5")
private val PLATFORMS: List<Pair<String, String>>
    get() = listOf(
        "netflix" to "Netflix", "disney_plus" to "Disney+", "amazon" to "Prime Video", "hbo_max" to "HBO Max",
        "apple_tv_plus" to "Apple TV+", "hulu" to "Hulu", "paramount_plus" to "Paramount+", "peacock" to "Peacock",
        "iqiyi" to MobileStrings.setbRulesPlatformIqiyi(), "wetv" to MobileStrings.setbRulesPlatformWetv(),
        "youku" to MobileStrings.setbRulesPlatformYouku(), "mangotv" to MobileStrings.setbRulesPlatformMangotv(),
        "bilibili" to MobileStrings.setbRulesPlatformBilibili(), "viu" to "Viu", "crunchyroll" to "Crunchyroll", "hotstar" to "Hotstar",
    )
private val SUB_LANGS: List<Pair<String, String>>
    get() = listOf(
        "zh" to MobileStrings.setbRulesSubChineseAny(),
        "zh-Hans" to MobileStrings.setbRulesSubChineseSimplified(),
        "zh-Hant" to MobileStrings.setbRulesSubChineseTraditional(),
        "en" to MobileStrings.setbRulesSubEnglish(),
    )
private val AUDIO_LANGS: List<Pair<String, String>>
    get() = listOf(
        "cmn" to MobileStrings.setbRulesAudioMandarin(),
        "yue" to MobileStrings.setbRulesAudioCantonese(),
        "ja" to MobileStrings.setbRulesAudioJapanese(),
        "en" to MobileStrings.setbRulesAudioEnglish(),
    )
private val UPGRADE_TARGETS: List<Pair<String, String>>
    get() = listOf(
        "" to MobileStrings.setbRulesUpgradeOff(),
        "web-dl" to MobileStrings.setbRulesUpgradeWeb(),
        "blu-ray" to MobileStrings.setbRulesUpgradeBluray(),
        "remux" to MobileStrings.setbRulesUpgradeRemux(),
    )

private fun JsonObject.strList(key: String): List<String> =
    (this[key] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull } ?: emptyList()

private val JsonPrimitive.contentOrNull: String? get() = if (isString) content else content

private fun JsonObject.boolOf(key: String): Boolean =
    (this[key] as? JsonPrimitive)?.content?.toBooleanStrictOrNull() ?: false

private fun JsonObject.intOf(key: String): Int? =
    (this[key] as? JsonPrimitive)?.content?.toIntOrNull()

/** 编辑草稿：从 JsonObject 解析，保存时只覆盖已知键、其余原样保留（网页端同做法） */
private data class RuleDraft(
    val raw: JsonObject = JsonObject(emptyMap()),
    val name: String = "",
    val kind: String = "",
    val resolutions: List<String> = emptyList(),
    val sources: List<String> = emptyList(),
    val codecs: List<String> = emptyList(),
    val hdrAllow: List<String> = emptyList(),
    val hdrBlock: List<String> = emptyList(),
    val platformsAllow: List<String> = emptyList(),
    val platformsBlock: List<String> = emptyList(),
    val groupsAllow: String = "",
    val groupsBlock: String = "",
    val subs: List<String> = emptyList(),
    val audios: List<String> = emptyList(),
    val freeOnly: Boolean = false,
    val excludeHr: Boolean = false,
    val hrStrict: Boolean = false,
    val minSeeders: String = "",
    val sizeMin: String = "",
    val sizeMax: String = "",
    val upgradeSource: String = "",
    val cutoff: String = "",
    val keepOld: Boolean = false,
    val ladderHdr: Boolean = false,
    /** 适用范围附加维度（同 Web `buildScope`：空维度不生成条件） */
    val regions: List<String> = emptyList(),
    val genres: List<Int> = emptyList(),
) {
    companion object {
        fun from(view: RuleSetView?, copyName: String? = null): RuleDraft {
            val spec = view?.spec ?: JsonObject(emptyMap())
            fun ruleValues(field: String): JsonArray? =
                view?.matchRules?.firstOrNull { it.strValue("field") == field }?.let { it["values"] as? JsonArray }
            val kind = ruleValues("kind")?.firstOrNull()?.strValue().orEmpty()
            val regions = ruleValues("origin_countries")?.mapNotNull { it.strValue() } ?: emptyList()
            val genres = ruleValues("genres")?.mapNotNull { it.strValue()?.toIntOrNull() } ?: emptyList()
            val codecs = spec.strList("video_codecs")
            return RuleDraft(
                raw = spec,
                name = copyName ?: view?.name.orEmpty(),
                kind = kind,
                resolutions = spec.strList("resolutions"),
                sources = spec.strList("media_sources"),
                codecs = codecs,
                hdrAllow = spec.strList("hdr_levels"),
                hdrBlock = spec.strList("hdr_block"),
                platformsAllow = spec.strList("platforms"),
                platformsBlock = spec.strList("platforms_block"),
                groupsAllow = spec.strList("release_groups_allow").joinToString(", "),
                groupsBlock = spec.strList("release_groups_block").joinToString(", "),
                subs = spec.strList("subtitle_languages_require"),
                audios = spec.strList("audio_languages_require"),
                freeOnly = spec.boolOf("free_only"),
                excludeHr = spec.boolOf("exclude_hr"),
                hrStrict = (spec["hr_unknown_policy"] as? JsonPrimitive)?.content == "strict",
                minSeeders = spec.intOf("min_seeders")?.toString().orEmpty(),
                sizeMin = spec.intOf("size_min_mb")?.toString().orEmpty(),
                sizeMax = spec.intOf("size_max_mb")?.toString().orEmpty(),
                upgradeSource = (spec["upgrade_source"] as? JsonPrimitive)?.content.orEmpty(),
                cutoff = (spec["cutoff_resolution"] as? JsonPrimitive)?.content.orEmpty(),
                keepOld = spec.boolOf("upgrade_keep_old"),
                ladderHdr = (spec["upgrade_ladder"] as? JsonArray)?.any { it.jsonPrimitive.content == "hdr" } == true,
                regions = regions,
                genres = genres,
            )
        }
    }

    fun spec(): JsonObject {
        val map = raw.toMutableMap()
        fun put(key: String, value: kotlinx.serialization.json.JsonElement?) {
            if (value == null) map.remove(key) else map[key] = value
        }
        fun arr(list: List<String>): JsonArray? = if (list.isEmpty()) null else JsonArray(list.map { JsonPrimitive(it) })
        put("resolutions", arr(resolutions))
        put("media_sources", arr(sources))
        put("video_codecs", arr(codecs))
        put("hdr_levels", arr(hdrAllow))
        put("hdr_block", arr(hdrBlock))
        put("platforms", arr(platformsAllow))
        put("platforms_block", arr(platformsBlock))
        put("release_groups_allow", arr(groupsAllow.split(',', ' ').map { it.trim() }.filter { it.isNotEmpty() }))
        put("release_groups_block", arr(groupsBlock.split(',', ' ').map { it.trim() }.filter { it.isNotEmpty() }))
        put("subtitle_languages_require", arr(subs))
        put("audio_languages_require", arr(audios))
        put("free_only", if (freeOnly) JsonPrimitive(true) else null)
        put("exclude_hr", if (excludeHr) JsonPrimitive(true) else null)
        put("hr_unknown_policy", if (excludeHr && hrStrict) JsonPrimitive("strict") else null)
        put("min_seeders", minSeeders.trim().toIntOrNull()?.takeIf { it > 0 }?.let { JsonPrimitive(it) })
        put("size_min_mb", sizeMin.trim().toIntOrNull()?.takeIf { it > 0 }?.let { JsonPrimitive(it) })
        put("size_max_mb", sizeMax.trim().toIntOrNull()?.takeIf { it > 0 }?.let { JsonPrimitive(it) })
        put("upgrade_source", upgradeSource.takeIf { it.isNotBlank() }?.let { JsonPrimitive(it) })
        put("cutoff_resolution", cutoff.takeIf { it.isNotBlank() }?.let { JsonPrimitive(it) })
        put("upgrade_keep_old", if (keepOld) JsonPrimitive(true) else null)
        put(
            "upgrade_ladder",
            if (ladderHdr) JsonArray(listOf(JsonPrimitive("resolution"), JsonPrimitive("source"), JsonPrimitive("hdr")))
            else null,
        )
        return JsonObject(map)
    }

    fun matchRules(): JsonArray = buildJsonArray {
        if (kind.isNotBlank()) {
            add(buildJsonObject {
                put("field", JsonPrimitive("kind"))
                put("op", JsonPrimitive("any_of"))
                put("values", JsonArray(listOf(JsonPrimitive(kind))))
            })
        }
        if (regions.isNotEmpty()) {
            add(buildJsonObject {
                put("field", JsonPrimitive("origin_countries"))
                put("op", JsonPrimitive("any_of"))
                put("values", JsonArray(regions.map { JsonPrimitive(it) }))
            })
        }
        if (genres.isNotEmpty()) {
            add(buildJsonObject {
                put("field", JsonPrimitive("genres"))
                put("op", JsonPrimitive("any_of"))
                put("values", JsonArray(genres.map { JsonPrimitive(it) }))
            })
        }
    }
}

/** match_rules 条目的字段名 / 字符串值（服务端只回字符串与数字两种） */
private fun JsonObject.strValue(key: String): String? = (this[key] as? JsonPrimitive)?.content
private fun JsonElement.strValue(): String? = (this as? JsonPrimitive)?.content

@Composable
fun RuleSetsScreen(onBack: () -> Unit, vm: RuleSetsViewModel = hiltViewModel()) {
    val ui by vm.ui.collectAsStateWithLifecycle()
    val feedback = LocalFeedback.current
    var editing by remember { mutableStateOf<RuleSetView?>(null) }
    var creating by remember { mutableStateOf(false) }
    var copySource by remember { mutableStateOf<RuleSetView?>(null) }
    var deleting by remember { mutableStateOf<RuleSetView?>(null) }
    /** smart = 智能选择 / rules = 自定义规则（网页端两个页签，默认智能选择） */
    var tab by remember { mutableStateOf("smart") }
    var editingSmart by remember { mutableStateOf<String?>(null) }

    Column(Modifier.fillMaxSize().background(io.movieclaw.android.core.designsystem.Bg)) {
        SettingsTopBar(title = MobileStrings.setbRulesTitle(), onBack = onBack)
        Column(
            Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Spacer(Modifier.height(4.dp))
            PageTabs(selected = tab, onSelect = { tab = it })
            ui.error?.let { Text(it, style = McType.caption, color = Color(0xFFFF8A80)) }

            if (tab == "smart") {
                Text(
                    MobileStrings.setbRulesSmartIntro(),
                    style = McType.caption, color = TextMuted, lineHeight = 19.sp,
                )
                SmartProfileCard(
                    kind = "movie",
                    profile = ui.smart["movie"],
                    loading = ui.smartLoading,
                    onEdit = { editingSmart = "movie" },
                )
                SmartProfileCard(
                    kind = "tv",
                    profile = ui.smart["tv"],
                    loading = ui.smartLoading,
                    onEdit = { editingSmart = "tv" },
                )
                Text(
                    MobileStrings.setbRulesSmartFootnote(),
                    style = McType.caption, color = TextFaint, lineHeight = 18.sp,
                )
            } else {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(MobileStrings.setbRulesGroupTitle(), style = McType.title3, color = TextPrimary)
                        Spacer(Modifier.height(3.dp))
                        Text(
                            MobileStrings.setbRulesGroupDescription(),
                            style = McType.footnote, color = TextMuted, lineHeight = 19.sp,
                        )
                    }
                    Text(
                        MobileStrings.setbRulesAddGroup(), style = McType.caption, color = Accent,
                        modifier = Modifier.clip(RoundedCornerShape(999.dp))
                            .background(Color.White.copy(alpha = 0.06f))
                            .clickable { creating = true }
                            .padding(horizontal = 12.dp, vertical = 7.dp),
                    )
                }

                if (ui.list.isEmpty() && !ui.loading) {
                    GlassCard(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(18.dp)) {
                            Text(MobileStrings.setbRulesEmptyTitle(), style = McType.subheadlineSemibold, color = TextPrimary)
                            Spacer(Modifier.height(4.dp))
                            Text(MobileStrings.setbRulesEmptyHint(), style = McType.footnote, color = TextMuted)
                        }
                    }
                } else {
                    GlassCard(Modifier.fillMaxWidth()) {
                        Column {
                            ui.list.forEachIndexed { i, item ->
                                RuleSetRow(
                                    item = item,
                                    routing = ui.routing,
                                    onEdit = { editing = item },
                                    onCopy = { copySource = item },
                                    onDefault = {
                                        vm.setDefault(item) { err ->
                                            if (err != null) feedback.error(err) else feedback.success(MobileStrings.setbRulesDefaultSaved(item.name))
                                        }
                                    },
                                    onDelete = { deleting = item },
                                )
                                if (i != ui.list.lastIndex) HorizontalDivider(color = Color.White.copy(alpha = 0.06f))
                            }
                        }
                    }
                }
                Text(
                    MobileStrings.setbRulesFootnote(),
                    style = McType.caption, color = TextFaint, lineHeight = 18.sp,
                )
            }
            Spacer(Modifier.height(28.dp))
        }
    }

    editingSmart?.let { kind ->
        SmartProfileSheet(
            kind = kind,
            profile = ui.smart[kind],
            onDismiss = { editingSmart = null },
            onSave = { prefs, done -> vm.saveSmart(kind, prefs, done) },
        )
    }
    if (creating || editing != null || copySource != null) {
        RuleSetEditor(
            view = editing ?: copySource,
            isNew = creating || copySource != null,
            routing = ui.routing,
            onDismiss = { creating = false; editing = null; copySource = null },
            onSave = { payload, done -> vm.save(editing?.id, payload, done) },
        )
    }
    deleting?.let { item ->
        AlertDialog(
            onDismissRequest = { deleting = null },
            containerColor = Color(0xFF171A23),
            title = { Text(MobileStrings.setbRulesDeleteTitle(item.name), style = McType.bodySemibold, color = TextPrimary) },
            text = {
                if (item.referenceCount > 0) Text(MobileStrings.setbRulesDeleteInUseHint(item.referenceCount), style = McType.sub, color = TextMuted)
            },
            confirmButton = {
                TextButton(onClick = {
                    deleting = null
                    vm.delete(item) { err ->
                        if (err != null) feedback.error(err) else feedback.success(MobileStrings.setbCommonDeleted())
                    }
                }) { Text(MobileStrings.setbCommonDelete(), color = Danger) }
            },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text(MobileStrings.setbCommonCancel(), color = TextMuted) } },
        )
    }
}

@Composable
private fun RuleSetRow(
    item: RuleSetView,
    routing: RoutingOptionsView?,
    onEdit: () -> Unit,
    onCopy: () -> Unit,
    onDefault: () -> Unit,
    onDelete: () -> Unit,
) {
    var menu by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().clickable(onClick = onEdit).padding(horizontal = 14.dp, vertical = 12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(item.name, style = McType.subheadlineSemibold, color = TextPrimary, maxLines = 1, modifier = Modifier.weight(1f))
            if (item.isDefault) {
                Text(MobileStrings.setbRulesDefaultBadge(), style = McType.caption, color = TextFaint,
                    modifier = Modifier.clip(RoundedCornerShape(999.dp)).background(Color.White.copy(alpha = 0.08f))
                        .padding(horizontal = 6.dp, vertical = 1.dp))
                Spacer(Modifier.width(6.dp))
            }
            Box {
                Text("⋯", style = McType.sub, color = TextMuted,
                    modifier = Modifier.clip(RoundedCornerShape(999.dp)).clickable { menu = true }
                        .padding(horizontal = 10.dp, vertical = 4.dp))
                androidx.compose.material3.DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    RuleMenuItem(MobileStrings.setbCommonEdit()) { menu = false; onEdit() }
                    RuleMenuItem(MobileStrings.setbRulesCopyAsNew()) { menu = false; onCopy() }
                    RuleMenuItem(if (item.isDefault) MobileStrings.setbRulesAlreadyDefault() else MobileStrings.setbRulesMakeDefault(), enabled = !item.isDefault) { menu = false; onDefault() }
                    RuleMenuItem(MobileStrings.setbCommonDelete(), enabled = !item.isDefault && item.referenceCount == 0, danger = true) { menu = false; onDelete() }
                }
            }
        }
        val chips = specSummary(parseRuleSetSpec(item.spec))
        Text(
            ruleScopeSummary(item, routing),
            style = McType.caption,
            color = if (item.matchRules.isEmpty()) TextFaint else TextMuted,
            maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 5.dp),
        )
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(top = 6.dp)) {
            if (chips.isEmpty()) {
                Text(MobileStrings.setbRulesUnrestricted(), style = McType.caption, color = TextFaint)
            } else {
                chips.forEach {
                    Text(it, style = McType.caption, color = TextMuted,
                        modifier = Modifier.clip(RoundedCornerShape(999.dp)).background(Color.White.copy(alpha = 0.05f))
                            .padding(horizontal = 8.dp, vertical = 2.dp))
                }
            }
        }
        if (item.referenceCount > 0) {
            Spacer(Modifier.height(4.dp))
            Text(MobileStrings.setbRulesInUseCount(item.referenceCount), style = McType.caption, color = TextFaint)
        }
    }
}

@Composable
private fun PageTabs(selected: String, onSelect: (String) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 2.dp)) {
        listOf("smart" to MobileStrings.setbRulesSmartTab(), "rules" to MobileStrings.setbRulesCustomTab()).forEach { (key, label) ->
            val active = selected == key
            Column(
                Modifier.weight(1f).clickable { onSelect(key) }.padding(top = 6.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text(label, style = McType.bodyMedium, color = if (active) TextPrimary else TextMuted)
                Spacer(Modifier.height(7.dp))
                Box(Modifier.fillMaxWidth().height(2.dp).background(if (active) Accent else Color.Transparent))
            }
        }
    }
}

private fun matchValues(item: RuleSetView, field: String): List<String> =
    item.matchRules.firstOrNull { it.strValue("field") == field }
        ?.let { it["values"] as? JsonArray }
        ?.mapNotNull { it.strValue() }
        .orEmpty()

/** 适用范围一句话摘要（「适用范围 · 剧集 · 日韩 · 动画」；未声明返回说明文案） */
private fun ruleScopeSummary(item: RuleSetView, routing: RoutingOptionsView?): String {
    if (item.matchRules.isEmpty()) return MobileStrings.setbRulesManualScope()
    val kind = matchValues(item, "kind").firstOrNull()
    val regions = matchValues(item, "origin_countries")
    val genres = matchValues(item, "genres").mapNotNull { it.toIntOrNull() }
    val parts = buildList {
        when (kind) {
            "movie" -> add(MobileStrings.setbRulesKindMovie())
            "tv" -> add(MobileStrings.setbRulesKindTv())
        }
        if (regions.isNotEmpty()) add(regionLabels(regions, routing))
        if (genres.isNotEmpty()) {
            val options = when (kind) {
                "movie" -> routing?.movieGenres.orEmpty()
                "tv" -> routing?.tvGenres.orEmpty()
                else -> (routing?.movieGenres.orEmpty() + routing?.tvGenres.orEmpty())
            }
            add(
                genres.map { id -> options.firstOrNull { it.id == id }?.label ?: "#$id" }
                    .distinct().joinToString("/"),
            )
        }
    }
    return if (parts.isEmpty()) MobileStrings.setbRulesManualScope() else MobileStrings.setbRulesScopeSummary(parts.joinToString(" · "))
}

private fun regionLabels(regions: List<String>, routing: RoutingOptionsView?): String {
    if (routing == null) return MobileStrings.setbRulesRegionCount(regions.size)
    var rest = regions
    val parts = mutableListOf<String>()
    routing.regionPresets.forEach { preset ->
        if (preset.countries.isNotEmpty() && preset.countries.all { it in rest }) {
            parts += preset.label
            rest = rest.filterNot { it in preset.countries }
        }
    }
    parts += rest.map { routing.countryNames[it] ?: it }
    return parts.joinToString("/")
}

private fun resLabel(res: String): String = if (res == "2160p") "4K" else res

private fun sourceLabel(source: String): String = when (source) {
    "web-dl" -> "WEB-DL"
    "blu-ray" -> MobileStrings.setbRulesSourceBluray()
    "remux" -> "Remux"
    else -> source
}

private fun smartSummary(p: SmartPreferences): String = "${resLabel(p.resolution)} ${sourceLabel(p.source)}"

private fun waitLabel(seconds: Int): String = when {
    seconds <= 0 -> MobileStrings.setbRulesWaitAsap()
    seconds % 86400 == 0 -> MobileStrings.setbRulesWaitDays(seconds / 86400)
    seconds % 3600 == 0 -> MobileStrings.setbRulesWaitHours(seconds / 3600)
    else -> MobileStrings.setbRulesWaitMinutes((seconds + 59) / 60)
}

@Composable
private fun SmartProfileCard(
    kind: String,
    profile: SmartProfileView?,
    loading: Boolean,
    onEdit: () -> Unit,
) {
    val isMovie = kind == "movie"
    val prefs = profile?.preferences
    GlassCard(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    if (isMovie) MobileStrings.setbRulesSmartMovieTitle() else MobileStrings.setbRulesSmartTvTitle(),
                    style = McType.subheadlineSemibold, color = TextPrimary,
                    modifier = Modifier.weight(1f),
                )
                if (!loading) {
                    Text(
                        if (prefs == null) MobileStrings.setbRulesSetAction() else MobileStrings.setbRulesEditSettings(),
                        style = McType.caption, color = Accent,
                        modifier = Modifier.clip(RoundedCornerShape(999.dp))
                            .background(Color.White.copy(alpha = 0.06f))
                            .clickable(onClick = onEdit)
                            .padding(horizontal = 10.dp, vertical = 5.dp),
                    )
                }
            }
            Spacer(Modifier.height(6.dp))
            when {
                loading -> Text(MobileStrings.setbRulesReadingSettings(), style = McType.caption, color = TextFaint)
                prefs == null -> Text(
                    if (isMovie) MobileStrings.setbRulesSmartMovieEmpty() else MobileStrings.setbRulesSmartTvEmpty(),
                    style = McType.caption, color = TextMuted, lineHeight = 18.sp,
                )
                else -> {
                    Text(MobileStrings.setbRulesSmartPrefer(smartSummary(prefs)), style = McType.title3, color = TextPrimary)
                    Spacer(Modifier.height(3.dp))
                    Text(
                        waitLabel(prefs.waitSeconds) + " · " +
                            if (prefs.allowUpgrade) MobileStrings.setbRulesStopUpgradeOnTarget() else MobileStrings.setbRulesNoUpgradeAfterImport(),
                        style = McType.caption, color = TextMuted, lineHeight = 18.sp,
                    )
                    if (prefs.strictResolution) {
                        Text(
                            MobileStrings.setbRulesStrictResolutionSummary(resLabel(prefs.resolution)),
                            style = McType.caption, color = TextMuted,
                        )
                    }
                }
            }
        }
    }
}

@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
private fun SmartProfileSheet(
    kind: String,
    profile: SmartProfileView?,
    onDismiss: () -> Unit,
    onSave: (SmartPreferences, (String?) -> Unit) -> Unit,
) {
    val isMovie = kind == "movie"
    val p = profile?.preferences
    var resolution by remember { mutableStateOf(p?.resolution ?: "2160p") }
    var source by remember { mutableStateOf(p?.source ?: "web-dl") }
    var waitSeconds by remember { mutableStateOf(p?.waitSeconds ?: if (kind == "movie") 86400 else 10800) }
    var allowUpgrade by remember { mutableStateOf(p?.allowUpgrade ?: true) }
    var strict by remember { mutableStateOf(p?.strictResolution ?: false) }
    val presetWaits = listOf(0, 10800, 86400)
    // 旧配置里可能存在非整天的自定义值（如 7200 秒）：保留成一个「原有设置」选项，
    // 不动它直接保存时不能擅自改成 1 天。
    val legacyWait = waitSeconds.takeIf { it !in presetWaits && it % 86400 != 0 }
    var custom by remember { mutableStateOf(waitSeconds !in presetWaits && waitSeconds % 86400 == 0) }
    var customDays by remember { mutableStateOf(((waitSeconds + 86399) / 86400).coerceIn(1, 7).toString()) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val days = customDays.toIntOrNull()
    val daysValid = days != null && days in 1..7

    ModalBottomSheet(
        onDismissRequest = { if (!busy) onDismiss() },
        // 面板拖动与内部滚动抢手势：拉满后滑到底再滑回顶部会来回跳（用户反馈）。
        // formSheetScroll 吃掉内容滚到底后的剩余手势，面板仍可拖，但不再和列表互相带。
        containerColor = Color(0xFF15161A),
        contentColor = TextPrimary,
    ) {
        Column(
            Modifier.fillMaxWidth().heightIn(max = 680.dp).formSheetScroll().verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp),
            verticalArrangement = Arrangement.spacedBy(9.dp),
        ) {
            Text(if (isMovie) MobileStrings.setbRulesSmartMovieTitle() else MobileStrings.setbRulesSmartTvTitle(), style = McType.title3, color = TextPrimary)
            Text(
                if (p != null) MobileStrings.setbRulesSmartEditNotice()
                else if (isMovie) MobileStrings.setbRulesSmartMovieReuseHint() else MobileStrings.setbRulesSmartTvReuseHint(),
                style = McType.caption, color = TextFaint,
            )

            SectionLabel(MobileStrings.setbRulesPreferredResolution())
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf("2160p" to "4K", "1080p" to "1080p").forEach { (v, text) ->
                    PickerChip(text, selected = resolution == v) { resolution = v }
                }
            }
            SectionLabel(MobileStrings.setbRulesPreferredSource())
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf("web-dl" to "WEB-DL", "blu-ray" to MobileStrings.setbRulesSourceBluray(), "remux" to "Remux").forEach { (v, text) ->
                    PickerChip(text, selected = source == v) { source = v }
                }
            }
            SectionLabel(MobileStrings.setbRulesPatience())
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                PickerChip(MobileStrings.setbRulesWaitNow(), selected = !custom && waitSeconds == 0) {
                    custom = false; waitSeconds = 0
                }
                PickerChip(MobileStrings.setbRulesWaitThreeHours(), selected = !custom && waitSeconds == 10800) {
                    custom = false; waitSeconds = 10800
                }
                PickerChip(MobileStrings.setbRulesWaitOneDay(), selected = !custom && waitSeconds == 86400) {
                    custom = false; waitSeconds = 86400
                }
                legacyWait?.let { legacy ->
                    PickerChip(MobileStrings.setbRulesLegacyWait(waitLabel(legacy)), selected = !custom && waitSeconds == legacy) {
                        custom = false
                        waitSeconds = legacy
                    }
                }
                PickerChip(MobileStrings.setbCommonCustom(), selected = custom) {
                    custom = true
                    waitSeconds = (customDays.toIntOrNull() ?: 1).coerceIn(1, 7) * 86400
                }
            }
            if (custom) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(MobileStrings.setbRulesWaitLimit(), style = McType.caption, color = TextFaint, modifier = Modifier.weight(1f))
                    TextField(
                        value = customDays,
                        onValueChange = { v ->
                            customDays = v.filter { it.isDigit() }.take(1)
                            customDays.toIntOrNull()?.takeIf { it in 1..7 }?.let { waitSeconds = it * 86400 }
                        },
                        singleLine = true,
                        modifier = Modifier.width(90.dp),
                    )
                    Spacer(Modifier.width(6.dp))
                    Text(MobileStrings.setbRulesDaysRange(), style = McType.caption, color = TextFaint)
                }
            }
            Text(
                MobileStrings.setbRulesSmartSheetFootnote(),
                style = McType.caption, color = TextFaint, lineHeight = 17.sp,
            )

            ToggleRow(MobileStrings.setbRulesAllowUpgrade(), MobileStrings.setbRulesAllowUpgradeHint(), allowUpgrade) { allowUpgrade = it }
            ToggleRow(MobileStrings.setbRulesOnlyResolution(resLabel(resolution)), MobileStrings.setbRulesStrictResolutionHint(), strict) { strict = it }

            error?.let { Text(it, style = McType.caption, color = Color(0xFFFF8A80)) }

            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = onDismiss, enabled = !busy) { Text(MobileStrings.setbCommonCancel(), color = TextMuted) }
                Spacer(Modifier.weight(1f))
                Button(
                    enabled = !busy && (!custom || daysValid),
                    onClick = {
                        if (custom && !daysValid) {
                            error = MobileStrings.setbRulesCustomDaysError()
                            return@Button
                        }
                        busy = true
                        error = null
                        val effectiveWait = if (custom) (days ?: 1) * 86400 else waitSeconds
                        onSave(
                            SmartPreferences(
                                resolution = resolution,
                                source = source,
                                waitSeconds = effectiveWait,
                                allowUpgrade = allowUpgrade,
                                strictResolution = strict,
                            ),
                        ) { err ->
                            busy = false
                            if (err == null) onDismiss() else error = err
                        }
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = Color(0xFF141821)),
                    shape = RoundedCornerShape(999.dp),
                ) {
                    if (busy) {
                        CircularProgressIndicator(color = Color(0xFF141821), strokeWidth = 2.dp, modifier = Modifier.size(14.dp))
                        Spacer(Modifier.width(8.dp))
                    }
                    Text(
                        if (busy) MobileStrings.setbRulesSavingAlt()
                        else if (isMovie) MobileStrings.setbRulesSmartMovieSave() else MobileStrings.setbRulesSmartTvSave(),
                        fontSize = 14.sp,
                    )
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

@Composable
private fun RuleMenuItem(text: String, enabled: Boolean = true, danger: Boolean = false, onClick: () -> Unit) {
    androidx.compose.material3.DropdownMenuItem(
        text = {
            Text(text, style = McType.sub, color = when {
                !enabled -> TextFaint
                danger -> Danger
                else -> TextPrimary
            })
        },
        enabled = enabled,
        onClick = onClick,
    )
}

@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
private fun RuleSetEditor(
    view: RuleSetView?,
    isNew: Boolean,
    routing: RoutingOptionsView?,
    onDismiss: () -> Unit,
    onSave: (RuleSetPayload, (String?) -> Unit) -> Unit,
) {
    var d by remember(view) { mutableStateOf(RuleDraft.from(view, copyName = if (isNew && view != null) MobileStrings.setbRulesCopyName(view.name) else null)) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    ModalBottomSheet(
        onDismissRequest = { if (!busy) onDismiss() },
        // 面板拖动与内部滚动抢手势：拉满后滑到底再滑回顶部会来回跳（用户反馈）。
        // formSheetScroll 吃掉内容滚到底后的剩余手势，面板仍可拖，但不再和列表互相带。
        containerColor = Color(0xFF15161A),
        contentColor = TextPrimary,
    ) {
        Column(
            Modifier.fillMaxWidth().heightIn(max = 760.dp).formSheetScroll().verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp),
            verticalArrangement = Arrangement.spacedBy(9.dp),
        ) {
            Text(if (isNew) MobileStrings.setbRulesCreateTitle() else MobileStrings.setbRulesEditTitle(), style = McType.title3, color = TextPrimary)
            Text(
                MobileStrings.setbRulesEditorHint(),
                style = McType.caption, color = TextFaint,
            )
            if (!isNew && (view?.referenceCount ?: 0) > 0) {
                Text(
                    MobileStrings.setbRulesReferencesWarning(view!!.referenceCount),
                    style = McType.caption, color = Color(0xFFFFD180), lineHeight = 17.sp,
                )
            }

            Text(MobileStrings.setbRulesNameLabel(), style = McType.caption, color = TextFaint)
            TextField(
                value = d.name, onValueChange = { d = d.copy(name = it); error = null }, singleLine = true,
                placeholder = { Text(MobileStrings.setbRulesNamePlaceholder(), style = McType.caption, color = TextFaint) },
                modifier = Modifier.fillMaxWidth(),
            )

            Text(MobileStrings.setbRulesScopeKindLabel(), style = McType.caption, color = TextFaint)
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf("" to MobileStrings.setbRulesUnlimited(), "movie" to MobileStrings.setbRulesKindMovie(), "tv" to MobileStrings.setbRulesKindTv()).forEach { (v, label) ->
                    PickerChip(label, selected = d.kind == v) {
                        val allowed = when (v) {
                            "movie" -> routing?.movieGenres
                            "tv" -> routing?.tvGenres
                            else -> null
                        }
                        d = d.copy(
                            kind = v,
                            genres = if (allowed == null) d.genres
                            else d.genres.filter { id -> allowed.any { it.id == id } },
                        )
                    }
                }
            }
            Text(
                MobileStrings.setbRulesScopeAutoHint(),
                style = McType.caption, color = TextFaint, lineHeight = 17.sp,
            )
            if (routing != null) {
                SectionLabel(MobileStrings.setbRulesScopeRegionsLabel())
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    routing.regionPresets.forEach { preset ->
                        val active = preset.countries.isNotEmpty() && preset.countries.all { it in d.regions }
                        PickerChip(preset.label, selected = active) {
                            d = if (active) d.copy(regions = d.regions.filterNot { it in preset.countries })
                            else d.copy(regions = (d.regions + preset.countries).distinct())
                        }
                    }
                }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    routing.countryNames.entries.forEach { (code, name) ->
                        PickerChip(name, selected = code in d.regions) {
                            d = d.copy(
                                regions = if (code in d.regions) d.regions - code else d.regions + code,
                            )
                        }
                    }
                    d.regions.filterNot { it in routing.countryNames }.forEach { code ->
                        PickerChip(code, selected = true) { d = d.copy(regions = d.regions - code) }
                    }
                }
                SectionLabel(MobileStrings.setbRulesScopeGenresLabel())
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    val genreOptions = when (d.kind) {
                        "movie" -> routing.movieGenres
                        "tv" -> routing.tvGenres
                        else -> (routing.movieGenres + routing.tvGenres)
                    }.distinctBy { it.id }
                    genreOptions.forEach { genre ->
                        PickerChip(genre.label, selected = genre.id in d.genres) {
                            d = d.copy(
                                genres = if (genre.id in d.genres) d.genres - genre.id else d.genres + genre.id,
                            )
                        }
                    }
                }
            } else {
                Text(MobileStrings.setbRulesRoutingLoadFallback(), style = McType.caption, color = TextFaint)
            }

            SectionLabel(MobileStrings.setbRulesResolutionsLabel())
            DragReorderList(
                items = d.resolutions,
                label = { it },
                onOrder = { d = d.copy(resolutions = it) },
                onRemove = { r -> d = d.copy(resolutions = d.resolutions - r) },
            )
            OptionChips(RESOLUTIONS.filter { it !in d.resolutions }.map { it to it }) { v ->
                d = d.copy(resolutions = d.resolutions + v)
            }

            SectionLabel(MobileStrings.setbRulesSourcesLabel())
            DragReorderList(
                items = d.sources,
                label = { s -> SOURCES.firstOrNull { it.first == s }?.second ?: s },
                onOrder = { d = d.copy(sources = it) },
                onRemove = { s -> d = d.copy(sources = d.sources - s) },
            )
            OptionChips(SOURCES.filter { it.first !in d.sources }) { v ->
                d = d.copy(sources = d.sources + v)
            }

            SectionLabel(MobileStrings.setbRulesCodecsLabel())
            MultiChips(CODECS.map { it.first to it.first }, d.codecs) { v ->
                d = d.copy(codecs = if (v in d.codecs) d.codecs - v else d.codecs + v)
            }

            SectionLabel(MobileStrings.setbRulesHdrLabel())
            Text(
                MobileStrings.setbRulesDvP5Hint(),
                style = McType.caption, color = TextFaint, lineHeight = 16.sp,
            )
            TriChips((HDRS + HDR_BLOCK_ONLY).map { it to it }, d.hdrAllow, d.hdrBlock, blockOnly = HDR_BLOCK_ONLY) { v, state ->
                d = when (state) {
                    1 -> d.copy(hdrAllow = d.hdrAllow + v, hdrBlock = d.hdrBlock - v)
                    2 -> d.copy(hdrAllow = d.hdrAllow - v, hdrBlock = d.hdrBlock + v)
                    else -> d.copy(hdrAllow = d.hdrAllow - v, hdrBlock = d.hdrBlock - v)
                }
            }

            SectionLabel(MobileStrings.setbRulesPlatformsLabel())
            TriChips(PLATFORMS, d.platformsAllow, d.platformsBlock) { v, state ->
                d = when (state) {
                    1 -> d.copy(platformsAllow = d.platformsAllow + v, platformsBlock = d.platformsBlock - v)
                    2 -> d.copy(platformsAllow = d.platformsAllow - v, platformsBlock = d.platformsBlock + v)
                    else -> d.copy(platformsAllow = d.platformsAllow - v, platformsBlock = d.platformsBlock - v)
                }
            }

            Text(MobileStrings.setbRulesGroupsAllowLabel(), style = McType.caption, color = TextFaint)
            TextField(value = d.groupsAllow, onValueChange = { d = d.copy(groupsAllow = it) }, singleLine = true,
                placeholder = { Text(MobileStrings.setbRulesGroupsAllowPlaceholder(), style = McType.caption, color = TextFaint) },
                modifier = Modifier.fillMaxWidth())
            Text(MobileStrings.setbRulesGroupsBlockLabel(), style = McType.caption, color = TextFaint)
            TextField(value = d.groupsBlock, onValueChange = { d = d.copy(groupsBlock = it) }, singleLine = true,
                placeholder = { Text(MobileStrings.setbRulesBlankDisabled(), style = McType.caption, color = TextFaint) },
                modifier = Modifier.fillMaxWidth())

            SectionLabel(MobileStrings.setbRulesSubLangsLabel())
            MultiChips(SUB_LANGS, d.subs) { v ->
                d = d.copy(subs = if (v in d.subs) d.subs - v else d.subs + v)
            }
            SectionLabel(MobileStrings.setbRulesAudioLangsLabel())
            MultiChips(AUDIO_LANGS, d.audios) { v ->
                d = d.copy(audios = if (v in d.audios) d.audios - v else d.audios + v)
            }

            ToggleRow(MobileStrings.setbRulesFreeOnly(), MobileStrings.setbRulesFreeOnlyHint(), d.freeOnly) { d = d.copy(freeOnly = it) }
            ToggleRow(MobileStrings.setbRulesExcludeHr(), MobileStrings.setbRulesExcludeHrHint(), d.excludeHr) { d = d.copy(excludeHr = it) }
            if (d.excludeHr) {
                ToggleRow(
                    MobileStrings.setbRulesHrStrictHint(),
                    "", d.hrStrict,
                ) { d = d.copy(hrStrict = it) }
            }

            NumberRow(MobileStrings.setbRulesMinSeeders(), d.minSeeders, { d = d.copy(minSeeders = it) })
            NumberRow(MobileStrings.setbRulesMinSizeMb(), d.sizeMin, { d = d.copy(sizeMin = it) })
            NumberRow(MobileStrings.setbRulesMaxSizeMb(), d.sizeMax, { d = d.copy(sizeMax = it) })
            Text(
                MobileStrings.setbRulesSizeHint(),
                style = McType.caption, color = TextFaint, lineHeight = 17.sp,
            )

            SectionLabel(MobileStrings.setbRulesUpgradeSection())
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                UPGRADE_TARGETS.forEach { (v, label) ->
                    PickerChip(label, selected = d.upgradeSource == v) { d = d.copy(upgradeSource = v) }
                }
            }
            if (d.upgradeSource.isNotBlank()) {
                Text(
                    MobileStrings.setbRulesUpgradeHint(),
                    style = McType.caption, color = TextFaint, lineHeight = 17.sp,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    listOf("", "2160p", "1080p", "720p").forEach { v ->
                        PickerChip(if (v.isBlank()) MobileStrings.setbRulesDefaultCutoff() else v, selected = d.cutoff == v) { d = d.copy(cutoff = v) }
                    }
                }
                ToggleRow(MobileStrings.setbRulesKeepOld(), MobileStrings.setbRulesKeepOldHint(), d.keepOld) {
                    d = d.copy(keepOld = it)
                }
            }

            error?.let { Text(it, style = McType.caption, color = Color(0xFFFF8A80)) }

            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = onDismiss, enabled = !busy) { Text(MobileStrings.setbCommonCancel(), color = TextMuted) }
                Spacer(Modifier.weight(1f))
                Button(
                    enabled = !busy && d.name.isNotBlank(),
                    onClick = {
                        val min = d.sizeMin.trim().toIntOrNull() ?: 0
                        val max = d.sizeMax.trim().toIntOrNull() ?: 0
                        if (min > 0 && max > 0 && min > max) {
                            error = MobileStrings.setbRulesSizeInvalid()
                            return@Button
                        }
                        busy = true
                        error = null
                        onSave(RuleSetPayload(name = d.name.trim(), spec = d.spec(), matchRules = d.matchRules())) { err ->
                            busy = false
                            if (err == null) onDismiss() else error = err
                        }
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = Color(0xFF141821)),
                    shape = RoundedCornerShape(999.dp),
                ) {
                    if (busy) {
                        CircularProgressIndicator(color = Color(0xFF141821), strokeWidth = 2.dp, modifier = Modifier.size(14.dp))
                        Spacer(Modifier.width(8.dp))
                    }
                    Text(if (busy) MobileStrings.setbCommonSaving() else MobileStrings.setbCommonSave(), fontSize = 14.sp)
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

@Composable
private fun SectionLabel(text: String) {
    Text(text, style = McType.caption, color = TextFaint, lineHeight = 17.sp)
}

@Composable
private fun PickerChip(label: String, selected: Boolean, onClick: () -> Unit) {
    Text(
        label, style = McType.caption,
        color = if (selected) Color(0xFF141821) else TextMuted,
        modifier = Modifier.clip(RoundedCornerShape(999.dp))
            .background(if (selected) Accent else Color.White.copy(alpha = 0.06f))
            .clickable(onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 5.dp),
    )
}

@Composable
private fun OptionChips(options: List<Pair<String, String>>, onClick: (String) -> Unit) {
    if (options.isEmpty()) return
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        options.forEach { (v, label) ->
            Text(
                "＋ $label", style = McType.caption, color = Accent,
                modifier = Modifier.clip(RoundedCornerShape(999.dp)).background(Color.White.copy(alpha = 0.05f))
                    .clickable { onClick(v) }.padding(horizontal = 8.dp, vertical = 4.dp),
            )
        }
    }
}

@Composable
private fun MultiChips(options: List<Pair<String, String>>, selected: List<String>, onClick: (String) -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        options.forEach { (v, label) ->
            PickerChip(label, selected = v in selected) { onClick(v) }
        }
    }
}

/** 三态：off → 要（强调）→ 排除（红边）→ off */
@Composable
private fun TriChips(
    options: List<Pair<String, String>>,
    allow: List<String>,
    block: List<String>,
    blockOnly: List<String> = emptyList(),
    onChange: (String, Int) -> Unit,
) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        options.forEach { (v, label) ->
            val state = when {
                v in allow -> 1
                v in block -> 2
                else -> 0
            }
            Text(
                label, style = McType.caption,
                color = when (state) {
                    1 -> Color(0xFF141821)
                    2 -> Color(0xFFFF8A80)
                    else -> TextMuted
                },
                modifier = Modifier.clip(RoundedCornerShape(999.dp))
                    .background(
                        when (state) {
                            1 -> Accent
                            2 -> Color(0xFF3A1F22)
                            else -> Color.White.copy(alpha = 0.05f)
                        }
                    )
                    // 只能排除的项在「不限 ↔ 排除」之间切，不经过「要」
                    .clickable { onChange(v, if (v in blockOnly) (if (state == 2) 0 else 2) else (state + 1) % 3) }
                    .padding(horizontal = 9.dp, vertical = 4.dp),
            )
        }
    }
}

@Composable
private fun ToggleRow(title: String, hint: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = McType.sub, color = TextPrimary, lineHeight = 19.sp)
            if (hint.isNotBlank()) Text(hint, style = McType.caption, color = TextFaint, lineHeight = 16.sp)
        }
        Spacer(Modifier.width(8.dp))
        Switch(checked = checked, onCheckedChange = onChange, colors = SwitchDefaults.colors(checkedTrackColor = Accent))
    }
}

@Composable
private fun NumberRow(label: String, value: String, onChange: (String) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = McType.caption, color = TextFaint, modifier = Modifier.weight(1f))
        TextField(
            value = value,
            onValueChange = { onChange(it.filter { c -> c.isDigit() }.take(6)) },
            singleLine = true,
            placeholder = { Text(MobileStrings.setbRulesUnlimited(), style = McType.caption, color = TextFaint) },
            modifier = Modifier.width(110.dp),
        )
    }
}
