package io.movieclaw.core.i18n

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.Locale

/**
 * 跨端共用的活动语言状态（TV 与手机共用）。
 *
 * 支持语言：`zh-Hans`、`en`、`de`、`es`；偏好额外支持 `auto`（跟随系统）。
 */
object AppLocale {
    const val AUTO = "auto"
    const val ZH_HANS = "zh-Hans"
    const val EN = "en"
    const val DE = "de"
    const val ES = "es"

    val SUPPORTED: List<String> = listOf(ZH_HANS, EN, DE, ES)
    val PREFERENCES: List<String> = listOf(AUTO, ZH_HANS, EN, DE, ES)

    val AUTONYMS: Map<String, String> = linkedMapOf(
        ZH_HANS to "简体中文", // i18n-ignore
        EN to "English", // i18n-ignore
        DE to "Deutsch", // i18n-ignore
        ES to "Español", // i18n-ignore
    )

    fun autonym(tag: String?): String = AUTONYMS[normalize(tag)] ?: "English" // i18n-ignore

    /**
     * 规范化任意 BCP-47 / Java Locale 标签：
     * - `zh*` -> `"zh-Hans"`
     * - `de*` -> `"de"`
     * - `es*` -> `"es"`
     * - `en*` / 其他非空语言（`fr`、`ja` 等） / 空值 -> `"en"`
     */
    fun normalize(tag: String?): String {
        val cleaned = tag?.trim()?.replace('_', '-') ?: return EN
        if (cleaned.isEmpty()) return EN
        val primary = cleaned.substringBefore('-').lowercase(Locale.ROOT)
        return when {
            primary.startsWith("zh") || primary == "chi" || primary == "zho" || primary == "chs" || primary == "cht" -> ZH_HANS
            primary == "de" || primary == "deu" || primary == "ger" -> DE
            primary == "es" || primary == "spa" -> ES
            primary == "en" || primary == "eng" -> EN
            else -> EN
        }
    }

    /** 偏好值规范化：保留 `"auto"`，其余走 [normalize]。 */
    fun normalizePreference(pref: String?): String {
        val cleaned = pref?.trim()
        if (cleaned.isNullOrEmpty() || cleaned.equals(AUTO, ignoreCase = true)) return AUTO
        return normalize(cleaned)
    }

    private fun initialLocaleTag(): String {
        val vm = System.getProperty("java.vm.name").orEmpty()
        if (!vm.contains("Dalvik", ignoreCase = true)) {
            val lang = System.getProperty("user.language")?.trim().orEmpty()
            if (lang.isNotEmpty()) {
                val country = System.getProperty("user.country")?.trim().orEmpty()
                return normalize(if (country.isNotEmpty()) "$lang-$country" else lang)
            }
        }
        return normalize(Locale.getDefault().toLanguageTag())
    }

    private val _flow = MutableStateFlow(initialLocaleTag())

    /** 响应式语言流（Compose 订阅触发重组）。 */
    val flow: StateFlow<String> = _flow.asStateFlow()

    @Volatile
    private var _current: String = _flow.value

    /** 当前生效的规范语言标签（无锁快读）。 */
    val current: String
        get() = _current

    /** 更新当前活动语言，返回规范化后的标签。 */
    @Synchronized
    fun set(tag: String?, syncJvmDefault: Boolean = false): String {
        val normalized = normalize(tag)
        _current = normalized
        _flow.value = normalized
        if (syncJvmDefault) {
            Locale.setDefault(javaLocale(normalized))
        }
        return normalized
    }

    /** 测试辅助：在代码块内临时切换活动语言，结束后自动恢复。 */
    inline fun <T> withLocale(tag: String, block: () -> T): T {
        val previous = current
        val previousJvm = Locale.getDefault()
        set(tag, syncJvmDefault = true)
        return try {
            block()
        } finally {
            set(previous, syncJvmDefault = false)
            Locale.setDefault(previousJvm)
        }
    }

    /** 对应 Java [Locale]（供 `String.format`、日期星期与国家名本地化使用）。 */
    fun javaLocale(tag: String = current): Locale = when (normalize(tag)) {
        ZH_HANS -> Locale.SIMPLIFIED_CHINESE
        DE -> Locale.GERMAN
        ES -> Locale.forLanguageTag("es")
        else -> Locale.ENGLISH
    }

    /** 列表顿号/逗号分隔符：中文用「、」，西文用「, 」。 */
    val listSeparator: String
        get() = listSeparatorFor(current)

    fun listSeparatorFor(tag: String): String =
        if (normalize(tag) == ZH_HANS) "、" else ", " // i18n-ignore

    fun joinList(items: Iterable<String>, tag: String = current): String =
        items.joinToString(listSeparatorFor(tag))
}
