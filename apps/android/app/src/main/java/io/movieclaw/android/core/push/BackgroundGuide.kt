package io.movieclaw.android.core.push

import android.annotation.SuppressLint
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import androidx.core.net.toUri
import io.movieclaw.android.i18n.MobileStrings

/*
 * 后台运行引导：国产系统（vivo / OPPO / 小米 / 华为 / 荣耀…）默认会冻结、清理后台 App，
 * 前台服务也可能被杀。实时通知要稳定，需要用户手动放行几项。厂商设置页没有公开接口，
 * 这里按已知的页面逐个尝试，打不开就退回「应用详情」页，由文字说明指路。
 */
object BackgroundGuide {

    /** 每一步旁边的按钮打开哪里；null = 只能手动操作 */
    enum class Action { BATTERY_OPTIMIZATION, VENDOR_SETTINGS, APP_DETAILS }

    data class Step(val title: String, val detail: String, val action: Action?)

    fun isVivo(): Boolean = Build.MANUFACTURER.lowercase() in setOf("vivo", "iqoo")

    /** 给当前机型的步骤说明（vivo 写得最细，其他厂商给通用说法） */
    fun steps(): List<Step> {
        val maker = Build.MANUFACTURER.lowercase()
        val autostart = when {
            isVivo() -> MobileStrings.coreBgGuideAutostartVivo()
            maker == "xiaomi" || maker == "redmi" -> MobileStrings.coreBgGuideAutostartXiaomi()
            maker == "oppo" || maker == "oneplus" || maker == "realme" -> MobileStrings.coreBgGuideAutostartOppo()
            maker == "huawei" || maker == "honor" -> MobileStrings.coreBgGuideAutostartHuawei()
            else -> MobileStrings.coreBgGuideAutostartOther()
        }
        val battery = when {
            isVivo() -> MobileStrings.coreBgGuideBatteryVivo()
            maker == "xiaomi" || maker == "redmi" -> MobileStrings.coreBgGuideBatteryXiaomi()
            maker == "oppo" || maker == "oneplus" || maker == "realme" -> MobileStrings.coreBgGuideBatteryOppo()
            maker == "huawei" || maker == "honor" -> MobileStrings.coreBgGuideBatteryHuawei()
            else -> MobileStrings.coreBgGuideBatteryOther()
        }
        return listOf(
            Step(MobileStrings.coreBgGuideStepBatteryTitle(), MobileStrings.coreBgGuideStepBatteryDetail(), Action.BATTERY_OPTIMIZATION),
            Step(MobileStrings.coreBgGuideStepAutostartTitle(), autostart, Action.VENDOR_SETTINGS),
            Step(MobileStrings.coreBgGuideStepBackgroundTitle(), battery, Action.APP_DETAILS),
            Step(MobileStrings.coreBgGuideStepLockTitle(), MobileStrings.coreBgGuideStepLockDetail(), null),
        )
    }

    fun ignoringBatteryOptimizations(context: Context): Boolean =
        context.getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(context.packageName) ?: true

    /** 系统标准流程：直接弹「允许 MovieClaw 在后台运行？」；不支持就退到电池优化列表 */
    @SuppressLint("BatteryLife") // 实时通知就是这个权限的正当用途：用户主动开启后才引导
    fun requestIgnoreBatteryOptimizations(context: Context): Boolean =
        launchFirst(
            context,
            Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, "package:${context.packageName}".toUri()),
            Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS),
            appDetails(context),
        )

    /** 厂商的自启动 / 后台管理页；都打不开就退回应用详情 */
    fun openVendorBackgroundSettings(context: Context): Boolean =
        launchFirst(context, *(vendorIntents() + appDetails(context)).toTypedArray())

    fun openAppDetails(context: Context): Boolean = launchFirst(context, appDetails(context))

    private fun appDetails(context: Context) =
        Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, "package:${context.packageName}".toUri())

    private fun component(pkg: String, cls: String) = Intent().setComponent(ComponentName(pkg, cls))

    private fun vendorIntents(): List<Intent> {
        val maker = Build.MANUFACTURER.lowercase()
        return when {
            isVivo() -> listOf(
                component("com.vivo.permissionmanager", "com.vivo.permissionmanager.activity.BgStartUpManagerActivity"),
                component("com.iqoo.secure", "com.iqoo.secure.ui.phoneoptimize.BgStartUpManager"),
                component("com.iqoo.secure", "com.iqoo.secure.ui.phoneoptimize.AddWhiteListActivity"),
                component("com.vivo.permissionmanager", "com.vivo.permissionmanager.activity.PurviewTabActivity"),
                component("com.iqoo.secure", "com.iqoo.secure.MainActivity"),
            )
            maker == "xiaomi" || maker == "redmi" -> listOf(
                component("com.miui.securitycenter", "com.miui.permcenter.autostart.AutoStartManagementActivity"),
            )
            maker == "oppo" || maker == "oneplus" || maker == "realme" -> listOf(
                component("com.coloros.safecenter", "com.coloros.safecenter.permission.startup.StartupAppListActivity"),
                component("com.coloros.safecenter", "com.coloros.safecenter.startupapp.StartupAppListActivity"),
                component("com.oplus.safecenter", "com.oplus.safecenter.startupapp.StartupAppListActivity"),
            )
            maker == "huawei" || maker == "honor" -> listOf(
                component("com.huawei.systemmanager", "com.huawei.systemmanager.startupmgr.ui.StartupNormalAppListActivity"),
                component("com.hihonor.systemmanager", "com.hihonor.systemmanager.startupmgr.ui.StartupNormalAppListActivity"),
            )
            else -> emptyList()
        }
    }

    /** 逐个尝试：厂商页常常不导出或已改名，打不开（找不到 / 无权限）就试下一个 */
    private fun launchFirst(context: Context, vararg intents: Intent): Boolean = intents.any { intent ->
        runCatching { context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }.isSuccess
    }
}
