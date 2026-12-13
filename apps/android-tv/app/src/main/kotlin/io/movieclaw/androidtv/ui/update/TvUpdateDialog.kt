package io.movieclaw.androidtv.ui.update

import androidx.compose.foundation.background
import androidx.compose.foundation.focusGroup
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.movieclaw.androidtv.AccountSession
import io.movieclaw.androidtv.BuildConfig
import io.movieclaw.androidtv.i18n.TvStrings
import io.movieclaw.androidtv.ui.components.Text
import io.movieclaw.core.i18n.AppLocale
import io.movieclaw.androidtv.ui.components.glass
import io.movieclaw.androidtv.ui.theme.McColors
import io.movieclaw.androidtv.ui.theme.McType
import io.movieclaw.androidtv.ui.theme.pt
import io.movieclaw.androidtv.ui.welcome.InitialFocus
import io.movieclaw.androidtv.ui.welcome.WelcomeButton

/** 更新弹窗（电视）：发现新版 / 下载进度 / 安装失败 / 已是最新。焦点默认落在主按钮上，返回键关掉 */
@Composable
fun TvUpdateDialog(update: TvAppUpdate, session: AccountSession) {
    val state by update.state.collectAsState()
    val context = LocalContext.current
    val current = TvStrings.updateCurrentVersionCode(BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE)
    when (val s = state) {
        TvAppUpdate.State.Idle -> Unit
        TvAppUpdate.State.Checking -> Frame(update::dismiss, TvStrings.updateCheckingTitle(), TvStrings.updateCheckingBody()) {
            Primary(TvStrings.commonCancel(), update::dismiss)
        }
        is TvAppUpdate.State.UpToDate -> Frame(update::dismiss, TvStrings.updateUpToDateTitle(), TvStrings.updateUpToDateBody(current, s.latest.version)) {
            Primary(TvStrings.commonOk(), update::dismiss)
        }
        is TvAppUpdate.State.Available -> {
            val body = buildString {
                append(TvStrings.updateAvailableHeader(current, s.release.size / 1_048_576.0)).append("\n\n")
                if (s.signatureMatches == false) {
                    append(TvStrings.updateSignatureMismatchWarning()).append("\n\n")
                }
                append(update.summary(s.release))
            }
            Frame(update::dismiss, TvStrings.updateAvailableTitle(s.release.version), body) {
                if (s.signatureMatches != false) {
                    if (update.canInstall) {
                        Primary(TvStrings.updateUpdateNow()) { update.startUpdate(session, s.offer) }
                    } else {
                        Primary(TvStrings.updateAllowInstall()) { context.startActivity(update.installPermissionIntent()) }
                        WelcomeButton(TvStrings.updateUpdateNow(), onClick = { update.startUpdate(session, s.offer) }, style = McType.Callout)
                    }
                }
                WelcomeButton(TvStrings.updateSkipVersion(), onClick = { update.skip(s.release) }, style = McType.Callout)
                WelcomeButton(TvStrings.updateLater(), onClick = update::dismiss, style = McType.Callout)
            }
        }
        is TvAppUpdate.State.Downloading -> Frame(
            update::dismiss,
            TvStrings.updateDownloadingTitle(s.release.version),
            (if (s.fromServer) TvStrings.updateDownloadingViaServer() else TvStrings.updateDownloadingDirect()) + " · ${(s.progress * 100).toInt()}%",
            progress = s.progress,
        ) {
            Primary(TvStrings.commonCancel(), update::dismiss)
        }
        is TvAppUpdate.State.Installing -> Frame(update::dismiss, TvStrings.updateInstallingTitle(s.release.version), TvStrings.updateInstallingBody()) {
            Primary(TvStrings.commonOk(), update::dismiss)
        }
        is TvAppUpdate.State.Failed -> Frame(update::dismiss, if (s.offer == null) TvStrings.updateCheckFailedTitle() else TvStrings.updateIncompleteTitle(), s.message) {
            s.offer?.let { offer -> Primary(TvStrings.commonRetry()) { update.startUpdate(session, offer) } }
            if (s.offer == null) Primary(TvStrings.commonClose(), update::dismiss) else WelcomeButton(TvStrings.commonClose(), onClick = update::dismiss, style = McType.Callout)
        }
    }
}

@Composable
private fun Frame(
    onDismiss: () -> Unit,
    title: String,
    body: String,
    progress: Float? = null,
    buttons: @Composable () -> Unit,
) {
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Column(
                Modifier.widthIn(max = 1000.pt).glass().padding(60.pt).focusGroup(),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(24.pt),
            ) {
                Text(title, style = McType.Title3.copy(fontWeight = FontWeight.SemiBold))
                Text(body, style = McType.Callout, color = McColors.Secondary, textAlign = TextAlign.Center)
                progress?.let { p ->
                    Box(Modifier.fillMaxWidth().height(10.pt).clip(RoundedCornerShape(50)).background(Color.White.copy(alpha = 0.15f))) {
                        Box(Modifier.fillMaxWidth(p.coerceIn(0f, 1f)).height(10.pt).background(Color.White))
                    }
                }
                Row(Modifier.padding(top = 12.pt), horizontalArrangement = Arrangement.spacedBy(24.pt)) { buttons() }
            }
        }
    }
}

/** 主按钮：弹窗出现时焦点落在它上面 */
@Composable
private fun Primary(title: String, onClick: () -> Unit) {
    val focus = remember { FocusRequester() }
    InitialFocus(focus)
    WelcomeButton(title, onClick = onClick, style = McType.Callout, modifier = Modifier.focusRequester(focus))
}
