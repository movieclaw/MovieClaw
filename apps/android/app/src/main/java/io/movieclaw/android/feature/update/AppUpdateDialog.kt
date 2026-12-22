package io.movieclaw.android.feature.update

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.movieclaw.android.core.designsystem.Accent
import io.movieclaw.android.core.designsystem.McType
import io.movieclaw.android.core.designsystem.TextMuted
import io.movieclaw.android.core.network.BuildInfo
import io.movieclaw.android.i18n.MobileStrings

/** 更新弹窗：发现新版 / 下载进度 / 安装失败 / 已是最新（手动检查时） */
@Composable
fun AppUpdateDialog(controller: AppUpdateController) {
    val state by controller.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    when (val s = state) {
        AppUpdateController.State.Idle -> Unit
        AppUpdateController.State.Checking -> AlertDialog(
            onDismissRequest = controller::dismiss,
            title = { Text(MobileStrings.shellUpdateCheckingTitle()) },
            text = { Text(MobileStrings.shellUpdateCheckingBody(), style = McType.subheadline, color = TextMuted) },
            confirmButton = { TextButton(onClick = controller::dismiss) { Text(MobileStrings.shellCancel()) } },
        )
        is AppUpdateController.State.UpToDate -> AlertDialog(
            onDismissRequest = controller::dismiss,
            title = { Text(MobileStrings.shellUpdateUpToDateTitle()) },
            text = { Text(MobileStrings.shellUpdateUpToDateBody(BuildInfo.DISPLAY_VERSION, s.latest.version), style = McType.subheadline, color = TextMuted) },
            confirmButton = { TextButton(onClick = controller::dismiss) { Text(MobileStrings.shellOk(), color = Accent) } },
        )
        is AppUpdateController.State.Available -> AlertDialog(
            onDismissRequest = controller::dismiss,
            title = { Text(MobileStrings.shellUpdateAvailableTitle(s.release.version)) },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Text(MobileStrings.shellUpdateAvailableMeta(BuildInfo.DISPLAY_VERSION, s.release.size / 1_048_576.0), style = McType.caption, color = TextMuted)
                    if (s.signatureMatches == false) {
                        Spacer(Modifier.height(10.dp))
                        Text(
                            MobileStrings.shellUpdateSignatureMismatchWarning(),
                            style = McType.caption,
                            color = io.movieclaw.android.core.designsystem.Warning,
                        )
                    }
                    Spacer(Modifier.height(10.dp))
                    Text(controller.summary(s.release), style = McType.subheadline)
                }
            },
            confirmButton = {
                if (s.signatureMatches == false) {
                    TextButton(onClick = {
                        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(s.release.releaseUrl)))
                        controller.dismiss()
                    }) { Text(MobileStrings.shellUpdateOpenReleasePage(), color = Accent) }
                } else if (!controller.canInstall) {
                    TextButton(onClick = { context.startActivity(controller.installPermissionIntent()) }) {
                        Text(MobileStrings.shellUpdateAllowInstallApps(), color = Accent)
                    }
                    TextButton(onClick = { controller.startUpdate(s.offer) }) { Text(MobileStrings.shellUpdateNow(), color = Accent) }
                } else {
                    TextButton(onClick = { controller.startUpdate(s.offer) }) { Text(MobileStrings.shellUpdateNow(), color = Accent) }
                }
            },
            dismissButton = {
                TextButton(onClick = { controller.skip(s.release) }) { Text(MobileStrings.shellUpdateSkipVersion(), color = TextMuted) }
                TextButton(onClick = controller::dismiss) { Text(MobileStrings.shellUpdateLater(), color = TextMuted) }
            },
        )
        is AppUpdateController.State.Downloading -> AlertDialog(
            onDismissRequest = {},
            title = { Text(MobileStrings.shellUpdateDownloadingTitle(s.release.version)) },
            text = {
                Column {
                    LinearProgressIndicator(progress = { s.progress }, modifier = Modifier.fillMaxWidth(), color = Accent)
                    Spacer(Modifier.height(8.dp))
                    val pct = (s.progress * 100).toInt()
                    Text(
                        if (s.fromServer) MobileStrings.shellUpdateDownloadingViaServer(pct) else MobileStrings.shellUpdateDownloadingFromOfficial(pct),
                        style = McType.caption,
                        color = TextMuted,
                    )
                }
            },
            confirmButton = { TextButton(onClick = controller::dismiss) { Text(MobileStrings.shellCancel()) } },
        )
        is AppUpdateController.State.Installing -> AlertDialog(
            onDismissRequest = controller::dismiss,
            title = { Text(MobileStrings.shellUpdateInstallingTitle(s.release.version)) },
            text = { Text(MobileStrings.shellUpdateInstallingBody(), style = McType.subheadline, color = TextMuted) },
            confirmButton = { TextButton(onClick = controller::dismiss) { Text(MobileStrings.shellOk(), color = Accent) } },
        )
        is AppUpdateController.State.Failed -> AlertDialog(
            onDismissRequest = controller::dismiss,
            title = { Text(if (s.offer == null) MobileStrings.shellUpdateCheckFailedTitle() else MobileStrings.shellUpdateIncompleteTitle()) },
            text = { Text(s.message, style = McType.subheadline, color = TextMuted) },
            confirmButton = {
                s.offer?.let { offer -> TextButton(onClick = { controller.startUpdate(offer) }) { Text(MobileStrings.shellRetry(), color = Accent) } }
                TextButton(onClick = controller::dismiss) { Text(MobileStrings.shellClose()) }
            },
        )
    }
}
