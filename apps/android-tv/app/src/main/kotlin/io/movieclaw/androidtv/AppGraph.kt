package io.movieclaw.androidtv

import android.app.Application
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Build
import android.provider.Settings
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import io.movieclaw.core.model.generated.SessionView
import io.movieclaw.core.network.ClientIdentity
import io.movieclaw.core.network.ServerAddress
import io.movieclaw.core.network.generated.McApi
import io.movieclaw.core.playback.HdmiPassthrough
import io.movieclaw.androidtv.core.session.AppModel
import io.movieclaw.androidtv.core.session.LocalStore
import io.movieclaw.core.i18n.AppLocale
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import okhttp3.OkHttpClient
import java.util.TimeZone
import java.util.concurrent.TimeUnit

/**
 * 手写的依赖图（docs/design/androidtv-app.md §1 不上 Hilt）。和账号有关的都从 [model] 现取，
 * 切换账号时界面整棵重建（AppRoot 按账号做 key）。
 */
class AppGraph(app: Application) {
    val identity = ClientIdentity(
        appVersion = BuildConfig.VERSION_NAME,
        buildNumber = BuildConfig.VERSION_CODE.toLong(),
        model = Build.MODEL,
        osVersion = Build.VERSION.RELEASE,
    )

    /** 比页面活得久的协程：退出播放时的上报要在页面销毁后发完 */
    val appScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    val http: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .addInterceptor { chain ->
            chain.proceed(
                chain.request().newBuilder()
                    .header("User-Agent", identity.userAgent)
                    .header("Accept-Language", AppLocale.current)
                    .header("X-MovieClaw-Timezone", TimeZone.getDefault().id)
                    .build(),
            )
        }
        .build()

    /**
     * 有网络连上了（系统回调；订阅时已经连着的也算一次）。开机直达 MovieClaw 时 Wi-Fi 常比 App 晚几秒连上：
     * 首页一次都没加载成功时靠它立即重试，不等每分钟的定时刷新
     */
    val networkAvailable: Flow<Unit> = callbackFlow {
        val manager = app.getSystemService(ConnectivityManager::class.java)
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                trySend(Unit)
            }
        }
        manager.registerNetworkCallback(NetworkRequest.Builder().addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build(), callback)
        awaitClose { manager.unregisterNetworkCallback(callback) }
    }

    val store = LocalStore(app)

    /** App 自身更新（检查、经服务器下载、交给系统安装器） */
    val appUpdate = io.movieclaw.androidtv.ui.update.TvAppUpdate(app, http, appScope)

    /** 「设置 → 设备名称」里用户起的名字（如「客厅电视」），Android 7.1 以下没有这一项 */
    val deviceName: String =
        (if (Build.VERSION.SDK_INT >= 25) Settings.Global.getString(app.contentResolver, Settings.Global.DEVICE_NAME) else null)
            ?: Build.MODEL

    val model = AppModel(store, http, identity, deviceName)

    /** 系统首页「继续观看」 */
    val watchNext = io.movieclaw.androidtv.system.WatchNextPublisher(app, http)

    /** 待处理的深链（「继续观看」点进来、或冷启动带的），主界面取走后清空 */
    val deepLinks = kotlinx.coroutines.flow.MutableStateFlow<io.movieclaw.androidtv.system.DeepLink?>(null)

    /**
     * 首页 / 详情页大图上自动播放预告片段（「谁在看」页底部的开关）。默认关：电视盒子上多一路视频解码、
     * 每换一部就请求一次片段，整个 App 跟着卡；关着时大图只放静态剧照
     */
    var autoPreview by mutableStateOf(store.string(AUTO_PREVIEW) == "on")
        private set

    fun saveAutoPreview(on: Boolean) {
        autoPreview = on
        store.putString(AUTO_PREVIEW, if (on) "on" else null)
    }

    /**
     * 旧固件（API < 29 且未通过 HDMI 插拔广播报出透传编码）的强制 HDMI 透传开关（#1370）。
     * 按设备记住、默认关；开启后构造不传 Context 的 AudioSink 固定源码编码，失败自动回退本机解码。
     */
    var forceHdmiPassthrough by mutableStateOf(store.string(HdmiPassthrough.PREF_KEY) == "on")
        private set

    private val offerForceHdmiPassthrough = HdmiPassthrough.shouldOfferOption(app)

    /** 仅在旧系统未上报透传编码（或用户之前已开启）时在「谁在看」页露出，不干扰现代电视 */
    val showForceHdmiPassthrough: Boolean
        get() = forceHdmiPassthrough || offerForceHdmiPassthrough

    fun saveForceHdmiPassthrough(on: Boolean) {
        forceHdmiPassthrough = on
        store.putString(HdmiPassthrough.PREF_KEY, if (on) "on" else null)
    }

    /** 调试包：实验台让正在放的播放器跳到某个文件时间（毫秒，`am start … --el mc_seek_ms`），量跳转耗时用 */
    val labSeeks = kotlinx.coroutines.flow.MutableSharedFlow<Long>(extraBufferCapacity = 4)

    /** 调试包：实验台切音轨 / 字幕（`--es mc_audio embedded:2`、`--es mc_subtitle off`），量换轨耗时用 */
    val labTracks = kotlinx.coroutines.flow.MutableSharedFlow<Pair<String, String>>(extraBufferCapacity = 4)
}

private const val AUTO_PREVIEW = "stage_auto_preview"

/** 一个已登录账号的一切：服务器、令牌、带令牌的接口、会话（权限）。 */
class AccountSession(val server: ServerAddress, val token: String, val session: SessionView, val api: McApi) {
    val key: String get() = "$server#${session.username}"
}

val LocalGraph = compositionLocalOf<AppGraph> { error("LocalGraph 未提供") } // i18n-ignore
val LocalSession = compositionLocalOf<AccountSession> { error("LocalSession 未提供") } // i18n-ignore
