package io.movieclaw.android.feature.onboarding

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.EaseIn
import androidx.compose.animation.core.EaseOut
import androidx.compose.animation.core.tween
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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.blur
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.movieclaw.android.core.designsystem.AccentStrong
import io.movieclaw.android.core.designsystem.Danger
import io.movieclaw.android.core.designsystem.GlassCard
import io.movieclaw.android.core.designsystem.GlassCapsule
import io.movieclaw.android.core.designsystem.LineSoft
import io.movieclaw.android.core.designsystem.McType
import io.movieclaw.android.core.designsystem.TextFaint
import io.movieclaw.android.core.designsystem.TextMuted
import io.movieclaw.android.core.designsystem.TextPrimary
import io.movieclaw.android.i18n.LanguagePickerPill
import io.movieclaw.android.i18n.LocalAppLocale
import io.movieclaw.android.i18n.MobileStrings
import io.movieclaw.core.i18n.AppLocale
import kotlinx.coroutines.delay

/**
 * 登录 / 欢迎页 —— 与移动端网页同一个两段式（components/welcome-screen.tsx）：
 *
 *   · **首页**：星空（约 40 分钟转一圈）+ 行星地平线；片名「MovieClaw」46/300 衬线、
 *     字距从 12 收到 1，下面一道细线（0 → 28）与「智能影音服务器」13/字距 8；
 *     再下面是影史台词轮播（18 中文 / 13 斜体原文 / 11 出处 36%，**9 秒一句、点一下换**）；
 *     底部「登录」玻璃胶囊 188×54、17/字距 4。
 *   · **卡片**：片名缩到 0.72 留在顶部、台词与按钮让位；卡片从下方升起；
 *     标题 22 衬线、说明 14/62%、右上角 × 30×30；输入组圆角 16、白 5% 底、行间 8% 细线、
 *     每行 50 高、左侧 22 宽图标位；主按钮 50 高圆角 999、银白实底 17/600 深色字。
 *   · 实测片头时序：片名 2.4s@0.6s → 细线 1.2s@1.4s → 副标题 1.4s@1.6s → 台词 1.4s@2.2s → 按钮 1s@2.8s。
 *
 * 与网页的差异（App 侧必须）：网页由服务器托管、不需要地址，卡片只有账号密码；
 * App 是客户端，多一行「服务器地址」。网页的「30 天内记住我」本 App 无对应参数，故不渲染假控件。
 */
@Composable
fun LoginScreen(
    presetUsername: String?,
    presetServer: String? = null,
    onDone: (() -> Unit)? = null,
    vm: LoginViewModel = hiltViewModel(),
) {
    val ui by vm.ui.collectAsStateWithLifecycle()
    LaunchedEffect(presetUsername) { presetUsername?.let { vm.presetUsername(it) } }
    // 地址只在空的时候预填（不覆盖用户手输；iOS applyPrefill 同规则）
    LaunchedEffect(presetServer) { presetServer?.let { vm.presetServer(it) } }
    LaunchedEffect(ui.loggedIn) { if (ui.loggedIn) onDone?.invoke() }

    var cardStage by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf(false) }
    val lit = remember { Animatable(0f) }
    LaunchedEffect(Unit) { lit.animateTo(1f, tween(16)) }

    Box(Modifier.fillMaxSize().background(Color.Black).imePadding()) {
        StarfieldBackdrop()
        PlanetHorizon(reveal = lit.value)

        Column(
            Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 24.dp)
                .padding(bottom = 12.dp),
        ) {
            if (!(cardStage && editing)) {
                Row(
                    Modifier
                        .fillMaxWidth()
                        .padding(top = 8.dp),
                    horizontalArrangement = Arrangement.End,
                ) {
                    LanguagePickerPill()
                }
            }
            WelcomeMasthead(compact = cardStage, hidden = cardStage && editing, lit = lit.value)
            Spacer(Modifier.weight(1f))
            if (!cardStage) {
                FilmQuote()
                Spacer(Modifier.weight(1f))
                LoginButton { cardStage = true }
            } else {
                LoginCard(
                    ui = ui,
                    onServer = vm::onServer,
                    onUsername = vm::onUsername,
                    onPassword = vm::onPassword,
                    onConfirm = vm::onConfirm,
                    onDiscover = vm::discoverServer,
                    onSubmit = vm::submit,
                    onFocusChange = { editing = it },
                    onClose = { cardStage = false },
                )
            }
        }
    }
}

/** 片名：衬线 46/300，字距 12→1；细线与副标题按时序浮现 */
@Composable
private fun WelcomeMasthead(compact: Boolean, hidden: Boolean, lit: Float) {
    if (hidden) return
    LocalAppLocale.current
    val isZh = AppLocale.current == AppLocale.ZH_HANS
    val title = revealDelay(lit, 600, 2400)
    val rule = revealDelay(lit, 1400, 1200)
    val tagline = revealDelay(lit, 1600, 1400)
    Column(
        Modifier
            .fillMaxWidth()
            .graphicsLayer {
                val s = if (compact) 0.72f else 1f
                scaleX = s
                scaleY = s
                transformOrigin = TransformOrigin(0.5f, 0f)
            }
            .padding(top = if (compact) 4.dp else 58.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Row {
            Text(
                "Movie",
                style = McType.wordmark.copy(
                    fontFamily = FontFamily.Serif,
                    color = AccentStrong,
                    letterSpacing = (12f - 11f * title).sp,
                ),
                maxLines = 1,
            )
            Text(
                "Claw",
                style = McType.wordmark.copy(
                    fontFamily = FontFamily.Serif,
                    fontStyle = FontStyle.Italic,
                    color = AccentStrong,
                    letterSpacing = (12f - 11f * title).sp,
                ),
                maxLines = 1,
            )
        }
        Spacer(Modifier.height(14.dp))
        Box(
            Modifier
                .width((28f * rule).dp)
                .height(1.dp)
                .background(Color.White.copy(alpha = 0.5f)),
        )
        Spacer(Modifier.height(14.dp))
        Text(
            MobileStrings.shellLoginBrandTagline(),
            style = McType.caption.copy(
                fontFamily = FontFamily.Serif,
                color = TextMuted,
                letterSpacing = if (isZh) 8.sp else 1.sp,
                textAlign = TextAlign.Center,
            ),
            modifier = Modifier.graphicsLayer { alpha = tagline },
        )
    }
}

/**
 * 影史台词轮播（iOS `WelcomeView` 的 `quoteChange` 过渡）：9 秒一句、点一下换。
 * 旧句先走（0.45 秒上移 14、虚化 6、淡出），新句稍晚 0.25 秒、0.7 秒从下方 14 浮上来——
 * 两句只短暂交叠，读起来是一句接一句（原先旧句是「啪」地消失、新句才淡入，观感生硬）。
 * 一轮播完重新打乱顺序（iOS 同款）。
 */
@Composable
private fun FilmQuote() {
    var order by remember { mutableStateOf(QUOTES.indices.shuffled()) }
    var index by remember { mutableIntStateOf(0) }
    var leaving by remember { mutableStateOf<Quote?>(null) }
    /** 出场进度：0 → 1 = 旧句完全离场 */
    val out = remember { Animatable(0f) }
    /** 入场进度：0 → 1 = 新句完全在场 */
    val enter = remember { Animatable(0f) }
    var turn by remember { mutableIntStateOf(0) }

    fun next() {
        leaving = QUOTES[order[index]]
        index += 1
        if (index >= order.size) {
            order = QUOTES.indices.shuffled()
            index = 0
        }
        turn++
    }

    // 入场：从下方 0.7 秒浮上来（晚 0.25 秒起，首句同样）
    LaunchedEffect(turn) {
        enter.snapTo(0f)
        enter.animateTo(1f, tween(700, easing = EaseOut, delayMillis = 250))
    }
    // 出场：旧句 0.45 秒上移虚化淡出，走完撤下
    LaunchedEffect(turn) {
        if (turn == 0) return@LaunchedEffect
        out.snapTo(0f)
        out.animateTo(1f, tween(450, easing = EaseIn))
        leaving = null
    }
    // 9 秒一句（iOS `sceneDuration`）
    LaunchedEffect(turn) {
        delay(9_000)
        next()
    }

    Column(
        Modifier
            .fillMaxWidth()
            .heightIn(min = 150.dp)
            .clickable { next() },
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Bottom,
    ) {
        Box(contentAlignment = Alignment.BottomCenter) {
            leaving?.let { QuoteBlock(it, t = 1f - out.value, upward = true) }
            QuoteBlock(QUOTES[order[index]], t = enter.value, upward = false)
        }
    }
}

/** 一句台词文本块；`t` = 在场程度 0~1，`upward` = 离场时向上飘（入场从下方来） */
@Composable
private fun QuoteBlock(q: Quote, t: Float, upward: Boolean) {
    LocalAppLocale.current
    val isZh = AppLocale.current == AppLocale.ZH_HANS
    Column(
        Modifier
            .graphicsLayer {
                alpha = t
                translationY = (1f - t) * (if (upward) -14f else 14f)
            }
            .blur((6f * (1f - t)).dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(
            if (isZh) q.line else (q.original ?: q.english ?: q.line),
            style = McType.body.copy(
                fontFamily = FontFamily.Serif,
                color = TextPrimary,
                lineHeight = 30.sp,
                textAlign = TextAlign.Center,
            ),
        )
        if (isZh) {
            q.original?.let {
                Text(
                    it,
                    style = McType.caption.copy(
                        fontFamily = FontFamily.Serif,
                        fontStyle = FontStyle.Italic,
                        color = TextMuted,
                        lineHeight = 19.sp,
                        textAlign = TextAlign.Center,
                    ),
                )
            }
        }
        Text(
            if (isZh) {
                "——《${q.film}》${q.year}" // i18n-ignore: cinema quote content data
            } else {
                "— ${q.filmEnglish} · ${q.year}"
            },
            style = McType.micro.copy(fontFamily = FontFamily.Serif, color = TextFaint, letterSpacing = 2.sp),
        )
    }
}

@Composable
private fun LoginButton(onClick: () -> Unit) {
    LocalAppLocale.current
    val isZh = AppLocale.current == AppLocale.ZH_HANS
    val appear = revealDelay(1f, 2800, 1000)
    Box(
        Modifier
            .fillMaxWidth()
            .graphicsLayer { alpha = appear }
            .padding(bottom = 12.dp),
        contentAlignment = Alignment.Center,
    ) {
        Row(
            Modifier
                .height(54.dp)
                .widthIn(min = 188.dp)
                .clip(RoundedCornerShape(999.dp))
                .background(GlassCapsule)
                .border(1.dp, Color.White.copy(alpha = 0.08f), RoundedCornerShape(999.dp))
                .clickable(onClick = onClick)
                .padding(horizontal = 24.dp),
            horizontalArrangement = Arrangement.Center,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                MobileStrings.shellLoginAction(),
                style = McType.headline.copy(
                    fontFamily = FontFamily.Serif,
                    fontWeight = FontWeight.Normal,
                    color = TextPrimary,
                    letterSpacing = if (isZh) 4.sp else 0.5.sp,
                ),
            )
        }
    }
}

/** 登录卡（圆角 30 / 内边距 22；输入组圆角 16 + 8% 细线；主按钮 50 圆角 999） */
@Composable
private fun LoginCard(
    ui: LoginViewModel.UiState,
    onServer: (String) -> Unit,
    onUsername: (String) -> Unit,
    onPassword: (String) -> Unit,
    onConfirm: (String) -> Unit,
    onDiscover: () -> Unit,
    onSubmit: () -> Unit,
    onFocusChange: (Boolean) -> Unit,
    onClose: () -> Unit,
) {
    val focus = LocalFocusManager.current
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(30.dp))
            .background(GlassCard)
            .border(1.dp, LineSoft, RoundedCornerShape(30.dp))
            .padding(22.dp),
    ) {
        Row(verticalAlignment = Alignment.Top) {
            Column(Modifier.weight(1f)) {
                Text(
                    if (ui.needSetup) MobileStrings.shellLoginSetupTitle() else MobileStrings.shellLoginCardTitle(),
                    style = McType.title2.copy(fontFamily = FontFamily.Serif, color = TextPrimary),
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    if (ui.needSetup) MobileStrings.shellLoginSetupSubtitle() else MobileStrings.shellLoginCardSubtitle(),
                    style = McType.sub.copy(color = TextMuted, lineHeight = 22.sp),
                )
            }
            Box(
                Modifier
                    .size(30.dp)
                    .clip(CircleShape)
                    .background(Color.White.copy(alpha = 0.05f))
                    .border(1.dp, Color.White.copy(alpha = 0.08f), CircleShape)
                    .clickable { focus.clearFocus(); onClose() },
                contentAlignment = Alignment.Center,
            ) {
                Icon(Icons.Rounded.Close, contentDescription = MobileStrings.shellClose(), tint = TextMuted, modifier = Modifier.size(14.dp))
            }
        }
        Spacer(Modifier.height(16.dp))

        Column(
            Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(16.dp))
                .background(Color.White.copy(alpha = 0.05f))
                .border(1.dp, Color.White.copy(alpha = 0.08f), RoundedCornerShape(16.dp)),
        ) {
            CardField(
                value = ui.server,
                onValue = onServer,
                placeholder = MobileStrings.shellLoginServerPlaceholder(),
                icon = { Icon(Icons.Rounded.Language, contentDescription = null, tint = TextFaint, modifier = Modifier.size(18.dp)) },
                trailing = {
                    if (ui.discovering) {
                        CircularProgressIndicator(color = TextFaint, modifier = Modifier.size(15.dp), strokeWidth = 2.dp)
                    } else if (ui.server.isBlank()) {
                        Text(MobileStrings.shellLoginAutoDiscover(), style = McType.caption, color = TextMuted, modifier = Modifier.clickable(onClick = onDiscover))
                    }
                },
                onFocusChange = onFocusChange,
            )
            CardDivider()
            CardField(
                value = ui.username,
                onValue = onUsername,
                placeholder = MobileStrings.shellLoginUsernamePlaceholder(),
                icon = { Icon(Icons.Rounded.Person, contentDescription = null, tint = TextFaint, modifier = Modifier.size(18.dp)) },
                onFocusChange = onFocusChange,
            )
            CardDivider()
            CardField(
                value = ui.password,
                onValue = onPassword,
                placeholder = MobileStrings.shellLoginPasswordPlaceholder(),
                password = true,
                icon = { Icon(Icons.Rounded.Lock, contentDescription = null, tint = TextFaint, modifier = Modifier.size(18.dp)) },
                onFocusChange = onFocusChange,
            )
            if (ui.needSetup) {
                CardDivider()
                CardField(
                    value = ui.confirmPassword,
                    onValue = onConfirm,
                    placeholder = MobileStrings.shellLoginConfirmPasswordPlaceholder(),
                    password = true,
                    icon = { Icon(Icons.Rounded.Lock, contentDescription = null, tint = TextFaint, modifier = Modifier.size(18.dp)) },
                    onFocusChange = onFocusChange,
                )
            }
        }

        ui.error?.let {
            Spacer(Modifier.height(14.dp))
            Text(it, style = McType.sub.copy(color = Danger, lineHeight = 22.sp))
        }

        Spacer(Modifier.height(16.dp))
        val enabled = ui.server.isNotBlank() && ui.username.isNotBlank() && ui.password.isNotBlank() && !ui.loading
        Row(
            Modifier
                .fillMaxWidth()
                .height(50.dp)
                .clip(RoundedCornerShape(999.dp))
                .background(if (enabled) AccentStrong else AccentStrong.copy(alpha = 0.4f))
                .clickable(enabled = enabled) { focus.clearFocus(); onSubmit() },
            horizontalArrangement = Arrangement.Center,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (ui.loading) {
                CircularProgressIndicator(color = Color.Black.copy(alpha = 0.6f), modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                Spacer(Modifier.width(8.dp))
            }
            Text(
                when {
                    ui.loading -> MobileStrings.shellLoginSubmitting()
                    ui.needSetup -> MobileStrings.shellLoginCreateAndEnter()
                    else -> MobileStrings.shellLoginAction()
                },
                style = McType.headline.copy(color = Color(0xFF141821)),
            )
        }
    }
}

@Composable
private fun CardDivider() {
    Box(
        Modifier
            .fillMaxWidth()
            .padding(start = 14.dp)
            .height(1.dp)
            .background(Color.White.copy(alpha = 0.08f)),
    )
}

@Composable
private fun CardField(
    value: String,
    onValue: (String) -> Unit,
    placeholder: String,
    icon: @Composable () -> Unit,
    password: Boolean = false,
    trailing: (@Composable () -> Unit)? = null,
    onFocusChange: (Boolean) -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .height(50.dp)
            .padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.width(22.dp), contentAlignment = Alignment.Center) { icon() }
        Spacer(Modifier.width(12.dp))
        Box(Modifier.weight(1f)) {
            if (value.isEmpty()) {
                Text(placeholder, style = McType.body, color = TextFaint)
            }
            BasicTextField(
                value = value,
                onValueChange = onValue,
                singleLine = true,
                textStyle = McType.body.copy(color = TextPrimary),
                cursorBrush = Brush.verticalGradient(listOf(AccentStrong, AccentStrong)),
                visualTransformation = if (password) PasswordVisualTransformation() else VisualTransformation.None,
                keyboardOptions = KeyboardOptions(
                    keyboardType = if (password) KeyboardType.Password else KeyboardType.Text,
                    imeAction = ImeAction.Done,
                ),
                modifier = Modifier
                    .fillMaxWidth()
                    .onFocusChanged { onFocusChange(it.isFocused) },
            )
        }
        if (trailing != null) {
            Spacer(Modifier.width(8.dp))
            trailing()
        }
    }
}

/** 片头时序：delayMs 后开始，durationMs 内 0→1 */
@Composable
private fun revealDelay(lit: Float, delayMs: Long, durationMs: Long): Float {
    if (lit <= 0f) return 0f
    val a = remember { Animatable(0f) }
    LaunchedEffect(Unit) {
        delay(delayMs)
        a.animateTo(1f, tween(durationMs.toInt()))
    }
    return a.value
}

private data class Quote(
    val line: String,
    val original: String?,
    val english: String?,
    val film: String,
    val filmEnglish: String,
    val year: Int,
)

/** 影史台词（对齐 Apple `Shared/Welcome/WelcomeQuotes.json`：AFI 百大 + 世界影史 + 华语片名句） */
private val QUOTES = listOf(
    Quote("毕竟，明天又是新的一天。", "After all, tomorrow is another day.", null, "乱世佳人", "Gone with the Wind", 1939), // i18n-ignore: cinema quote content data
    Quote("我会给他一个无法拒绝的条件。", "I'm gonna make him an offer he can't refuse.", null, "教父", "The Godfather", 1972), // i18n-ignore: cinema quote content data
    Quote("我本来可以出人头地的。", "I coulda been a contender.", null, "码头风云", "On the Waterfront", 1954), // i18n-ignore: cinema quote content data
    Quote("没有什么地方比得上家。", "There's no place like home.", null, "绿野仙踪", "The Wizard of Oz", 1939), // i18n-ignore: cinema quote content data
    Quote("我们永远拥有巴黎。", "We'll always have Paris.", null, "卡萨布兰卡", "Casablanca", 1942), // i18n-ignore: cinema quote content data
    Quote("好了，德米尔先生，\n我准备好拍特写了。", "All right, Mr. DeMille,\nI'm ready for my close-up.", null, "日落大道", "Sunset Boulevard", 1950), // i18n-ignore: cinema quote content data
    Quote("愿原力与你同在。", "May the Force be with you.", null, "星球大战", "Star Wars", 1977), // i18n-ignore: cinema quote content data
    Quote("系好安全带，\n今晚会是个颠簸的夜晚。", "Fasten your seatbelts.\nIt's going to be a bumpy night.", null, "彗星美人", "All About Eve", 1950), // i18n-ignore: cinema quote content data
    Quote("你在跟我说话吗？", "You talkin' to me?", null, "出租车司机", "Taxi Driver", 1976), // i18n-ignore: cinema quote content data
    Quote("爱就是永远不必说抱歉。", "Love means never having to say you're sorry.", null, "爱情故事", "Love Story", 1970), // i18n-ignore: cinema quote content data
    Quote("那是构成梦的材料。", "The stuff that dreams are made of.", null, "马耳他之鹰", "The Maltese Falcon", 1941), // i18n-ignore: cinema quote content data
    Quote("E.T. 打电话回家。", "E.T. phone home.", null, "E.T. 外星人", "E.T. the Extra-Terrestrial", 1982), // i18n-ignore: cinema quote content data
    Quote("是美女杀死了野兽。", "It was Beauty killed the Beast.", null, "金刚", "King Kong", 1933), // i18n-ignore: cinema quote content data
    Quote("我是邦德，詹姆斯·邦德。", "Bond. James Bond.", null, "诺博士", "Dr. No", 1962), // i18n-ignore: cinema quote content data
    Quote("你需要一条更大的船。", "You're gonna need a bigger boat.", null, "大白鲨", "Jaws", 1975), // i18n-ignore: cinema quote content data
    Quote("我会回来的。", "I'll be back.", null, "终结者", "The Terminator", 1984), // i18n-ignore: cinema quote content data
    Quote("妈妈说，人生就像一盒巧克力，\n你永远不知道下一块是什么味道。", "My mama always said life was like a box of chocolates.\nYou never know what you're gonna get.", null, "阿甘正传", "Forrest Gump", 1994), // i18n-ignore: cinema quote content data
    Quote("你一开口，我就被你打动了。", "You had me at hello.", null, "甜心先生", "Jerry Maguire", 1996), // i18n-ignore: cinema quote content data
    Quote("你把它建起来，他就会来。", "If you build it, he will come.", null, "梦幻之地", "Field of Dreams", 1989), // i18n-ignore: cinema quote content data
    Quote("嗯，人无完人。", "Well, nobody's perfect.", null, "热情如火", "Some Like It Hot", 1959), // i18n-ignore: cinema quote content data
    Quote("玫瑰花蕾。", "Rosebud.", null, "公民凯恩", "Citizen Kane", 1941), // i18n-ignore: cinema quote content data
    Quote("我们有时都会有点疯狂。", "We all go a little mad sometimes.", null, "惊魂记", "Psycho", 1960), // i18n-ignore: cinema quote content data
    Quote("亲近你的朋友，\n更要亲近你的敌人。", "Keep your friends close,\nbut your enemies closer.", null, "教父 2", "The Godfather Part II", 1974), // i18n-ignore: cinema quote content data
    Quote("休斯顿，我们遇到麻烦了。", "Houston, we have a problem.", null, "阿波罗 13 号", "Apollo 13", 1995), // i18n-ignore: cinema quote content data
    Quote("你跳，我也跳。", "You jump, I jump.", null, "泰坦尼克号", "Titanic", 1997), // i18n-ignore: cinema quote content data
    Quote("希望是美好的，也许是人间至善，\n而美好的事物永不消逝。", "Hope is a good thing, maybe the best of things,\nand no good thing ever dies.", null, "肖申克的救赎", "The Shawshank Redemption", 1994), // i18n-ignore: cinema quote content data
    Quote("抓住今天，孩子们，\n让你们的生命超凡脱俗。", "Carpe diem. Seize the day, boys.\nMake your lives extraordinary.", null, "死亡诗社", "Dead Poets Society", 1989), // i18n-ignore: cinema quote content data
    Quote("不管你将来做什么，都要爱它，\n就像你小时候爱放映室那样。", "Whatever you end up doing, love it.", null, "天堂电影院", "Cinema Paradiso", 1988), // i18n-ignore: cinema quote content data
    Quote("陆地？对我来说，\n陆地是一艘太大的船。", "Land? Land is a ship too big for me.", null, "海上钢琴师", "The Legend of 1900", 1998), // i18n-ignore: cinema quote content data
    Quote("人生总是这么痛苦吗？\n还是只有小时候是这样？\n——总是如此。", "Is life always this hard,\nor is it just when you're a kid?\nAlways like this.", null, "这个杀手不太冷", "Léon: The Professional", 1994), // i18n-ignore: cinema quote content data
    Quote("这不是你的错。", "It's not your fault.", null, "心灵捕手", "Good Will Hunting", 1997), // i18n-ignore: cinema quote content data
    Quote("假如再也见不到你，\n祝你早安、午安、晚安。", "In case I don't see ya,\ngood afternoon, good evening, and good night!", null, "楚门的世界", "The Truman Show", 1998), // i18n-ignore: cinema quote content data
    Quote("罗马！无论如何，是罗马。", "Rome! By all means, Rome.", null, "罗马假日", "Roman Holiday", 1953), // i18n-ignore: cinema quote content data
    Quote("如果你跳错了，缠在一起了，\n那就继续跳下去。", "If you make a mistake, get all tangled up,\njust tango on.", null, "闻香识女人", "Scent of a Woman", 1992), // i18n-ignore: cinema quote content data
    Quote("早安，公主！", "Buongiorno, principessa!", null, "美丽人生", "Life Is Beautiful", 1997), // i18n-ignore: cinema quote content data
    Quote("救一人，即救全世界。", "Whoever saves one life saves the world entire.", null, "辛德勒的名单", "Schindler's List", 1993), // i18n-ignore: cinema quote content data
    Quote("他们可以夺走我们的生命，\n但永远夺不走我们的自由！", "They may take our lives,\nbut they'll never take our freedom!", null, "勇敢的心", "Braveheart", 1995), // i18n-ignore: cinema quote content data
    Quote("我们生前的所作所为，\n将在永恒中回响。", "What we do in life echoes in eternity.", null, "角斗士", "Gladiator", 2000), // i18n-ignore: cinema quote content data
    Quote("我们唯一能决定的，\n是如何利用被赋予的时间。", "All we have to decide is what to do\nwith the time that is given to us.", null, "指环王：护戒使者", "The Lord of the Rings: The Fellowship of the Ring", 2001), // i18n-ignore: cinema quote content data
    Quote("根本没有勺子。", "There is no spoon.", null, "黑客帝国", "The Matrix", 1999), // i18n-ignore: cinema quote content data
    Quote("路？我们要去的地方，不需要路。", "Roads? Where we're going, we don't need roads.", null, "回到未来", "Back to the Future", 1985), // i18n-ignore: cinema quote content data
    Quote("如果你有梦想，就要守护它。", "You got a dream, you gotta protect it.", null, "当幸福来敲门", "The Pursuit of Happyness", 2006), // i18n-ignore: cinema quote content data
    Quote("记住你是谁。", "Remember who you are.", null, "狮子王", "The Lion King", 1994), // i18n-ignore: cinema quote content data
    Quote("飞向宇宙，浩瀚无垠！", "To infinity and beyond!", null, "玩具总动员", "Toy Story", 1995), // i18n-ignore: cinema quote content data
    Quote("冒险就在那里！", "Adventure is out there!", null, "飞屋环游记", "Up", 2009), // i18n-ignore: cinema quote content data
    Quote("为什么这么严肃？", "Why so serious?", null, "蝙蝠侠：黑暗骑士", "The Dark Knight", 2008), // i18n-ignore: cinema quote content data
    Quote("别害怕把梦做得更大一点，亲爱的。", "You mustn't be afraid to dream\na little bigger, darling.", null, "盗梦空间", "Inception", 2010), // i18n-ignore: cinema quote content data
    Quote("能力越大，责任越大。", "With great power comes great responsibility.", null, "蜘蛛侠", "Spider-Man", 2002), // i18n-ignore: cinema quote content data
    Quote("沉湎于梦想而忘记生活，\n是没有好处的。", "It does not do to dwell on dreams\nand forget to live.", null, "哈利·波特与魔法石", "Harry Potter and the Sorcerer's Stone", 2001), // i18n-ignore: cinema quote content data
    Quote("敬那些做梦的人，\n哪怕他们看起来有点傻。", "Here's to the ones who dream,\nfoolish as they may seem.", null, "爱乐之城", "La La Land", 2016), // i18n-ignore: cinema quote content data
    Quote("曾经发生过的事情不可能忘记，\n只不过是想不起来而已。", null, "Nothing that happens is ever forgotten,\neven if you can't remember it.", "千与千寻", "Spirited Away", 2001), // i18n-ignore: cinema quote content data
    Quote("我们曾经仰望星空，\n思考自己在星辰间的位置。", "We used to look up at the sky and wonder\nat our place in the stars.", null, "星际穿越", "Interstellar", 2014), // i18n-ignore: cinema quote content data
    Quote("不要温和地走进那个良夜。", "Do not go gentle into that good night.", null, "星际穿越", "Interstellar", 2014), // i18n-ignore: cinema quote content data
    Quote("所有这些时刻，终将消逝在时光中，\n一如雨中的泪水。", "All those moments will be lost in time,\nlike tears in rain.", null, "银翼杀手", "Blade Runner", 1982), // i18n-ignore: cinema quote content data
    Quote("抱歉，戴夫，恐怕我做不到。", "I'm sorry, Dave. I'm afraid I can't do that.", null, "2001太空漫游", "2001: A Space Odyssey", 1968), // i18n-ignore: cinema quote content data
    Quote("如果宇宙中只有我们，\n那真是太浪费空间了。", "If it's just us,\nit seems like an awful waste of space.", null, "超时空接触", "Contact", 1997), // i18n-ignore: cinema quote content data
    Quote("如果你能从头到尾看清自己的一生，\n你会改变什么吗？", "If you could see your whole life from start to finish,\nwould you change things?", null, "降临", "Arrival", 2016), // i18n-ignore: cinema quote content data
    Quote("念念不忘，必有回响。", null, "What you never forget\nwill always echo back.", "一代宗师", "The Grandmaster", 2013), // i18n-ignore: cinema quote content data
    Quote("如果记忆也是一个罐头的话，\n我希望这一个罐头不会过期。", null, "If memories could be canned,\nI hope this can would never expire.", "重庆森林", "Chungking Express", 1994), // i18n-ignore: cinema quote content data
    Quote("说的是一辈子！差一年、一个月、\n一天、一个时辰，都不算一辈子！", null, "I mean a lifetime! Not a year, a month,\na day or even an hour less!", "霸王别姬", "Farewell My Concubine", 1993), // i18n-ignore: cinema quote content data
    Quote("这世界上有一种鸟是没有脚的，\n它只可以一直飞呀飞，\n飞累了就在风里面睡觉。", null, "There's a kind of bird without legs.\nIt can only fly and fly,\nand when it's tired it sleeps in the wind.", "阿飞正传", "Days of Being Wild", 1990), // i18n-ignore: cinema quote content data
    Quote("那个时代已过去，\n属于那个时代的一切，都不存在了。", null, "That era has passed.\nNothing that belonged to it exists anymore.", "花样年华", "In the Mood for Love", 2000), // i18n-ignore: cinema quote content data
    Quote("当你不能够再拥有的时候，\n你唯一可以做的，就是令自己不要忘记。", null, "When you can no longer have something,\nthe only thing you can do is not forget.", "东邪西毒", "Ashes of Time", 1994), // i18n-ignore: cinema quote content data
    Quote("对不起，我是警察。", null, "Sorry, I'm a cop.", "无间道", "Infernal Affairs", 2002), // i18n-ignore: cinema quote content data
    Quote("如果非要在这份爱上加一个期限，\n我希望是……一万年。", null, "If I must put a time limit on this love,\nI hope it is… ten thousand years.", "大话西游之大圣娶亲", "A Chinese Odyssey Part Two: Cinderella", 1995), // i18n-ignore: cinema quote content data
    Quote("让子弹飞一会儿。", null, "Let the bullets fly a while.", "让子弹飞", "Let the Bullets Fly", 2010), // i18n-ignore: cinema quote content data
    Quote("把手握紧，里面什么也没有；\n把手松开，你拥有的是一切。", null, "Clench your fist and there's nothing in it.\nOpen your hand and you hold everything.", "卧虎藏龙", "Crouching Tiger, Hidden Dragon", 2000), // i18n-ignore: cinema quote content data
    Quote("不管最终结果将人类历史导向何处，\n我们决定，选择希望。", null, "Wherever this leads human history,\nwe have chosen hope.", "流浪地球", "The Wandering Earth", 2019), // i18n-ignore: cinema quote content data
)
