@file:androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)

package io.movieclaw.android.feature.player

import android.app.PictureInPictureParams
import android.content.Context
import android.content.pm.ActivityInfo
import android.media.AudioManager
import android.util.Rational
import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.calculateEndPadding
import androidx.compose.foundation.layout.calculateStartPadding
import androidx.compose.foundation.layout.displayCutout
import androidx.compose.material.icons.rounded.VideoLibrary
import androidx.compose.ui.draw.blur
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.util.lerp
import io.movieclaw.android.core.designsystem.RemoteImage
import io.movieclaw.core.playback.EpisodePickerText
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.offset
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material.icons.rounded.Brightness6
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ClosedCaption
import androidx.compose.material.icons.rounded.SkipNext
import androidx.compose.material.icons.rounded.Replay10
import androidx.compose.material.icons.rounded.Forward10
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.LockOpen
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PictureInPictureAlt
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.VolumeUp
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.media3.ui.compose.ContentFrame
import dagger.hilt.android.lifecycle.HiltViewModel
import io.movieclaw.android.core.designsystem.Accent
import io.movieclaw.android.core.designsystem.AccentStrong
import io.movieclaw.android.core.designsystem.Skippable
import io.movieclaw.android.core.designsystem.GlassCard
import androidx.compose.foundation.layout.heightIn
import io.movieclaw.android.core.designsystem.McFormat
import io.movieclaw.android.core.designsystem.GlassCapsule
import io.movieclaw.android.core.designsystem.McType
import io.movieclaw.android.core.designsystem.Success
import io.movieclaw.android.core.designsystem.TextMuted
import io.movieclaw.android.core.playback.PlaybackSessionHolder
import io.movieclaw.android.core.session.SessionRepository
import io.movieclaw.android.i18n.MobileStrings
import io.movieclaw.core.model.generated.PlaybackDecisionView
import io.movieclaw.core.playback.Phase
import io.movieclaw.core.playback.PlaybackController
import io.movieclaw.core.playback.PlaybackSpeeds
import io.movieclaw.core.playback.QualitySuggestion
import io.movieclaw.core.playback.SkipNotice
import io.movieclaw.core.playback.SkipSegments
import javax.inject.Inject
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * 播放页是应用级会话（PlaybackSessionHolder）的视图：播放不随页面销毁停止，退到后台继续由 MediaSessionService 保活；
 * 显式返回（BackHandler）才结束会话并冲刷进度。
 *
 * 播放本身全在与 TV 共用的统一引擎（core PlaybackController）里：协商、起播、失败兜底（重连 / 改走服务端流 / 逐级降档）、
 * 上报、选轨与记忆、跳过片头片尾、下一集。这里只有手机的控制层：手势、锁屏、亮度音量、画中画、倍速、字幕外观。
 */
@HiltViewModel
class PlayerViewModel @Inject constructor(
    private val holder: PlaybackSessionHolder,
    private val sessionRepository: SessionRepository,
    private val subtitleStyles: io.movieclaw.android.core.playback.SubtitleStyleStore,
    private val screenPrefs: io.movieclaw.android.core.playback.ScreenPrefs,
) : ViewModel() {

    /** 上次手势调出来的播放页亮度（本机记忆；进播放页套上，退出仍把系统亮度还回去） */
    private val _playerBrightness = MutableStateFlow<Float?>(null)
    val playerBrightness = _playerBrightness.asStateFlow()

    init {
        viewModelScope.launch { _playerBrightness.value = screenPrefs.playerBrightness() }
    }

    fun rememberBrightness(value: Float) {
        _playerBrightness.value = value
        viewModelScope.launch { screenPrefs.rememberBrightness(value) }
    }

    /** 字幕外观（字号/时间轴/位置/背景），存本机；改完立刻重画 */
    val subtitleStyle = subtitleStyles.style

    fun updateSubtitleStyle(
        transform: (io.movieclaw.android.core.playback.SubtitleStyle) -> io.movieclaw.android.core.playback.SubtitleStyle,
    ) = subtitleStyles.update(transform)

    val state = holder.state

    /** 选集面板的剧照按成员身份取图（分享访客的图地址本身就是绝对地址，见 RemoteImage） */
    val imageOrigin: String? get() = sessionRepository.ui.value.origin

    fun exit() = holder.exit()
}

@Composable
fun PlayerScreen(onExit: () -> Unit, vm: PlayerViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val subStyle by vm.subtitleStyle.collectAsStateWithLifecycle()
    // 上次手势记下的播放页亮度（本机）：进页套上，退出仍把系统亮度还回去
    val brightnessMemory by vm.playerBrightness.collectAsStateWithLifecycle()

    val activity = androidx.activity.compose.LocalActivity.current
    DisposableEffect(Unit) {
        val previous = activity?.requestedOrientation
        activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        // 沉浸式：播放页要满屏，手机的状态栏与手势条也得收起来
        // （退出播放时原样恢复）。系统栏隐藏后从边缘划入会临时浮出，
        // 与 iOS 的全屏播放器一致。
        val window = activity?.window
        val controller = window?.let { androidx.core.view.WindowCompat.getInsetsController(it, it.decorView) }
        val previousBehavior = controller?.systemBarsBehavior
        controller?.systemBarsBehavior =
            androidx.core.view.WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        controller?.hide(androidx.core.view.WindowInsetsCompat.Type.systemBars())
        onDispose {
            controller?.systemBarsBehavior = previousBehavior
                ?: androidx.core.view.WindowInsetsControllerCompat.BEHAVIOR_DEFAULT
            controller?.show(androidx.core.view.WindowInsetsCompat.Type.systemBars())
            activity?.requestedOrientation = previous ?: ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        }
    }
    BackHandler { vm.exit(); onExit() }

    Box(Modifier.fillMaxSize().background(Color.Black)) {
        when (val s = state) {
            PlaybackSessionHolder.State.Idle -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text(MobileStrings.libPlayerPlaybackEnded(), style = McType.footnote, color = TextMuted)
            }
            PlaybackSessionHolder.State.Opening -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator(color = Accent)
            }
            is PlaybackSessionHolder.State.Failed -> FailedPane(
                message = s.message,
                suggestion = null,
                onRetry = null,
                onBack = { vm.exit(); onExit() },
            )
            is PlaybackSessionHolder.State.Playing -> PlayingSurface(
                active = s.active,
                imageOrigin = if (s.active.guest) null else vm.imageOrigin,
                onExit = { vm.exit(); onExit() },
                subStyle = subStyle,
                onSubStyle = vm::updateSubtitleStyle,
                brightnessMemory = brightnessMemory,
                onRememberBrightness = vm::rememberBrightness,
            )
        }
    }
}

private data class ScrubState(val baseMs: Long, val targetMs: Long)

private data class LevelHud(val brightness: Boolean, val level: Float, val generation: Long)

/** 菜单里的一条轨（音轨 / 字幕共用）：放不了的轨带原因，置灰显示 */
private data class TrackItem(val ref: String, val label: String, val unavailableReason: String? = null)

@Composable
private fun PlayingSurface(
    active: PlaybackSessionHolder.Active,
    /** 选集面板取剧照的服务器地址；分享访客为 null */
    imageOrigin: String?,
    onExit: () -> Unit,
    subStyle: io.movieclaw.android.core.playback.SubtitleStyle,
    onSubStyle: ((io.movieclaw.android.core.playback.SubtitleStyle) -> io.movieclaw.android.core.playback.SubtitleStyle) -> Unit,
    /** 上次手势调出来的播放页亮度（本机记忆）；PlayingSurface 拿不到 VM，从外面递进来 */
    brightnessMemory: Float?,
    onRememberBrightness: (Float) -> Unit,
) {
    val context = LocalContext.current
    val activity = androidx.activity.compose.LocalActivity.current
    val controller = active.controller
    val state by controller.state.collectAsStateWithLifecycle()
    val engineCues by controller.cues.collectAsStateWithLifecycle()
    val scope = rememberCoroutineScope()
    val trickplay = remember(controller) { TrickplayImages(active.http, scope, controller::resolve) }
    val series = state.unit.isEpisode

    // 调了字幕时间轴：外挂文本字幕改由叠层按偏移画（Exo 解出的字幕时机挪不动）
    val timingAdjusted = subStyle.offsetSeconds != 0f
    LaunchedEffect(controller, timingAdjusted) { controller.setSubtitleTimingAdjusted(timingAdjusted) }

    // 后台（锁屏、切走）：手机接着放，引擎只停掉看门狗；回到前台探一次会话还在不在
    LifecycleEventEffect(Lifecycle.Event.ON_STOP) { controller.setBackgrounded(true) }
    LifecycleEventEffect(Lifecycle.Event.ON_START) { controller.setBackgrounded(false) }

    // 屏幕常亮：在放（或正要放）的时候；暂停久了让系统照常息屏
    val view = LocalView.current
    val keepOn = !state.paused || (state.wantsPlay && state.phase.isBusy)
    DisposableEffect(keepOn) {
        view.keepScreenOn = keepOn
        onDispose { view.keepScreenOn = false }
    }

    val positionMs = state.positionMs
    val durationMs = state.durationMs ?: 0L
    val playing = !state.paused

    var chromeVisible by remember { mutableStateOf(true) }
    var lastTapChromeState by remember { mutableStateOf(true) }
    var scrub by remember { mutableStateOf<ScrubState?>(null) }
    var levelHud by remember { mutableStateOf<LevelHud?>(null) }
    var holdSpeed by remember { mutableStateOf(false) }
    var scrubbing by remember { mutableStateOf(false) }
    var adjusting by remember { mutableStateOf(false) }
    var localNotice by remember { mutableStateOf<String?>(null) }
    // 有菜单开着就**不许自动隐藏控制层**：菜单是控制层的子节点，控制层一收，
    // 菜单跟着消失——表现就是"没动它自己突然隐藏了"（用户反馈）
    var menuOpen by remember { mutableStateOf(false) }
    // 选集面板（同 iPhone）：画面让到左边，面板靠右；点画面、✕、返回键收起
    var episodesOpen by remember(controller) { mutableStateOf(false) }
    var settingsOpen by remember(controller) { mutableStateOf(false) }
    // 画面缩放（iOS VideoDisplayMode 同款三档）：fit=完整显示 / fill=铺满裁切 / stretch=拉伸铺满
    var displayMode by androidx.compose.runtime.saveable.rememberSaveable { androidx.compose.runtime.mutableStateOf("fit") }
    var diagnosticsOpen by remember(controller) { mutableStateOf(false) }
    LaunchedEffect(controller, diagnosticsOpen) { controller.setDiagnosticsOpen(diagnosticsOpen) }
    val diagnostics by controller.diagnostics.collectAsState()

    fun seekTo(targetMs: Long) {
        val clamped = if (durationMs > 0) targetMs.coerceIn(0L, durationMs) else targetMs.coerceAtLeast(0L)
        controller.seekTo(clamped, exact = true, source = "scrub")
    }

    /** 相对跳转（双击两侧、±10 秒键）：按关键帧，快 */
    fun seekByRelative(deltaMs: Long) = controller.seekTo(controller.currentFileMs() + deltaMs, exact = false, source = "gesture")

    // 锁屏(iOS PlayerScreen):锁上后碰哪儿都不响应,点一下才唤出「解锁」键,3 秒自己收起。
    // 播放器全程横屏(见 PlayerScreen 的方向锁),所以锁屏键恒可用。
    var locked by remember { mutableStateOf(false) }
    var lockHint by remember { mutableStateOf(false) }
    LaunchedEffect(locked, lockHint) {
        if (locked && lockHint) {
            delay(3000)
            lockHint = false
        }
    }
    LaunchedEffect(locked) {
        if (locked) {
            chromeVisible = false
            lockHint = true
        }
    }

    fun closeEpisodes() {
        episodesOpen = false
        chromeVisible = true
    }
    // 返回键先收起选集面板（安卓的返回手势），收起后再按才退出播放
    BackHandler(enabled = episodesOpen) { closeEpisodes() }
    // 锁屏、出错 / 要用户同意时面板让开
    LaunchedEffect(locked, state.isModal) { if (locked || state.isModal) episodesOpen = false }

    // 控制层常显条件(iOS):暂停中 / 拖动中 / 调节中
    val mustStayVisible = !playing || scrubbing || adjusting || menuOpen || episodesOpen || settingsOpen
    var chromeActivity by remember { mutableLongStateOf(0L) }
    LaunchedEffect(chromeVisible, mustStayVisible, chromeActivity) {
        if (chromeVisible && !mustStayVisible) {
            delay(4000)
            chromeVisible = false
        }
    }
    LaunchedEffect(mustStayVisible) {
        if (mustStayVisible && !locked) chromeVisible = true
    }
    LaunchedEffect(localNotice) {
        if (localNotice != null) {
            delay(4000)
            localNotice = null
        }
    }
    LaunchedEffect(levelHud) {
        if (levelHud != null) {
            delay(1200)
            levelHud = null
        }
    }

    val audioManager = remember(context) { context.getSystemService(Context.AUDIO_SERVICE) as AudioManager }
    val initialBrightness = remember { activity?.window?.attributes?.screenBrightness }
    var maxVolume by remember { mutableFloatStateOf(audioManager.getStreamMaxVolume(AudioManager.STREAM_MUSIC).toFloat()) }
    var levelGeneration by remember { mutableLongStateOf(0L) }

    // 竖滑调整的**基准值**：在一次手势开始时取一次，之后用「基准 + 位移」算目标值。
    // 之前是每个事件都拿当前值再加一次累计位移（等于把位移算了 N 遍），所以「太敏感」、
    // 轻轻一划就冲到 0 或 100%（iOS `AdjustState(value, base)` 就是这里这个基准的用法）。
    var adjustBase by remember { mutableFloatStateOf(0f) }

    // 进播放页套上上次手势记下的亮度（本机记忆）；退出时仍把系统亮度还回去（iOS 同款）
    LaunchedEffect(brightnessMemory, activity) {
        brightnessMemory?.let { value ->
            activity?.window?.attributes = activity?.window?.attributes?.apply { screenBrightness = value }
        }
    }

    // 退出播放恢复进入前的屏幕亮度(iOS 同款)
    DisposableEffect(Unit) {
        onDispose {
            initialBrightness?.let { value ->
                activity?.window?.attributes = activity?.window?.attributes?.apply { screenBrightness = value }
            }
        }
    }

    BoxWithConstraints(Modifier.fillMaxSize().background(Color.Black)) {
        // 选集打开时画面让位（同 iPhone 横屏）：缩到左边成一张卡片、下面写集名简介，面板靠右，四周垫这一集剧照的氛围色。
        // 改的是画面的布局尺寸而不是缩放：视频在 SurfaceView 上，图层缩放管不到它（SurfaceView 也裁不出圆角，卡片是直角）
        val cutout = WindowInsets.displayCutout.asPaddingValues()
        val layoutDirection = LocalLayoutDirection.current
        val aspect = if (state.videoWidth > 0 && state.videoHeight > 0) state.videoWidth.toFloat() / state.videoHeight else 16f / 9f
        val stage = remember(maxWidth, maxHeight, aspect, cutout, layoutDirection) {
            EpisodeStageLayout.resolve(
                maxWidth.value, maxHeight.value,
                cutout.calculateStartPadding(layoutDirection).value, cutout.calculateEndPadding(layoutDirection).value, aspect,
            )
        }
        val animatedStageProgress by animateFloatAsState(
            if (episodesOpen) 1f else 0f,
            spring(dampingRatio = 0.86f, stiffness = Spring.StiffnessMediumLow),
            label = "episodes-stage",
        )
        val stageProgress = EpisodeStageLayout.visualProgress(animatedStageProgress)
        if (stageProgress > 0f) {
            val still = state.currentEpisode?.stillUrl ?: state.info?.posterUrl
            Box(Modifier.fillMaxSize().alpha(stageProgress)) {
                RemoteImage(
                    still, imageOrigin,
                    Modifier.fillMaxSize().blur(60.dp).alpha(0.55f),
                    aspect = 16f / 9f, guest = active.guest, fallback = {},
                )
                Box(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(Color.Black.copy(alpha = 0.35f), Color.Black.copy(alpha = 0.6f)))))
            }
        }
        val videoX = lerp(0f, stage.video.x, stageProgress)
        val videoY = lerp(0f, stage.video.y, stageProgress)
        val videoW = lerp(maxWidth.value, stage.video.width, stageProgress)
        val videoH = lerp(maxHeight.value, stage.video.height, stageProgress)
        Box(
            Modifier
                .offset(videoX.dp, videoY.dp)
                .size(videoW.dp, videoH.dp)
                .clip(RoundedCornerShape((EpisodeStageLayout.VIDEO_CORNER * stageProgress).dp)),
        ) {
            // 画面：统一引擎的播放器；ASS 特效字幕由 libass 画在它自己的叠加层上
            val frameScale = when (displayMode) {
                "fill" -> ContentScale.Crop
                "stretch" -> ContentScale.FillBounds
                else -> ContentScale.Fit
            }
            ContentFrame(player = controller.player, modifier = Modifier.fillMaxSize(), contentScale = frameScale, keepContentOnReset = true)
            AndroidView(factory = controller::assOverlay, modifier = Modifier.fillMaxSize())

            // 文本 / 图形字幕：服务端流的文本字幕与直连时引擎解出的字幕，都按用户的字幕外观画
            SubtitleOverlayLayer(
                text = rememberVttText(state.overlaySubtitleUrl, active.http, controller::currentFileMs, subStyle.offsetSeconds),
                engineCues = engineCues,
                videoWidth = state.videoWidth,
                videoHeight = state.videoHeight,
                style = subStyle,
                modifier = Modifier.fillMaxSize(),
            )
        }
        // 让位后画面下方：这一集的集名与简介（简介只给正在放的这一集，没看过的集不剧透）
        stage.caption?.let { caption ->
            if (stageProgress > 0f) {
                Column(
                    Modifier
                        .offset(caption.x.dp, (caption.y + (1f - stageProgress) * 10f).dp)
                        .width(caption.width.dp)
                        .alpha(stageProgress),
                    verticalArrangement = Arrangement.spacedBy(5.dp),
                ) {
                    Text(
                        EpisodePickerText.caption(state.unit.episode, state.currentEpisode?.name),
                        style = McType.headline, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    )
                    state.currentEpisode?.overview?.takeIf { it.isNotEmpty() }?.let {
                        Text(it, style = McType.caption, color = Color.White.copy(alpha = 0.66f), maxLines = 2, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
        }

        // 手势层:位于控制层之下的兄弟节点 —— 控件上的触摸不会落到这里(iOS 的排除区等价物)
        Box(
            Modifier
                .fillMaxSize()
                .playerGestures(
                    enabled = !locked && !state.isModal && !episodesOpen,
                    canHold = playing,
                    onTap = {
                        lastTapChromeState = chromeVisible
                        chromeVisible = if (mustStayVisible) true else !chromeVisible
                        chromeActivity += 1
                    },
                    onDoubleTap = { xRatio ->
                        chromeVisible = lastTapChromeState
                        when {
                            xRatio < 1f / 3f -> seekByRelative(-10_000)
                            xRatio > 2f / 3f -> seekByRelative(10_000)
                            else -> if (!mustStayVisible) chromeVisible = !chromeVisible
                        }
                        chromeActivity += 1
                    },
                    onScrubStart = {
                        scrubbing = true
                        scrub = ScrubState(controller.currentFileMs(), controller.currentFileMs())
                        chromeVisible = true
                    },
                    onScrubTo = { ratio ->
                        val base = scrub ?: ScrubState(controller.currentFileMs(), controller.currentFileMs())
                        val target = (base.baseMs + (ratio * PlayerGestureMath.FULL_SWEEP_SEEK_MS).toLong())
                            .coerceIn(0L, durationMs.coerceAtLeast(1L))
                        scrub = base.copy(targetMs = target)
                    },
                    onScrubEnd = {
                        scrub?.let { seekTo(it.targetMs) }
                        scrub = null
                        scrubbing = false
                    },
                    onAdjustStart = { brightness ->
                        adjusting = true
                        chromeVisible = true
                        chromeActivity += 1
                        // 基准只在手势开始时取一次（iOS 同款）：之后每个事件都是「基准 + 累计位移」
                        maxVolume = audioManager.getStreamMaxVolume(AudioManager.STREAM_MUSIC).toFloat()
                        adjustBase = if (brightness) {
                            val current = activity?.window?.attributes?.screenBrightness ?: 0.5f
                            if (current <= 0f) 0.5f else current
                        } else {
                            if (maxVolume <= 0f) 1f
                            else audioManager.getStreamVolume(AudioManager.STREAM_MUSIC).toFloat() / maxVolume
                        }
                    },
                    onAdjust = { brightness, delta ->
                        levelGeneration += 1
                        if (brightness) {
                            val next = (adjustBase + delta).coerceIn(0.05f, 1f)
                            activity?.window?.attributes = activity?.window?.attributes?.apply { screenBrightness = next }
                            levelHud = LevelHud(true, next, levelGeneration)
                        } else {
                            val next = (adjustBase + delta).coerceIn(0f, 1f)
                            audioManager.setStreamVolume(
                                AudioManager.STREAM_MUSIC,
                                (next * maxVolume).toInt().coerceIn(0, maxVolume.toInt()),
                                0,
                            )
                            levelHud = LevelHud(false, next, levelGeneration)
                        }
                    },
                    onAdjustEnd = {
                        adjusting = false
                        // 手势结束记一次（不是每个事件都写盘）：下一部片子起播时套上同一个亮度
                        activity?.window?.attributes?.screenBrightness
                            ?.takeIf { it > 0f }
                            ?.let { onRememberBrightness(it) }
                    },
                    onHoldStart = {
                        holdSpeed = true
                        controller.beginHoldSpeed(HOLD_SPEED)
                        localNotice = MobileStrings.libPlayerHoldFastForward(HOLD_SPEED.toInt())
                    },
                    onHoldEnd = {
                        if (holdSpeed) {
                            holdSpeed = false
                            controller.endHoldSpeed()
                            localNotice = null
                        }
                    },
                ),
        )

        // 选集开着：点面板以外的地方（画面、氛围色）收起，画面上不拖进度、不调亮度音量
        if (episodesOpen) {
            Box(
                Modifier
                    .fillMaxSize()
                    .pointerInput(Unit) { detectTapGestures { closeEpisodes() } }
                    .testTag("episodes-scrim"),
            )
        }

        // 倍速持有期间缓冲跟不上就自动退出(iOS:缓冲 < 1s 时退出并提示)
        LaunchedEffect(holdSpeed) {
            if (!holdSpeed) return@LaunchedEffect
            while (holdSpeed) {
                delay(400)
                val current = controller.state.value
                val buffered = (current.bufferedEndMs ?: 0L) - current.positionMs
                if (buffered in 0..1_000) {
                    holdSpeed = false
                    controller.endHoldSpeed()
                    localNotice = MobileStrings.libPlayerHoldSpeedBufferExit()
                    break
                }
            }
        }

        // 起播 / 换流 / 降档：说清楚卡在哪一段，带实时加载速度
        if (state.phase.isBusy && !state.isModal) {
            Column(
                Modifier
                    .align(Alignment.Center)
                    .offset((videoX + videoW / 2 - maxWidth.value / 2).dp, (videoY + videoH / 2 - maxHeight.value / 2).dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                CircularProgressIndicator(color = Color.White, strokeWidth = 2.dp, modifier = Modifier.size(34.dp))
                Spacer(Modifier.height(10.dp))
                Text(state.phase.busyLabel, style = McType.footnote, color = Color.White.copy(alpha = 0.85f))
                state.speedLabel?.let {
                    Text(it, style = McType.caption2, color = Color.White.copy(alpha = 0.6f))
                }
            }
        }

        // 定位预览(iOS:只显示,松手才跳;有 trickplay 时显示缩略图)
        scrub?.let { activeScrub ->
            Column(
                Modifier
                    .align(Alignment.TopCenter)
                    .padding(top = 72.dp)
                    .background(Color.Black.copy(alpha = 0.65f), RoundedCornerShape(10.dp))
                    .padding(horizontal = 14.dp, vertical = 8.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                trickplay.tile(state.trickplay, activeScrub.targetMs)?.let { tile ->
                    androidx.compose.foundation.Image(
                        bitmap = tile,
                        contentDescription = null,
                        contentScale = ContentScale.Fit,
                        modifier = Modifier
                            .width(160.dp)
                            .heightIn(max = 120.dp)
                            .clip(RoundedCornerShape(6.dp)),
                    )
                    Spacer(Modifier.height(6.dp))
                }
                Text(
                    McFormat.clock(activeScrub.targetMs),
                    style = McType.title2,
                    color = Color.White,
                )
                Text(
                    "${McFormat.clock(activeScrub.targetMs)} / ${McFormat.clock(durationMs)}",
                    style = McType.caption2,
                    color = Color.White.copy(alpha = 0.6f),
                )
                Spacer(Modifier.height(6.dp))
                Box(
                    Modifier
                        .width(160.dp)
                        .height(3.dp)
                        .background(Color.White.copy(alpha = 0.25f), RoundedCornerShape(3.dp)),
                ) {
                    Box(
                        Modifier
                            .fillMaxWidth((activeScrub.targetMs.toFloat() / durationMs.coerceAtLeast(1L)).coerceIn(0f, 1f))
                            .height(3.dp)
                            .background(AccentStrong, RoundedCornerShape(3.dp)),
                    )
                }
            }
        }

        // 亮度/音量 HUD(iOS LevelBar:图标 + 条 + 百分比)
        levelHud?.let { hud ->
            Row(
                Modifier
                    .align(Alignment.TopCenter)
                    .padding(top = 72.dp)
                    .background(Color.Black.copy(alpha = 0.65f), RoundedCornerShape(999.dp))
                    .padding(horizontal = 14.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(
                    if (hud.brightness) Icons.Rounded.Brightness6 else Icons.Rounded.VolumeUp,
                    contentDescription = null,
                    tint = Color.White,
                    modifier = Modifier.size(16.dp),
                )
                Spacer(Modifier.width(9.dp))
                Box(
                    Modifier
                        .width(96.dp)
                        .height(4.dp)
                        .background(Color.White.copy(alpha = 0.25f), RoundedCornerShape(4.dp)),
                ) {
                    Box(
                        Modifier
                            .fillMaxWidth(hud.level.coerceIn(0f, 1f))
                            .height(4.dp)
                            .background(Color.White, RoundedCornerShape(4.dp)),
                    )
                }
                Spacer(Modifier.width(9.dp))
                Text("${(hud.level * 100).toInt()}%", style = McType.caption, color = Color.White)
            }
        }

        // 操作提示(iOS flash:顶部玻璃条 4 秒)：本页的（倍速）优先，其次引擎的（沿用记忆、重连、改走服务端流…）
        (localNotice ?: state.notice)?.let { text ->
            Text(
                text,
                style = McType.footnote,
                color = Color.White,
                modifier = Modifier
                    .align(Alignment.TopCenter)
                    .padding(top = 24.dp)
                    .background(Color.Black.copy(alpha = 0.6f), RoundedCornerShape(999.dp))
                    .padding(horizontal = 14.dp, vertical = 7.dp),
            )
        }

        // 降质建议卡:最多一次;20 秒无操作引擎自己收起;绝不自动切换(iOS QualitySuggestion)
        val offer = state.qualityOffer
        if (offer != null && !locked) {
            QualityOfferCard(
                offer = offer,
                onAccept = controller::acceptQualityOffer,
                onKeep = controller::dismissQualityOffer,
                modifier = Modifier
                    .align(Alignment.TopCenter)
                    .padding(top = 76.dp, start = 24.dp, end = 24.dp),
            )
        }

        // 播放诊断（iOS 同款，从「画质」菜单打开）：左上角，竖向不压住屏幕中线以下的播放键
        diagnostics?.let { sections ->
            BoxWithConstraints(Modifier.fillMaxSize()) {
                PlayerDiagnosticsPanel(
                    sections = sections,
                    maxHeight = maxHeight * 0.62f,
                    onClose = { diagnosticsOpen = false },
                    modifier = Modifier
                        .align(Alignment.TopStart)
                        .padding(start = 16.dp, top = 72.dp),
                )
            }
        }

        // ── 跳过片头/片尾（docs/design/skip-intro.md §5，判定在引擎 SkipSegments）──
        // 位置进区间（终点前 3s 前）出按钮，点了跳到区间尾；与「下一集」卡片不同时出现。
        // 自动跳过（广告直接跳、片头按剧学）的提示占同一个位置、优先显示：撤回后回到片头里，提示收起才轮到按钮
        val skipNotice = state.skipNotice
        val skip = state.skipSegment
        if (skipNotice != null && !locked && !episodesOpen) {
            LaunchedEffect(skipNotice.id) {
                delay(skipNotice.durationMs)
                controller.expireSkipNotice(skipNotice.id)
            }
            val action: Pair<String, () -> Unit>? = when (skipNotice.kind) {
                SkipNotice.Kind.Skipped -> MobileStrings.libPlayerUndoSkip() to controller::undoAutoSkip
                SkipNotice.Kind.Learned -> MobileStrings.libPlayerDeclineAutoSkip() to controller::declineIntroAutoSkip
                SkipNotice.Kind.Forgot -> null
            }
            Row(
                Modifier
                    .align(Alignment.BottomEnd)
                    .padding(end = 16.dp, bottom = 96.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .background(GlassCapsule)
                    .border(1.dp, Color.White.copy(alpha = 0.22f), RoundedCornerShape(999.dp))
                    .padding(start = 16.dp, end = if (action == null) 16.dp else 5.dp, top = 5.dp, bottom = 5.dp)
                    .heightIn(min = 30.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(skipNotice.text, style = McType.subheadlineSemibold, color = Color.White)
                if (action != null) {
                    Text(
                        action.first,
                        style = McType.subheadlineSemibold,
                        color = Color.Black,
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .background(Color.White)
                            .clickable(onClick = action.second)
                            .padding(horizontal = 12.dp, vertical = 4.dp),
                    )
                }
            }
        } else if (skip != null && !locked && !episodesOpen) {
            Text(
                SkipSegments.label(skip),
                style = McType.subheadlineSemibold,
                color = Color.White,
                modifier = Modifier
                    .align(Alignment.BottomEnd)
                    .padding(end = 16.dp, bottom = 96.dp)
                    .clip(RoundedCornerShape(999.dp))
                    // iOS 是系统液态玻璃（`.buttonStyle(.glass)`）。播放页做不了真模糊：
                    // 视频在 SurfaceView 上（系统合成），Haze 抓不到它的像素；
                    // 所以取项目里那份「黑底等价」的玻璃（GlassCapsule 半透明灰底）+ 一圈淡白边。
                    .background(GlassCapsule)
                    .border(1.dp, Color.White.copy(alpha = 0.22f), RoundedCornerShape(999.dp))
                    .clickable(onClick = controller::skipCurrentSegment)
                    .padding(horizontal = 17.dp, vertical = 9.dp),
            )
        }

        // 片尾连播卡（iOS PlayerUpNextCard）：最后 40 秒、服务端认出的片尾起点、或已播完时出现。
        // 自动连播只在「服务端认出一直放到结尾的片尾」时武装：8 秒倒计时、连播 ≤3 集、任何用户操作清零
        // （人半睡着时别让 NAS 白转一晚上）。倒计时 = 「立即播放」按钮本身的填充。
        val next = state.nextEpisode
        if (state.showsUpNext && next != null && !locked && !episodesOpen) {
            val armed = state.autoNextArmed
            // 倒计时的钟挂在卡片上：卡片收起 / 换集 / 拖出片尾，循环随之取消。暂停冻住、播完照走（引擎里判）
            LaunchedEffect(armed, next.episodeNumber) {
                if (!armed) return@LaunchedEffect
                while (true) {
                    delay(100)
                    controller.advanceAutoNext(100)
                }
            }
            UpNextCard(
                episodeNumber = next.episodeNumber,
                label = next.name.orEmpty(),
                countdown = if (armed) state.autoNextProgress.toFloat() else null,
                onPlay = controller::playNext,
                onDismiss = controller::dismissUpNext,
                modifier = Modifier.align(Alignment.BottomEnd).padding(end = 16.dp, bottom = 120.dp),
            )
        }

        // 横屏锁屏键:左缘竖直居中(左手拇指落点),与控制层同时出现,锁上后换成解锁键
        if (chromeVisible && !locked && !episodesOpen) {
            Row(
                Modifier
                    .fillMaxSize()
                    .padding(start = 16.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                GlassRoundButton(Icons.Rounded.Lock, MobileStrings.libPlayerLockControls()) {
                    locked = true
                    lockHint = true
                }
            }
        }

        // 锁屏遮罩:盖住并吃掉所有触摸;点一下只唤出解锁键(与锁屏键同一位置,不用满屏找)
        if (locked) {
            Box(
                Modifier
                    .fillMaxSize()
                    .pointerInput(Unit) { detectTapGestures(onTap = { lockHint = true }) },
            ) {
                if (lockHint) {
                    Row(
                        Modifier.fillMaxSize().padding(start = 16.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        GlassRoundButton(Icons.Rounded.LockOpen, MobileStrings.libPlayerUnlockControls()) {
                            locked = false
                            lockHint = false
                            chromeVisible = true
                        }
                    }
                }
            }
        }

        if (chromeVisible && !episodesOpen) {
            val decision = controller.decision
            Column(Modifier.fillMaxSize()) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(Brush.verticalGradient(listOf(Color.Black.copy(alpha = 0.65f), Color.Transparent)))
                        // 横屏顶部没有安全区,顶距留 16 与左右边距一致(iOS PlayerLayout.topInset)
                        .padding(horizontal = 16.dp, vertical = 16.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = onExit) {
                        Icon(
                            Icons.AutoMirrored.Rounded.ArrowBack,
                            contentDescription = MobileStrings.libPlayerExitLandscape(),
                            tint = Color.White,
                        )
                    }
                    Column(Modifier.weight(1f)) {
                        Text(
                            state.info?.title ?: active.target.title,
                            style = McType.subheadlineSemibold,
                            color = Color.White,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        (state.episodeLabel ?: active.target.subtitle)?.let {
                            Text(it, style = McType.caption, color = Color.White.copy(alpha = 0.65f), maxLines = 1)
                        }
                    }
                    // ⋮：画质 / 倍速 / 播放诊断，从右侧滑出（PlayerSettingsPanel）
                    IconButton(onClick = { settingsOpen = true; controller.noteUserActivity() }, modifier = Modifier.testTag("player-more")) {
                        Icon(Icons.Rounded.MoreVert, contentDescription = MobileStrings.libCommonMore(), tint = Color.White)
                    }
                    IconButton(onClick = {
                        val aspect = if (state.videoWidth > 0 && state.videoHeight > 0) {
                            Rational(state.videoWidth, state.videoHeight)
                        } else {
                            Rational(16, 9)
                        }
                        activity?.enterPictureInPictureMode(
                            // 系统只收 1:2.39～2.39:1 的比例，超出的（超宽银幕）按 16:9
                            PictureInPictureParams.Builder()
                                .setAspectRatio(aspect.takeIf { it.toFloat() in 0.42f..2.39f } ?: Rational(16, 9))
                                .build()
                        )
                    }) {
                        Icon(Icons.Rounded.PictureInPictureAlt, contentDescription = MobileStrings.libPlayerPip(), tint = Color.White)
                    }
                    decision?.let { TierChip(it) }
                }
                Spacer(Modifier.weight(1f))
                val shownMs = scrub?.targetMs ?: positionMs
                val totalMs = durationMs.coerceAtLeast(1L)
                val fraction = (shownMs.toFloat() / totalMs.toFloat()).coerceIn(0f, 1f)
                Column(
                    Modifier
                        .fillMaxWidth()
                        .background(Brush.verticalGradient(listOf(Color.Transparent, Color.Black.copy(alpha = 0.78f))))
                        .padding(top = 8.dp, bottom = 12.dp),
                ) {
                    PlayerBottomControls(
                        series = series,
                        hasNext = state.nextEpisode != null,
                        onNext = controller::playNext,
                        onEpisodes = {
                            controller.noteUserActivity()
                            settingsOpen = false
                            episodesOpen = true
                        },
                        tracks = {
                            TrackMenuButton(
                                icon = Icons.Rounded.GraphicEq,
                                label = MobileStrings.libPlayerAudio(),
                                options = state.audioOptions.map { TrackItem(it.ref, it.label, it.unavailableReason) },
                                selectedRef = state.currentAudio,
                                includeOff = false,
                                onSelect = controller::selectAudio,
                                onExpandedChange = { menuOpen = it },
                            )
                            TrackMenuButton(
                                icon = Icons.Rounded.ClosedCaption,
                                label = MobileStrings.libPlayerSubtitles(),
                                options = state.subtitles.options.map { TrackItem(it.ref, it.label) } +
                                    state.subtitles.unavailable.map { TrackItem(it.ref, it.label, it.reason) },
                                selectedRef = state.selectedSubtitle,
                                includeOff = true,
                                onSelect = { ref -> controller.selectSubtitle(ref.takeIf { it != "off" }) },
                                burnableRefs = state.subtitles.options
                                    .filter {
                                        it.kind == "pgs" && it.ref == state.selectedSubtitle &&
                                            (!controller.subtitleCanRender(it.ref) || controller.decision?.video?.burnSubtitle == it.ref)
                                    }
                                    .map { it.ref }.toSet(),
                                burnedRef = controller.decision?.video?.burnSubtitle,
                                onBurn = controller::burnSubtitle,
                                onUnburn = controller::unburnSubtitle,
                                onExpandedChange = { menuOpen = it },
                                // 样式行**永远显示**：以前按"有没有选中字幕"决定显不显示，
                                // 关闭字幕时菜单就只剩上半截，看着像没显示全（用户反馈）
                                styleEditor = {
                                    SubtitleStyleEditor(
                                        style = subStyle,
                                        onChange = onSubStyle,
                                        subtitleActive = state.selectedSubtitle != null,
                                        // 直连时内封字幕由引擎解出，时机挪不动（外挂字幕调了时间轴会改由叠层画，可以调）
                                        timingFixed = state.engineSubtitles &&
                                            state.selectedSubtitle?.startsWith("embedded:") == true,
                                    )
                                },
                            )
                        },
                    )
                    Spacer(Modifier.height(10.dp))
                    // 进度条（实测：左右内距 35、轨 3px 白 30%、句柄 11 白点）
                    // BoxWithConstraints：句柄要按**真实条宽**摆，不能按固定 dp 猜
                    BoxWithConstraints(
                        Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 35.dp)
                            .height(14.dp)
                            // 点按 = 直接跳；**拖动 = 跟手预览，松手才跳**（iOS PlayerProgressBar 同款）
                            .pointerInput(totalMs) {
                                detectTapGestures { offset ->
                                    val target = (offset.x / size.width).coerceIn(0f, 1f) * totalMs
                                    seekTo(target.toLong())
                                }
                            }
                            .pointerInput(totalMs) {
                                detectHorizontalDragGestures(
                                    onDragStart = { offset ->
                                        val target = (offset.x / size.width).coerceIn(0f, 1f) * totalMs
                                        scrubbing = true
                                        scrub = ScrubState(target.toLong(), target.toLong())
                                        chromeVisible = true
                                    },
                                    onDragEnd = {
                                        scrub?.let { seekTo(it.targetMs) }
                                        scrub = null
                                        scrubbing = false
                                    },
                                    onDragCancel = {
                                        scrub = null
                                        scrubbing = false
                                    },
                                ) { change, _ ->
                                    val x = change.position.x.coerceIn(0f, size.width.toFloat())
                                    val target = (x / size.width) * totalMs
                                    val base = scrub ?: ScrubState(target.toLong(), target.toLong())
                                    scrub = base.copy(targetMs = target.toLong().coerceIn(0L, totalMs))
                                    change.consume()
                                }
                            },
                    ) {
                        val handleSize = 11.dp
                        val travel = maxWidth - handleSize
                        Box(
                            Modifier
                                .align(Alignment.CenterStart)
                                .fillMaxWidth()
                                .height(3.dp)
                                .clip(RoundedCornerShape(3.dp))
                                .background(Color.White.copy(alpha = 0.3f)),
                        )
                        Box(
                            Modifier
                                .align(Alignment.CenterStart)
                                .fillMaxWidth(fraction)
                                .height(3.dp)
                                .clip(RoundedCornerShape(3.dp))
                                .background(AccentStrong),
                        )
                        // 可跳过的段（片头、广告等，同 Apple 端）：琥珀色，画在已播放部分之上，与播放位置同一套文件时间和条宽
                        if (totalMs > 0) {
                            state.segments.orEmpty().filter { it.endMs > it.startMs }.forEach { segment ->
                                val from = segment.startMs.coerceIn(0L, totalMs).toFloat() / totalMs
                                val to = segment.endMs.coerceIn(0L, totalMs).toFloat() / totalMs
                                Box(
                                    Modifier.align(Alignment.CenterStart)
                                        .offset(x = maxWidth * from)
                                        .width((maxWidth * (to - from)).coerceAtLeast(2.dp))
                                        .height(3.dp)
                                        .clip(RoundedCornerShape(3.dp))
                                        .background(Skippable.copy(alpha = 0.9f)),
                                )
                            }
                        }
                        Box(
                            Modifier
                                .align(Alignment.CenterStart)
                                .offset(x = travel * fraction)
                                .size(handleSize)
                                .clip(CircleShape)
                                .background(Color.White),
                        )
                    }
                    Spacer(Modifier.height(6.dp))
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 35.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(McFormat.clock(shownMs), style = McType.caption, color = Color.White.copy(alpha = 0.7f))
                        Spacer(Modifier.weight(1f))
                        // 不是正常速度时常驻一个角标，免得忘了自己开着倍速（长按倍速另有提示）
                        if (state.speed != 1f && !holdSpeed) {
                            Text(
                                PlaybackSpeeds.short(state.speed),
                                style = McType.caption,
                                color = Color.White,
                                modifier = Modifier.padding(end = 8.dp).testTag("player-speed-badge"),
                            )
                        }
                        Text(
                            McFormat.clock(totalMs),
                            style = McType.caption,
                            color = Color.White.copy(alpha = 0.7f),
                        )
                    }
                }
            }
            if (!state.phase.isBusy) {
                PlayerCenterControls(
                    playing = playing,
                    onToggle = controller::togglePlay,
                    onSeekBack = { seekByRelative(-10_000) },
                    onSeekForward = { seekByRelative(10_000) },
                    modifier = Modifier.align(Alignment.Center),
                )
            }
        }

        // 选集面板：从右边滑进来，落在让位布局给它的位置
        AnimatedVisibility(
            visible = episodesOpen,
            enter = slideInHorizontally(spring(dampingRatio = 0.9f, stiffness = Spring.StiffnessMediumLow)) { it } + fadeIn(),
            exit = slideOutHorizontally(tween(260)) { it } + fadeOut(tween(200)),
            modifier = Modifier.offset(stage.drawer.x.dp, stage.drawer.y.dp).size(stage.drawer.width.dp, stage.drawer.height.dp),
        ) {
            PlayerEpisodeDrawer(
                title = state.title,
                currentSeason = state.unit.season,
                currentEpisode = state.unit.episode,
                playingEpisodes = state.episodes,
                seasons = controller.seasons,
                loadSeason = controller::loadSeason,
                onRefresh = controller::refreshEpisodes,
                positionMs = positionMs,
                durationMs = state.durationMs,
                paused = state.paused,
                imageOrigin = imageOrigin,
                guest = active.guest,
                onPick = { season, number, list ->
                    controller.playEpisode(season, number, list)
                    closeEpisodes()
                },
                onClose = ::closeEpisodes,
                modifier = Modifier.fillMaxSize(),
            )
        }

        PlayerSettingsPanel(
            visible = settingsOpen && !locked,
            quality = state.quality,
            qualityReason = controller.decision?.reason.orEmpty(),
            canPickQuality = !controller.isGuest,
            speed = state.speed,
            displayMode = displayMode,
            diagnosticsOpen = diagnosticsOpen,
            onSelectQuality = controller::selectQuality,
            onSelectSpeed = controller::selectSpeed,
            onSelectDisplayMode = { displayMode = it },
            onToggleDiagnostics = { diagnosticsOpen = !diagnosticsOpen },
            onDismiss = { settingsOpen = false },
        )

        // 错误页 / 要开启软件转码：盖在画面之上（引擎的错误都带原因与建议）
        when {
            state.infoError != null -> FailedPane(state.infoError!!, null, onRetry = null, onBack = onExit)
            state.phase == Phase.Error -> FailedPane(
                message = state.errorMessage ?: MobileStrings.libPlayerCannotPlay(),
                suggestion = state.errorSuggestion,
                onRetry = controller::retry,
                onBack = onExit,
            )
            state.phase == Phase.Consent -> state.pendingDecision?.let { pending ->
                var granting by remember(pending) { mutableStateOf(false) }
                var grantError by remember(pending) { mutableStateOf<String?>(null) }
                ConsentPane(
                    reason = pending.reason,
                    costHint = grantError ?: pending.costHint,
                    canGrant = controller.canGrantConsent && !granting,
                    onGrant = {
                        granting = true
                        scope.launch {
                            runCatching { controller.grantConsent() }
                                .onFailure { grantError = it.message ?: MobileStrings.libPlayerConsentEnableFailed() }
                            granting = false
                        }
                    },
                    onCancel = onExit,
                )
            }
        }
    }
}


/**
 * 中央走带区（iOS 同款）：后退 10 秒 · 播放/暂停 · 前进 10 秒，整组在画面正中，
 * 玻璃底与左缘锁屏键一致（38% 黑），亮画面上也看得清。
 */
@Composable
internal fun PlayerCenterControls(
    playing: Boolean,
    onToggle: () -> Unit,
    onSeekBack: () -> Unit,
    onSeekForward: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Row(
        modifier = modifier,
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(36.dp),
    ) {
        CenterGlassButton(Icons.Rounded.Replay10, MobileStrings.libPlayerSeekBack10(), 56.dp, 30.dp, onSeekBack)
        CenterGlassButton(
            if (playing) Icons.Rounded.Pause else Icons.Rounded.PlayArrow,
            if (playing) MobileStrings.libCommonPause() else MobileStrings.libCommonPlay(),
            72.dp, 40.dp, onToggle,
        )
        CenterGlassButton(Icons.Rounded.Forward10, MobileStrings.libPlayerSeekForward10(), 56.dp, 30.dp, onSeekForward)
    }
}

@Composable
private fun CenterGlassButton(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    size: androidx.compose.ui.unit.Dp,
    iconSize: androidx.compose.ui.unit.Dp,
    onClick: () -> Unit,
) {
    Box(
        Modifier
            .size(size)
            .clip(CircleShape)
            .background(Color.Black.copy(alpha = 0.38f))
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, contentDescription = label, tint = Color.White, modifier = Modifier.size(iconSize))
    }
}

/**
 * 进度条上方的工具行：左胶囊 = 音轨 / 字幕，右胶囊 =「选集 / 下一集」（同 iPhone，剧集才有；倍速在右上角 ⋮ 里）。
 * 「选集」带文字（只有图标认不出来），换集多数时候是看下一集，所以下一集单独一颗键直接换；没有下一集时置灰。
 * 两侧与进度条共用 35dp 边距。
 */
@Composable
internal fun PlayerBottomControls(
    series: Boolean,
    hasNext: Boolean,
    onNext: () -> Unit,
    onEpisodes: () -> Unit,
    tracks: @Composable () -> Unit,
) {
    Row(
        modifier = Modifier.fillMaxWidth().padding(horizontal = 35.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        GlassPill { tracks() }
        Spacer(Modifier.weight(1f))
        // 倍速在右上角 ⋮ 里（PlayerSettingsPanel）；电影这边就没有按钮了
        if (series) {
            GlassPill {
                Row(
                    Modifier
                        .height(36.dp)
                        .clip(CircleShape)
                        .clickable(onClick = onEpisodes)
                        .padding(start = 12.dp, end = 10.dp)
                        .testTag("player-episodes-button"),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Icon(Icons.Rounded.VideoLibrary, contentDescription = null, tint = Color.White, modifier = Modifier.size(20.dp))
                    Text(MobileStrings.libPlayerEpisodes(), style = McType.subSemibold, color = Color.White)
                }
                IconButton(onClick = onNext, enabled = hasNext, modifier = Modifier.testTag("player-next-episode")) {
                    Icon(Icons.Rounded.SkipNext, contentDescription = MobileStrings.libPlayerNextEpisode(),
                        tint = Color.White.copy(alpha = if (hasNext) 1f else 0.35f))
                }
            }
        }
    }
}

@Composable
private fun GlassPill(content: @Composable () -> Unit) {
    Row(
        Modifier
            .height(44.dp)
            .clip(CircleShape)
            .background(Color.Black.copy(alpha = 0.38f))
            .padding(horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) { content() }
}

/** 圆形玻璃图标键(锁屏/解锁):44 边 = 系统最小触控尺寸,玻璃底 38% 黑 */
@Composable
private fun GlassRoundButton(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    onClick: () -> Unit,
) {
    Box(
        Modifier
            .size(44.dp)
            .clip(CircleShape)
            .background(Color.Black.copy(alpha = 0.38f))
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, contentDescription = label, tint = Color.White, modifier = Modifier.size(22.dp))
    }
}

/**
 * 片尾连播卡（iOS `PlayerUpNextCard`）——手机横屏 = iOS「高度紧」那一档（紧凑款）：
 * 宽 252、圆角 26、内距 14、**不放剧照**；眉题「即将播放 · N 秒」（等宽数字、白 50%）、
 * 集号（白 70%）、集名（semibold、白、最多两行）；右上 ✕（可见圆 28、白 14% 底、触控 44）；
 * 底部「立即播放」——**黑字白底高 34 的胶囊，倒计时就是它上面的白色填充**（白 35% 底打满即换集），
 * 不倒计时是实心白。平板（高度不紧）才有左剧照 112×63，等安卓平板适配时按 iOS 的
 * `verticalSizeClass` 再补这一档（见 preview-player-skip-ios.html 的竖屏开关）。
 */
@Composable
private fun UpNextCard(
    episodeNumber: Long,
    label: String,
    /** 倒计时进度 0...1（引擎的 autoNextProgress）；null = 不倒计时（实心白按钮） */
    countdown: Float?,
    onPlay: () -> Unit,
    onDismiss: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val progress = countdown?.coerceIn(0f, 1f)
    // iOS：眉题「即将播放 · N 秒」，秒数向上取整、最少 1
    val countdownSeconds = SkipSegments.AUTO_NEXT_MS / 1000f
    val leftSec = progress?.let { kotlin.math.ceil((1f - it) * countdownSeconds).toInt().coerceAtLeast(1) }
    Column(
        modifier
            .width(252.dp)
            .clip(RoundedCornerShape(26.dp))
            // 播放页的玻璃只能是「黑底等价」（视频在 SurfaceView 上，Haze 抓不到像素）：
            // 近 iOS `Glass.regular + 黑 35%` 的观感——半透明深底 + 一圈白 12% 描边
            .background(Color(0xFF121316).copy(alpha = 0.55f))
            .border(1.dp, Color.White.copy(alpha = 0.12f), RoundedCornerShape(26.dp))
            .padding(14.dp),
    ) {
        Row(verticalAlignment = Alignment.Top) {
            Column(Modifier.weight(1f)) {
                Text(
                    if (leftSec != null) MobileStrings.libPlayerUpNextCountdown(leftSec) else MobileStrings.libPlayerUpNext(),
                    style = TextStyle(fontSize = 11.sp, fontFeatureSettings = "tnum"),
                    color = Color.White.copy(alpha = 0.5f),
                )
                Spacer(Modifier.height(2.dp))
                Text(
                    MobileStrings.libPlayerEpisodeNumber(episodeNumber),
                    style = McType.caption,
                    color = Color.White.copy(alpha = 0.7f),
                )
                if (label.isNotEmpty()) {
                    Spacer(Modifier.height(2.dp))
                    Text(
                        label,
                        style = McType.subheadlineSemibold,
                        color = Color.White,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            // ✕：可见圆 28 + 触控 44（负 padding 把触控区往角上贴，不撑高排版——iOS 同款）
            Box(
                Modifier
                    .offset(x = 8.dp, y = (-8).dp)
                    .size(44.dp)
                    .clickable(onClick = onDismiss),
                contentAlignment = Alignment.Center,
            ) {
                Box(
                    Modifier.size(28.dp).clip(CircleShape).background(Color.White.copy(alpha = 0.14f)),
                    contentAlignment = Alignment.Center,
                ) {
                    Text("✕", fontSize = 11.sp, fontWeight = FontWeight.Bold, color = Color.White.copy(alpha = 0.8f))
                }
            }
        }
        Spacer(Modifier.height(12.dp))
        // 立即播放：黑字、高 34、胶囊；倒计时 = 白 35% 底上白色左→右填充（iOS 同款）
        Box(
            Modifier
                .fillMaxWidth()
                .height(34.dp)
                .clip(RoundedCornerShape(999.dp))
                .background(if (progress == null) Color.White else Color.White.copy(alpha = 0.35f))
                .clickable(onClick = onPlay),
            contentAlignment = Alignment.Center,
        ) {
            if (progress != null) {
                Box(
                    Modifier
                        .align(Alignment.CenterStart)
                        .fillMaxHeight()
                        .fillMaxWidth(progress)
                        .background(Color.White),
                )
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                Icon(Icons.Rounded.PlayArrow, contentDescription = null, tint = Color.Black, modifier = Modifier.size(15.dp))
                Text(MobileStrings.libPlayerPlayNow(), style = McType.caption, fontWeight = FontWeight.SemiBold, color = Color.Black)
            }
        }
    }
}

private const val HOLD_SPEED = 2f

/** 降质建议卡(iOS PlayerQualityOfferView):窄卡、圆角 22、两个按钮 */
@Composable
private fun QualityOfferCard(
    offer: QualitySuggestion.Offer,
    onAccept: () -> Unit,
    onKeep: () -> Unit,
    modifier: Modifier = Modifier,
) {
    // 引擎给的是比特每秒，格式化按字节每秒
    val measuredText = McFormat.speed(offer.measuredBps / 8)
    val requiredText = McFormat.speed(offer.requiredBps / 8)
    Column(
        modifier
            .width(420.dp)
            .background(Color.Black.copy(alpha = 0.78f), RoundedCornerShape(22.dp))
            .padding(16.dp),
    ) {
        Text(MobileStrings.libPlayerSlowNetworkTitle(), style = McType.subheadlineSemibold, color = Color.White)
        Spacer(Modifier.height(6.dp))
        Text(
            if (measuredText.isNotEmpty() && requiredText.isNotEmpty()) {
                MobileStrings.libPlayerSlowNetworkWithSpeed(measuredText, requiredText, offer.maxHeight)
            } else {
                MobileStrings.libPlayerSlowNetworkNoSpeed(offer.maxHeight)
            },
            style = McType.footnote,
            color = Color.White.copy(alpha = 0.75f),
            lineHeight = 19.sp,
        )
        Spacer(Modifier.height(12.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            TextButton(onClick = onKeep, modifier = Modifier.weight(1f)) {
                Text(MobileStrings.libPlayerKeepCurrentQuality(), style = McType.footnote, color = Color.White.copy(alpha = 0.85f))
            }
            Button(
                onClick = onAccept,
                shape = RoundedCornerShape(10.dp),
                colors = ButtonDefaults.buttonColors(containerColor = AccentStrong, contentColor = Color(0xFF0A0E12)),
                modifier = Modifier.weight(1f),
            ) {
                Text(MobileStrings.libPlayerSwitchToQuality(offer.maxHeight), style = McType.footnote)
            }
        }
    }
}

@Composable
private fun TrackMenuButton(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    options: List<TrackItem>,
    selectedRef: String?,
    includeOff: Boolean,
    onSelect: (String) -> Unit,
    /** PGS subtitle refs that may be explicitly burned by the server. */
    burnableRefs: Set<String> = emptySet(),
    burnedRef: String? = null,
    onBurn: ((String) -> Unit)? = null,
    onUnburn: (() -> Unit)? = null,
    /** 字幕菜单尾部的外观编辑器（iOS SubtitleStyleEditor）：只在选中某条字幕时出现 */
    styleEditor: (@Composable () -> Unit)? = null,
    /** 菜单开合通知：开着的时候控制层不能自动收起（否则菜单会跟着消失） */
    onExpandedChange: (Boolean) -> Unit = {},
) {
    Box {
        var expanded by remember { mutableStateOf(false) }
        // 只认 expanded：任何关闭路径（点条目 / 点外面 / 返回键）都会经过它，
        // 手写调用迟早会漏一处，那样 menuOpen 会永远停 true、控制层再也不自动隐藏
        LaunchedEffect(expanded) { onExpandedChange(expanded) }
        IconButton(onClick = { expanded = true }) {
            Icon(icon, contentDescription = label, tint = Color.White)
        }
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            if (includeOff) {
                DropdownMenuItem(
                    text = { TrackRow(MobileStrings.libPlayerSubtitlesOff(), selectedRef == null || selectedRef == "off") },
                    onClick = { onSelect("off"); expanded = false },
                )
            }
            options.forEach { option ->
                val reason = option.unavailableReason
                if (reason != null) {
                    // iOS 口径：拿不到/放不了的轨**置灰 + 写明原因**，而不是给一个点了没反应的选项
                    Column(
                        Modifier
                            .width(268.dp)
                            .padding(horizontal = 14.dp, vertical = 6.dp),
                    ) {
                        Text(
                            option.label,
                            style = McType.subheadline,
                            color = io.movieclaw.android.core.designsystem.TextFaint,
                        )
                        Text(reason, style = McType.caption2, color = io.movieclaw.android.core.designsystem.TextFaint)
                    }
                } else {
                    DropdownMenuItem(
                        text = { TrackRow(option.label, option.ref == selectedRef) },
                        onClick = { onSelect(option.ref); expanded = false },
                    )
                }
            }
            val burnRef = selectedRef?.takeIf { it in burnableRefs }
            val burnAction = onBurn
            if (burnRef != null && burnAction != null) {
                androidx.compose.material3.HorizontalDivider(color = io.movieclaw.android.core.designsystem.LineColor)
                DropdownMenuItem(
                    text = { Text(if (burnedRef == burnRef) MobileStrings.libPlayerUnburnAndTurnOff() else MobileStrings.libPlayerBurnPrompt()) },
                    onClick = {
                        if (burnedRef == burnRef) onUnburn?.invoke() else burnAction(burnRef)
                        expanded = false
                    },
                )
            }
            styleEditor?.let {
                androidx.compose.material3.HorizontalDivider(color = io.movieclaw.android.core.designsystem.LineColor)
                // 这几行**不能**用 DropdownMenuItem：那是「点一下关菜单」，而样式是连续调节
                it()
            }
        }
    }
}

/**
 * 菜单里的一行轨：左侧固定列宽的对勾标"当前用的是这条"（iOS `PlayerMenuRow` 同款）。 <!-- i18n-ignore -->
 * 之前只把选中的字改成浅灰蓝（#CDD6E6）——和正文的白（#F3F5F9）几乎看不出差别，
 * 用户反馈"选中后再打开面板不知道选了哪个"。 <!-- i18n-ignore -->
 */
@Composable
private fun TrackRow(label: String, active: Boolean) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.width(20.dp)) {
            Icon(
                Icons.Rounded.Check,
                contentDescription = null,
                tint = Color.White,
                modifier = Modifier
                    .size(16.dp)
                    .alpha(if (active) 1f else 0f),
            )
        }
        Spacer(Modifier.width(6.dp))
        Text(label, maxLines = 2)
    }
}

/**
 * 字幕外观（iOS `SubtitleStyleEditor`）：时间轴 ±0.1 秒（夹 ±30）、字号、位置、背景。
 * 行距 12、步进键 32 但触控区外扩到 44（相邻两行首尾相接、互不抢点，iOS 同款做法）。
 */
@Composable
private fun SubtitleStyleEditor(
    style: io.movieclaw.android.core.playback.SubtitleStyle,
    onChange: ((io.movieclaw.android.core.playback.SubtitleStyle) -> io.movieclaw.android.core.playback.SubtitleStyle) -> Unit,
    /** 当前有没有字幕在放：没有时这几行调了看不见效果，得说一句 */
    subtitleActive: Boolean,
    /** 当前字幕的时机由播放器定（直连时的内封轨）：时间轴这一行调了不生效，得说一句 */
    timingFixed: Boolean = false,
) {
    Column(Modifier.width(268.dp).padding(horizontal = 12.dp, vertical = 4.dp)) {
        if (!subtitleActive) {
            Text(
                MobileStrings.libPlayerSubtitleStyleInactiveHint(),
                style = McType.caption2,
                color = io.movieclaw.android.core.designsystem.TextFaint,
                modifier = Modifier.padding(bottom = 4.dp),
            )
        }
        SubStepRow(
            label = MobileStrings.libPlayerSubtitleTiming(),
            value = MobileStrings.libPlayerSubtitleSignedOffset(
                if (style.offsetSeconds > 0) "+" else "",
                style.offsetSeconds,
            ),
            onMinus = { onChange { it.copy(offsetSeconds = io.movieclaw.android.core.playback.SubtitleStyle.clampOffset(it.offsetSeconds - io.movieclaw.android.core.playback.SubtitleStyle.OFFSET_STEP)) } },
            onPlus = { onChange { it.copy(offsetSeconds = io.movieclaw.android.core.playback.SubtitleStyle.clampOffset(it.offsetSeconds + io.movieclaw.android.core.playback.SubtitleStyle.OFFSET_STEP)) } },
        )
        if (timingFixed) {
            Text(
                MobileStrings.libPlayerSubtitleTimingFixedHint(),
                style = McType.caption2,
                color = io.movieclaw.android.core.designsystem.TextFaint,
                modifier = Modifier.padding(bottom = 4.dp),
            )
        }
        SubStepRow(
            label = MobileStrings.libPlayerSubtitleFontSize(),
            value = String.format(java.util.Locale.US, "%.1f", style.fontPercent),
            onMinus = { onChange { it.copy(fontPercent = io.movieclaw.android.core.playback.SubtitleStyle.clampFont(it.fontPercent - io.movieclaw.android.core.playback.SubtitleStyle.FONT_STEP)) } },
            onPlus = { onChange { it.copy(fontPercent = io.movieclaw.android.core.playback.SubtitleStyle.clampFont(it.fontPercent + io.movieclaw.android.core.playback.SubtitleStyle.FONT_STEP)) } },
        )
        SubStepRow(
            // iOS 只写"位置"，但那个 8% 是「距画面底边」的意思，不写清用户会问"为什么不是 0"
            label = MobileStrings.libPlayerSubtitlePositionBottom(),
            value = "${style.bottomPercent.toInt()}%",
            onMinus = { onChange { it.copy(bottomPercent = io.movieclaw.android.core.playback.SubtitleStyle.clampPosition(it.bottomPercent - io.movieclaw.android.core.playback.SubtitleStyle.POSITION_STEP)) } },
            onPlus = { onChange { it.copy(bottomPercent = io.movieclaw.android.core.playback.SubtitleStyle.clampPosition(it.bottomPercent + io.movieclaw.android.core.playback.SubtitleStyle.POSITION_STEP)) } },
        )
        Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(MobileStrings.libPlayerSubtitleBackground(), style = McType.subheadline, color = Color.White.copy(alpha = 0.75f))
            Spacer(Modifier.weight(1f))
            androidx.compose.material3.Switch(
                checked = style.background,
                onCheckedChange = { next -> onChange { it.copy(background = next) } },
                colors = androidx.compose.material3.SwitchDefaults.colors(
                    checkedThumbColor = Color.White,
                    checkedTrackColor = AccentStrong,
                ),
            )
        }
        Text(
            MobileStrings.libPlayerSubtitleStyleSavedLocally(),
            style = McType.caption2,
            color = Color.White.copy(alpha = 0.4f),
        )
    }
}

@Composable
private fun SubStepRow(label: String, value: String, onMinus: () -> Unit, onPlus: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = McType.subheadline, color = Color.White.copy(alpha = 0.65f))
        Spacer(Modifier.weight(1f))
        SubStepButton(icon = "minus", description = MobileStrings.libPlayerStepDecrease(label), onClick = onMinus)
        Text(
            value,
            style = McType.subheadline,
            color = Color.White.copy(alpha = 0.9f),
            modifier = Modifier.width(72.dp),
            textAlign = androidx.compose.ui.text.style.TextAlign.Center,
        )
        SubStepButton(icon = "plus", description = MobileStrings.libPlayerStepIncrease(label), onClick = onPlus)
    }
}

@Composable
private fun SubStepButton(icon: String, description: String, onClick: () -> Unit) {
    val symbol = if (icon == "plus") Icons.Rounded.Add else Icons.Rounded.Remove
    Box(
        Modifier.size(32.dp).clip(CircleShape).clickable(onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Icon(symbol, contentDescription = description, tint = Color.White, modifier = Modifier.size(18.dp))
    }
}

@Composable
private fun TierChip(decision: PlaybackDecisionView) {
    val tier = (decision.tier ?: 0L).toInt()
    // 档位名照 iOS 的 tierLabels：**档 1 换壳直通、档 2 换壳+转音轨都不是"转码"**。
    // 旧版把所有非 0 档一律写成"转码"，用户看到的"全都在转码"有一大半是这么来的
    // （视频根本没重编，只是换了容器 / 转了一路音轨），也会把该不该转的排查方向带偏。
    val label = buildList {
        add(
            when (tier) {
                0 -> MobileStrings.libPlayerTierDirect()
                1 -> MobileStrings.libPlayerTierRemux()
                2 -> MobileStrings.libPlayerTierAudioTranscode()
                3 -> MobileStrings.libPlayerTierHwTranscode()
                4 -> MobileStrings.libPlayerTierSwTranscode()
                else -> MobileStrings.libPlayerTierOther(tier)
            }
        )
        if (tier >= 3) decision.video?.height?.let { add("${it}p") }
        if (decision.video?.toneMap == true) add(MobileStrings.libPlayerTierToneMap())
        decision.video?.burnSubtitle?.let { add(MobileStrings.libPlayerTierBurnSubtitle()) }
    }.joinToString(" · ")
    val direct = tier <= 1
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .background(Color.White.copy(alpha = 0.14f), RoundedCornerShape(999.dp))
            .padding(horizontal = 10.dp, vertical = 5.dp),
    ) {
        Box(
            Modifier
                .size(6.dp)
                .background(if (direct) Success else io.movieclaw.android.core.designsystem.Warning, CircleShape),
        )
        Spacer(Modifier.size(5.dp))
        Text(label, style = McType.caption2, color = Color.White)
    }
}

@Composable
private fun ConsentPane(reason: String, costHint: String?, canGrant: Boolean, onGrant: () -> Unit, onCancel: () -> Unit) {
    AlertDialog(
        onDismissRequest = onCancel,
        title = { Text(MobileStrings.libPlayerConsentTitle()) },
        text = {
            Column {
                Text(reason, style = McType.footnote, lineHeight = 20.sp)
                if (!costHint.isNullOrEmpty()) {
                    Spacer(Modifier.height(8.dp))
                    Text(costHint, style = McType.caption, color = TextMuted, lineHeight = 18.sp)
                }
            }
        },
        confirmButton = {
            Button(
                onClick = onGrant,
                // 访客（分享观看）没有设置权，只能看说明
                enabled = canGrant,
                colors = ButtonDefaults.buttonColors(containerColor = Accent, contentColor = Color(0xFF0A0E12)),
            ) { Text(MobileStrings.libPlayerConsentEnableAndPlay()) }
        },
        dismissButton = { TextButton(onClick = onCancel) { Text(MobileStrings.libCommonCancel()) } },
    )
}

@Composable
private fun FailedPane(message: String, suggestion: String?, onRetry: (() -> Unit)?, onBack: () -> Unit) {
    Box(Modifier.fillMaxSize().padding(32.dp), contentAlignment = Alignment.Center) {
        GlassCard {
            Text(MobileStrings.libPlayerCannotPlay(), style = McType.headline, color = Color.White)
            Spacer(Modifier.height(8.dp))
            Text(message, style = McType.footnote, color = Color.White.copy(alpha = 0.75f), lineHeight = 20.sp)
            if (!suggestion.isNullOrEmpty()) {
                Spacer(Modifier.height(6.dp))
                Text(suggestion, style = McType.caption, color = TextMuted, lineHeight = 18.sp)
            }
            Spacer(Modifier.height(14.dp))
            Row {
                // 重试：从刚才的位置接着放（引擎按失败处置重新开会话）
                onRetry?.let { retry -> TextButton(onClick = retry) { Text(MobileStrings.libCommonRetry(), color = Accent) } }
                TextButton(onClick = onBack) { Text(MobileStrings.libCommonBack(), color = Accent) }
            }
        }
    }
}
