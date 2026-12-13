package io.movieclaw.androidtv.i18n

import android.annotation.SuppressLint
import android.app.Activity
import android.app.LocaleManager
import android.content.Context
import android.content.ContextWrapper
import android.content.res.Configuration
import android.content.res.Resources
import android.os.Build
import android.os.LocaleList
import androidx.annotation.RequiresApi
import androidx.core.content.edit
import io.movieclaw.androidtv.MainActivity
import io.movieclaw.core.i18n.AppLocale
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.util.Locale

/**
 * Android TV locale persistence, OS locale detection, API 33+ [LocaleManager] two-way sync,
 * and [Context.createConfigurationContext] wrapper for [MainActivity] and [io.movieclaw.androidtv.dream.LibraryDream].
 */
object TvLocale {
    private const val PREFS_NAME = "movieclaw_locale"
    private const val KEY_PREF = "locale_pref"
    private const val KEY_MANAGER_SYNCED = "manager_synced_pref"

    @Volatile
    private var testSystemLocaleOverride: String? = null

    @Volatile
    private var capturedSystemTag: String? = null

    private val _preferenceFlow = MutableStateFlow(AppLocale.AUTO)
    val preferenceFlow: StateFlow<String> = _preferenceFlow.asStateFlow()

    val currentPreference: String get() = _preferenceFlow.value

    /** Capture true OS locale before any [Locale.setDefault] mutation. */
    fun systemLocaleTag(context: Context? = null): String {
        testSystemLocaleOverride?.let { return AppLocale.normalize(it) }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !isRobolectric() && context != null) {
            val sysLocales = runCatching {
                context.getSystemService(LocaleManager::class.java)?.systemLocales
            }.getOrNull()
            if (sysLocales != null && !sysLocales.isEmpty) {
                val tag = AppLocale.normalize(sysLocales[0].toLanguageTag())
                capturedSystemTag = tag
                return tag
            }
        }

        val first = runCatching {
            val sysConfig = Resources.getSystem().configuration
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                val locales = sysConfig.locales
                if (!locales.isEmpty) locales[0] else null
            } else {
                @Suppress("DEPRECATION")
                sysConfig.locale
            }
        }.getOrNull()

        if (isRobolectric()) {
            // Robolectric defaults Resources.getSystem() to en_US when @Config omits a language qualifier.
            // Fall back to JVM user.language/user.country so existing Chinese-asserting tests run under zh-Hans.
            if (first != null && !(first.language == "en" && first.country == "US")) {
                return AppLocale.normalize(first.toLanguageTag())
            }
            val propLang = System.getProperty("user.language")?.trim().orEmpty()
            val propCountry = System.getProperty("user.country")?.trim().orEmpty()
            if (propLang.isNotEmpty()) {
                val raw = if (propCountry.isNotEmpty()) "$propLang-$propCountry" else propLang
                return AppLocale.normalize(raw)
            }
        }

        capturedSystemTag?.let {
            if (first == null) return it
        }
        val detected = AppLocale.normalize(first?.toLanguageTag() ?: Locale.getDefault().toLanguageTag())
        if (capturedSystemTag == null) {
            capturedSystemTag = detected
        }
        return detected
    }

    /** Initialize active locale on Application startup and sync two-way with Android 13+ [LocaleManager]. */
    @SuppressLint("ApplySharedPref")
    fun init(context: Context) {
        // Capture OS locale before mutating Locale.setDefault.
        val osTag = systemLocaleTag(context)
        val prefs = prefs(context)
        var pref = AppLocale.normalizePreference(prefs.getString(KEY_PREF, AppLocale.AUTO))

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !isRobolectric()) {
            runCatching {
                val lm = context.getSystemService(LocaleManager::class.java)
                if (lm != null) {
                    val appLocales = lm.applicationLocales
                    val managerPref = if (appLocales.isEmpty) {
                        AppLocale.AUTO
                    } else {
                        AppLocale.normalize(appLocales[0].toLanguageTag())
                    }
                    val lastSynced = prefs.getString(KEY_MANAGER_SYNCED, null)
                    if (lastSynced != null && managerPref != lastSynced) {
                        // User changed per-app language in Android system settings.
                        pref = managerPref
                        prefs.edit(commit = true) {
                            putString(KEY_PREF, pref)
                            putString(KEY_MANAGER_SYNCED, pref)
                        }
                    } else {
                        if (managerPref != pref) {
                            lm.applicationLocales = toLocaleList(pref)
                        }
                        if (lastSynced != pref) {
                            prefs.edit(commit = true) {
                                putString(KEY_MANAGER_SYNCED, pref)
                            }
                        }
                    }
                }
            }
        }

        _preferenceFlow.value = pref
        val effective = if (pref == AppLocale.AUTO) osTag else AppLocale.normalize(pref)
        AppLocale.set(effective, syncJvmDefault = true)
    }

    /** Read persisted preference (`"auto" | "zh-Hans" | "en" | "de" | "es"`). */
    fun readStoredPreference(context: Context): String =
        AppLocale.normalizePreference(prefs(context).getString(KEY_PREF, AppLocale.AUTO))

    /** Persist user language preference, update [AppLocale], sync [LocaleManager], and trigger UI refresh. */
    @SuppressLint("ApplySharedPref")
    fun setPreference(context: Context, preference: String, recreateActivity: Boolean = true) {
        val normalized = AppLocale.normalizePreference(preference)
        prefs(context).edit(commit = true) {
            putString(KEY_PREF, normalized)
            putString(KEY_MANAGER_SYNCED, normalized)
        }
        _preferenceFlow.value = normalized

        val effective = resolveEffective(context, normalized)
        val changed = AppLocale.current != effective
        AppLocale.set(effective, syncJvmDefault = true)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !isRobolectric()) {
            runCatching {
                val lm = context.getSystemService(LocaleManager::class.java)
                val target = toLocaleList(normalized)
                if (lm != null && lm.applicationLocales != target) {
                    lm.applicationLocales = target
                }
            }
        } else if (recreateActivity && changed) {
            (findActivity(context) as? MainActivity)?.recreate()
        }
    }

    /** Wrap [base] context with the active application locale for [Activity.attachBaseContext] & DreamService. */
    fun wrapContext(base: Context): Context {
        val osTag = systemLocaleTag(base)
        val pref = readStoredPreference(base)
        if (_preferenceFlow.value != pref) {
            _preferenceFlow.value = pref
        }
        val effective = if (pref == AppLocale.AUTO) osTag else AppLocale.normalize(pref)
        if (AppLocale.current != effective) {
            AppLocale.set(effective, syncJvmDefault = true)
        }
        val javaLoc = AppLocale.javaLocale(effective)
        val config = Configuration(base.resources.configuration)
        config.setLocale(javaLoc)
        config.setLayoutDirection(javaLoc)
        return base.createConfigurationContext(config)
    }

    /** `"跟随系统 · 简体中文"` / `"Follow system · English"` showing the resolved OS language. */
    fun followSystemOptionLabel(context: Context? = null, locale: String = AppLocale.current): String {
        val activeAutonym = AppLocale.autonym(systemLocaleTag(context))
        return TvStrings.languageFollowSystemActive(activeAutonym, locale)
    }

    /** Current preference display label for Accounts settings button. */
    fun activeSummaryLabel(
        preference: String = currentPreference,
        context: Context? = null,
        locale: String = AppLocale.current,
    ): String = if (AppLocale.normalizePreference(preference) == AppLocale.AUTO) {
        followSystemOptionLabel(context, locale)
    } else {
        AppLocale.autonym(preference)
    }

    /** Test hook to simulate different OS system locales under Robolectric. */
    fun setSystemLocaleForTest(tag: String?, context: Context? = null) {
        testSystemLocaleOverride = tag
        capturedSystemTag = tag?.let(AppLocale::normalize)
        if (context != null) {
            val pref = readStoredPreference(context)
            _preferenceFlow.value = pref
            AppLocale.set(resolveEffective(context, pref), syncJvmDefault = true)
        }
    }

    private fun resolveEffective(context: Context, preference: String): String =
        if (preference == AppLocale.AUTO) systemLocaleTag(context) else AppLocale.normalize(preference)

    private fun prefs(context: Context) =
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    @RequiresApi(Build.VERSION_CODES.TIRAMISU)
    private fun toLocaleList(preference: String): LocaleList =
        if (preference == AppLocale.AUTO) LocaleList.getEmptyLocaleList() else LocaleList.forLanguageTags(preference)

    private fun isRobolectric(): Boolean =
        Build.FINGERPRINT.equals("robolectric", ignoreCase = true)

    private tailrec fun findActivity(context: Context?): Activity? = when (context) {
        is Activity -> context
        is ContextWrapper -> findActivity(context.baseContext)
        else -> null
    }
}
