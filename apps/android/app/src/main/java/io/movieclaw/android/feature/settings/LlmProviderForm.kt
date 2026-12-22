package io.movieclaw.android.feature.settings

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import io.movieclaw.android.core.designsystem.Accent
import io.movieclaw.android.core.designsystem.McType
import io.movieclaw.android.core.designsystem.TextFaint
import io.movieclaw.android.core.designsystem.TextMuted
import io.movieclaw.android.core.designsystem.TextPrimary
import io.movieclaw.android.core.model.LlmModelInfo
import io.movieclaw.android.core.model.LlmPresetView
import io.movieclaw.android.core.model.LlmProviderPayload
import io.movieclaw.android.core.model.LlmProviderView
import io.movieclaw.android.core.designsystem.formSheetScroll
import io.movieclaw.android.i18n.MobileStrings

/**
 * 接入 / 编辑模型供应商（iOS `SettingsBLLMProviderForm` / Web `llm-config-section` 同构）。
 * 文案逐字照上游；保存成功即关弹层（**不弹 Toast**），失败原因显示在表单顶部且弹层保持打开。
 *
 * 与 iOS 的差异（如实记）：自定义端点（`openai_compat`）下的「自定义模型参数」只做了必填项
 * （模型 id / 上下文长度 / 最大输出 / 思考预算上限 + 4 个开关），没有做「思考强度控制」的
 * 方言选择与档位勾选——那一段只影响自建网关的进阶参数，先留空 = iOS 的第一档「不可控」。
 */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
internal fun LlmProviderFormSheet(
    presets: List<LlmPresetView>,
    existing: LlmProviderView?,
    saving: Boolean,
    formError: String?,
    onDismiss: () -> Unit,
    onSave: (Int?, LlmProviderPayload) -> Unit,
) {
    var presetId by remember { mutableStateOf(existing?.providerType ?: presets.firstOrNull()?.id.orEmpty()) }
    val preset = presets.firstOrNull { it.id == presetId }
    var name by remember { mutableStateOf(existing?.name.orEmpty()) }
    var baseUrl by remember { mutableStateOf(existing?.baseUrl.orEmpty()) }
    var apiKey by remember { mutableStateOf("") }
    var showKey by remember { mutableStateOf(false) }
    var userAgent by remember { mutableStateOf(existing?.userAgent.orEmpty()) }
    // 空串 = 跟随预设默认协议（不编码）
    var apiProtocol by remember { mutableStateOf(existing?.apiProtocol.orEmpty()) }
    var advancedOpen by remember { mutableStateOf(false) }
    var customModels by remember { mutableStateOf(existing?.extraModels.orEmpty()) }
    var addModelOpen by remember { mutableStateOf(false) }
    var localError by remember { mutableStateOf<String?>(null) }
    val customEndpoint = preset != null && preset.baseUrl == null
    // 协议可切换的预设（OpenAI / 通用兼容端点）才展示协议选择
    val protocolOptions = preset?.selectableProtocols.orEmpty()
    val canChooseProtocol = protocolOptions.size > 1
    // 编辑时 Key 可留空沿用；但类型或端点变了必须重填（与后端同一判据），免得旧 Key 被发往新地址
    val apiKeyRequired = existing == null || presetId != existing.providerType ||
        baseUrl.trim().trimEnd('/').ifEmpty { null } != existing.baseUrl

    fun validate(): String? = when {
        name.contains("/") -> MobileStrings.setbLlmFormNameInvalid()
        apiKeyRequired && apiKey.isBlank() ->
            if (existing == null) MobileStrings.setbLlmFormKeyRequired() else MobileStrings.setbLlmFormKeyChanged()
        customEndpoint && !(baseUrl.startsWith("http://") || baseUrl.startsWith("https://")) ->
            MobileStrings.setbLlmFormEndpointInvalid()
        customEndpoint && customModels.isEmpty() -> MobileStrings.setbLlmFormNeedModel()
        userAgent.any { it.code < 32 || it.code > 126 } -> MobileStrings.setbLlmFormUaInvalid()
        else -> null
    }

    androidx.compose.material3.ModalBottomSheet(
        onDismissRequest = onDismiss,
        containerColor = Color(0xFF15161A),
        contentColor = TextPrimary,
    ) {
        Column(Modifier.fillMaxWidth().padding(bottom = 20.dp)) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(
                    Modifier.size(36.dp).clip(RoundedCornerShape(18.dp)).clickable(onClick = onDismiss),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.Rounded.Close, contentDescription = MobileStrings.setbCommonCancel(), tint = TextMuted, modifier = Modifier.size(18.dp))
                }
                Spacer(Modifier.width(8.dp))
                Text(
                    existing?.let { MobileStrings.setbLlmFormEditTitle(it.name) } ?: MobileStrings.setbLlmFormAddTitle(),
                    style = McType.bodySemibold, color = TextPrimary,
                )
            }
            Column(
                Modifier
                    .fillMaxWidth()
                    .heightIn(max = 560.dp)
                    .formSheetScroll()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 20.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                (localError ?: formError)?.let {
                    Text(it, style = McType.sub, color = Color(0xFFFF9F9F))
                }

                // ── 供应商 ──
                FieldLabel(MobileStrings.setbLlmFormProvider())
                var presetOpen by remember { mutableStateOf(false) }
                PickerValue(preset?.displayName ?: MobileStrings.setbLlmFormChoose()) { presetOpen = true }
                if (presetOpen) {
                    OptionDialog(MobileStrings.setbLlmFormProvider(), presets.map { it.id to it.displayName }) { picked ->
                        presetId = picked
                        // 换供应商：端点 / UA / 高级设置 / 自定义模型全清空（iOS 同款）
                        baseUrl = ""
                        userAgent = ""
                        apiProtocol = ""
                        advancedOpen = false
                        customModels = emptyList()
                        presetOpen = false
                    }
                }
                preset?.let { p ->
                    Text(providerHint(p), style = McType.caption, color = TextFaint)
                }
                Text(MobileStrings.setbLlmFormAutoTest(), style = McType.caption, color = TextFaint)

                // ── 实例名 ──
                FormField(
                    label = MobileStrings.setbLlmFormInstanceName(),
                    value = name,
                    placeholder = preset?.displayName ?: MobileStrings.setbLlmFormInstancePlaceholder(),
                    onChange = { name = it },
                )
                Text(
                    MobileStrings.setbLlmFormInstanceHint(),
                    style = McType.caption, color = TextFaint,
                )

                // ── API 端点（自定义端点才要）──
                if (customEndpoint) {
                    FormField(
                        label = MobileStrings.setbLlmFormEndpointRequired(),
                        value = baseUrl,
                        placeholder = "http://192.168.1.5:8000/v1",
                        onChange = { baseUrl = it },
                    )
                } else {
                    Text(MobileStrings.setbLlmFormEndpointOptionalHint(), style = McType.caption, color = TextFaint)
                    FormField(label = MobileStrings.setbLlmFormEndpointProxyLabel(), value = baseUrl, placeholder = MobileStrings.setbLlmFormOfficialEndpoint(), onChange = { baseUrl = it })
                }

                // ── API Key ──
                FormField(
                    label = if (apiKeyRequired) "API Key *" else "API Key",
                    value = apiKey,
                    placeholder = if (apiKeyRequired) "sk-…" else MobileStrings.setbLlmFormKeepKey(),
                    onChange = { apiKey = it },
                    trailing = {
                        Text(
                            if (showKey) MobileStrings.setbLlmFormShow() else MobileStrings.setbLlmFormHide(),
                            style = McType.caption, color = Accent,
                            modifier = Modifier.clickable { showKey = !showKey },
                        )
                    },
                )
                if (existing != null) {
                    Text(
                        if (apiKeyRequired) MobileStrings.setbLlmFormKeyChangedHint() else MobileStrings.setbLlmFormKeyPrivacy(),
                        style = McType.caption, color = TextFaint,
                    )
                }

                // ── 高级设置：API 协议 / User-Agent ──
                if (customEndpoint) {
                    Text(
                        if (advancedOpen) MobileStrings.setbLlmFormAdvancedOpen() else MobileStrings.setbLlmFormAdvancedClosed(),
                        style = McType.subSemibold, color = TextMuted,
                        modifier = Modifier.clickable { advancedOpen = !advancedOpen },
                    )
                    if (advancedOpen && canChooseProtocol) {
                        FieldLabel(MobileStrings.setbLlmFormProtocol())
                        var protocolOpen by remember { mutableStateOf(false) }
                        val shown = apiProtocol.ifEmpty { preset?.protocol ?: protocolOptions.first() }
                        PickerValue(protocolLabel(shown)) { protocolOpen = true }
                        if (protocolOpen) {
                            OptionDialog(
                                MobileStrings.setbLlmFormProtocol(),
                                protocolOptions.map { id ->
                                    id to if (id == preset?.protocol) MobileStrings.setbLlmFormProtocolDefault(protocolLabel(id)) else protocolLabel(id)
                                },
                            ) { picked ->
                                apiProtocol = picked
                                protocolOpen = false
                            }
                        }
                        Text(
                            MobileStrings.setbLlmFormProtocolHint(),
                            style = McType.caption, color = TextFaint,
                        )
                    }
                    if (advancedOpen) {
                        FormField(
                            label = MobileStrings.setbLlmFormUserAgentOptional(),
                            value = userAgent,
                            placeholder = preset?.defaultUserAgent.orEmpty(),
                            onChange = { userAgent = it },
                        )
                        Text(
                            MobileStrings.setbLlmFormUserAgentHint(),
                            style = McType.caption, color = TextFaint,
                        )
                    }
                }

                // ── 模型目录 ──
                FieldLabel(MobileStrings.setbLlmFormCatalog())
                if (customEndpoint) {
                    customModels.forEach { model ->
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text(model.id, style = McType.sub, color = TextPrimary, modifier = Modifier.weight(1f))
                            Text(
                                MobileStrings.setbCommonRemove(), style = McType.caption, color = Color(0xFFFF9F9F),
                                modifier = Modifier.clickable { customModels = customModels - model },
                            )
                        }
                    }
                    Text(
                        MobileStrings.setbLlmFormAddModel(), style = McType.subSemibold, color = Accent,
                        modifier = Modifier.clickable { addModelOpen = true },
                    )
                    Text(
                        MobileStrings.setbLlmFormCustomCatalogHint(),
                        style = McType.caption, color = TextFaint,
                    )
                } else {
                    Text(
                        MobileStrings.setbLlmFormPresetCatalogHint(preset?.displayName.orEmpty(), preset?.models?.size ?: 0),
                        style = McType.caption, color = TextFaint,
                    )
                }

                // ── 保存 ──
                Text(
                    if (saving) MobileStrings.setbCommonSaving() else MobileStrings.setbLlmFormSaveAndTest(),
                    style = McType.subSemibold,
                    color = if (saving) TextFaint else Color(0xFF0A0E12),
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(12.dp))
                        .background(if (saving) Color.White.copy(alpha = 0.2f) else Accent)
                        .clickable(enabled = !saving) {
                            val error = validate()
                            localError = error
                            if (error == null) {
                                onSave(
                                    existing?.id,
                                    LlmProviderPayload(
                                        name = name.ifBlank { preset?.displayName.orEmpty() },
                                        providerType = presetId,
                                        baseUrl = baseUrl.takeIf { it.isNotBlank() },
                                        userAgent = userAgent.takeIf { it.isNotBlank() },
                                        apiProtocol = apiProtocol.takeIf { canChooseProtocol && it.isNotEmpty() },
                                        apiKey = apiKey.takeIf { it.isNotBlank() },
                                        defaultModel = customModels.firstOrNull()?.id,
                                        extraModels = if (customEndpoint) customModels else emptyList(),
                                    ),
                                )
                            }
                        }
                        .padding(vertical = 13.dp),
                    textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                )
            }
        }
    }

    if (addModelOpen) {
        CustomModelDialog(
            onDismiss = { addModelOpen = false },
            onAdd = { model ->
                customModels = customModels + model
                addModelOpen = false
            },
        )
    }
}

/** API 协议展示名（与 Web / iOS 一致） */
internal fun protocolLabel(id: String): String = when (id) {
    "openai_chat" -> "Chat Completions"
    "openai_responses" -> "Responses API"
    else -> id
}

/** 预设提示卡（iOS `providerHint` 逐字） */
private fun providerHint(preset: LlmPresetView): String = when (preset.id) {
    "bailian" -> MobileStrings.setbLlmFormBailianHint()
    "openai" -> MobileStrings.setbLlmFormOpenaiHint()
    else -> if (preset.baseUrl == null) MobileStrings.setbLlmFormCompatHint() else preset.baseUrl
}

/** 自定义模型：必填项 + 4 个开关（iOS 子表单的必填部分） */
@Composable
private fun CustomModelDialog(onDismiss: () -> Unit, onAdd: (LlmModelInfo) -> Unit) {
    var id by remember { mutableStateOf("") }
    var context by remember { mutableStateOf("") }
    var maxOutput by remember { mutableStateOf("") }
    var budget by remember { mutableStateOf("") }
    var tools by remember { mutableStateOf(true) }
    var parallelTools by remember { mutableStateOf(false) }
    var thinking by remember { mutableStateOf(false) }
    var vision by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(MobileStrings.setbLlmFormCustomModelTitle(), style = McType.bodySemibold) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                error?.let { Text(it, style = McType.sub, color = Color(0xFFFF9F9F)); Spacer(Modifier.height(8.dp)) }
                FormField(MobileStrings.setbLlmFormModelId(), id, MobileStrings.setbLlmFormModelIdPlaceholder(), { id = it })
                FormField(MobileStrings.setbLlmFormContextWindow(), context, MobileStrings.setbLlmFormContextPlaceholder(), { context = it })
                FormField(MobileStrings.setbLlmFormMaxOutput(), maxOutput, MobileStrings.setbLlmFormMaxOutputPlaceholder(), { maxOutput = it })
                FormField(MobileStrings.setbLlmFormThinkingBudget(), budget, MobileStrings.setbLlmFormThinkingBudgetHint(), { budget = it })
                SwitchLine(MobileStrings.setbLlmFormSupportsTools(), tools) { tools = it }
                SwitchLine(MobileStrings.setbLlmFormSupportsParallelTools(), parallelTools) { parallelTools = it }
                SwitchLine(MobileStrings.setbLlmFormOutputsThinking(), thinking) { thinking = it }
                SwitchLine(MobileStrings.setbLlmFormSupportsVision(), vision) { vision = it }
            }
        },
        confirmButton = {
            TextButton(onClick = {
                val ctx = context.toIntOrNull()
                val out = maxOutput.toIntOrNull()
                val b = budget.toIntOrNull()
                error = when {
                    id.isBlank() || ctx == null || out == null || b == null -> MobileStrings.setbLlmFormDraftRequired()
                    else -> null
                }
                if (error == null) {
                    onAdd(
                        LlmModelInfo(
                            id = id,
                            contextWindow = ctx,
                            maxOutputTokens = out,
                            maxThinkingTokens = b,
                            supportsTools = tools,
                            supportsParallelToolCalls = parallelTools,
                            supportsThinking = thinking,
                            modalities = if (vision) listOf("text", "image") else listOf("text"),
                        ),
                    )
                }
            }) { Text(MobileStrings.setbLlmFormAddToCatalog(), color = Accent) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(MobileStrings.setbCommonCancel(), color = TextMuted) } },
    )
}

@Composable
private fun SwitchLine(label: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable { onChange(!checked) }.padding(vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(if (checked) "☑" else "☐", style = McType.sub, color = if (checked) Accent else TextMuted)
        Spacer(Modifier.width(8.dp))
        Text(label, style = McType.sub, color = TextPrimary)
    }
}

@Composable
private fun FieldLabel(text: String) {
    Text(text, style = McType.caption, color = TextFaint)
}

@Composable
private fun PickerValue(value: String, onClick: () -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(10.dp))
            .background(Color.White.copy(alpha = 0.06f))
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(value, style = McType.sub, color = TextPrimary, modifier = Modifier.weight(1f))
        Icon(Icons.Rounded.ArrowDropDown, contentDescription = null, tint = TextMuted, modifier = Modifier.size(18.dp))
    }
}

@Composable
private fun OptionDialog(title: String, options: List<Pair<String, String>>, onPick: (String) -> Unit) {
    AlertDialog(
        onDismissRequest = {},
        confirmButton = {},
        title = { Text(title, style = McType.bodySemibold) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                options.forEach { (key, label) ->
                    Text(
                        label, style = McType.sub, color = TextPrimary,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { onPick(key) }
                            .padding(vertical = 10.dp),
                    )
                }
            }
        },
    )
}

@Composable
private fun FormField(
    label: String,
    value: String,
    placeholder: String,
    onChange: (String) -> Unit,
    trailing: (@Composable () -> Unit)? = null,
) {
    Column {
        FieldLabel(label)
        Spacer(Modifier.height(4.dp))
        OutlinedTextField(
            value = value,
            onValueChange = onChange,
            placeholder = { Text(placeholder, style = McType.sub, color = TextFaint) },
            singleLine = true,
            trailingIcon = trailing,
            textStyle = McType.sub,
            colors = OutlinedTextFieldDefaults.colors(
                focusedBorderColor = Accent,
                unfocusedBorderColor = Color.White.copy(alpha = 0.14f),
                focusedTextColor = TextPrimary,
                unfocusedTextColor = TextPrimary,
            ),
            modifier = Modifier.fillMaxWidth(),
        )
    }
}
