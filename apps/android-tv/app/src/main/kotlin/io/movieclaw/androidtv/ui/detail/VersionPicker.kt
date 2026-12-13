package io.movieclaw.androidtv.ui.detail

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.focusGroup
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.Surface
import io.movieclaw.androidtv.i18n.TvStrings
import io.movieclaw.androidtv.ui.components.McIcons
import io.movieclaw.androidtv.ui.components.Text
import io.movieclaw.androidtv.ui.theme.McColors
import io.movieclaw.androidtv.ui.theme.McType
import io.movieclaw.androidtv.ui.theme.pt
import io.movieclaw.core.model.generated.LibraryFileView
import kotlinx.coroutines.delay

/**
 * 详情页版本选择浮层（issue #1369）：
 * - 第一项为「自动（服务端择优）」，其后列出当前单元所有在位文件（「分辨率 — 文件名」）；
 * - 打开时焦点落在当前选中项，焦点锁定在浮层内，返回键不改选择直接收起。
 */
@Composable
internal fun VersionPicker(
    subtitle: String?,
    files: List<LibraryFileView>,
    selectedFileId: Long?,
    onPick: (Long?) -> Unit,
    onClose: () -> Unit,
) {
    val requesters = remember { HashMap<Long?, FocusRequester>() }
    fun req(id: Long?) = requesters.getOrPut(id) { FocusRequester() }
    val initialKey = selectedFileId?.takeIf { id -> files.any { it.id == id } }

    BackHandler(onBack = onClose)
    LaunchedEffect(initialKey) {
        repeat(5) {
            delay(16)
            if (req(initialKey).tryFocus()) return@LaunchedEffect
        }
    }

    val shape = RoundedCornerShape(36.pt)
    Box(
        Modifier
            .fillMaxSize()
            .background(Color.Black.copy(alpha = 0.65f))
            .testTag("version-picker")
            .focusProperties { onExit = { cancelFocusChange() } }
            .focusGroup(),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            Modifier
                .width(960.pt)
                .heightIn(max = 860.pt)
                .background(Color(0xF51C1D22), shape)
                .border(1.pt, Color.White.copy(alpha = 0.12f), shape)
                .padding(horizontal = 32.pt, vertical = 32.pt),
            verticalArrangement = Arrangement.spacedBy(20.pt),
        ) {
            Column(Modifier.padding(horizontal = 16.pt), verticalArrangement = Arrangement.spacedBy(8.pt)) {
                Text(TvStrings.detailChooseVersion(), style = McType.size(38, FontWeight.Bold))
                subtitle?.takeIf { it.isNotBlank() }?.let {
                    Text(it, style = McType.size(24), color = McColors.TextMuted, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            Column(
                Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.pt),
            ) {
                VersionOptionRow(
                    label = TvStrings.detailVersionAutoBest(),
                    checked = initialKey == null,
                    modifier = Modifier.focusRequester(req(null)).testTag("version-option:auto"),
                    onClick = { onPick(null) },
                )
                files.forEach { file ->
                    VersionOptionRow(
                        label = DetailLogic.versionOptionLabel(file),
                        checked = initialKey == file.id,
                        modifier = Modifier.focusRequester(req(file.id)).testTag("version-option:${file.id}"),
                        onClick = { onPick(file.id) },
                    )
                }
            }
        }
    }
}

@Composable
private fun VersionOptionRow(
    label: String,
    checked: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    Surface(
        onClick = onClick,
        modifier = modifier.fillMaxWidth(),
        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(22.pt)),
        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.02f),
        colors = ClickableSurfaceDefaults.colors(
            containerColor = if (checked) Color.White.copy(alpha = 0.08f) else Color.Transparent,
            contentColor = McColors.Text,
            focusedContainerColor = Color.White,
            focusedContentColor = Color.Black,
            pressedContainerColor = Color.White.copy(alpha = 0.85f),
            pressedContentColor = Color.Black,
        ),
    ) {
        Row(
            Modifier.padding(horizontal = 24.pt, vertical = 20.pt),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(18.pt),
        ) {
            Box(Modifier.size(32.pt), contentAlignment = Alignment.Center) {
                if (checked) Icon(McIcons.Check, null, modifier = Modifier.size(28.pt))
            }
            Text(
                label,
                style = McType.size(28, FontWeight.Medium),
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
