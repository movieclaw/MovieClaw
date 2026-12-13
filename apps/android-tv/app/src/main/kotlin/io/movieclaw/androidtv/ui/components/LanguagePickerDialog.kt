package io.movieclaw.androidtv.ui.components

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.focusGroup
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.tv.material3.ClickableSurfaceDefaults
import androidx.tv.material3.Icon
import androidx.tv.material3.Surface
import io.movieclaw.androidtv.i18n.TvLocale
import io.movieclaw.androidtv.i18n.TvStrings
import io.movieclaw.androidtv.ui.theme.LocalAppLocale
import io.movieclaw.androidtv.ui.theme.McColors
import io.movieclaw.androidtv.ui.theme.McType
import io.movieclaw.androidtv.ui.theme.pt
import io.movieclaw.androidtv.ui.welcome.InitialFocus
import io.movieclaw.core.i18n.AppLocale

/**
 * TV D-pad-friendly language selector modal (`跟随系统 · <active>`, `简体中文`, `English`, `Deutsch`, `Español`).
 * Rendered as an in-window full-screen modal overlay (matching `MenuPanels` / `ConsentDialog`) so D-pad focus
 * and Back key handling stay 100% deterministic across all Android TV ROMs.
 */
@Composable
fun LanguagePickerDialog(
    onDismiss: () -> Unit,
    returnFocus: FocusRequester? = null,
) {
    val context = LocalContext.current
    val activeLocale = LocalAppLocale.current
    val currentPref by TvLocale.preferenceFlow.collectAsState()

    val options = remember(activeLocale, currentPref) {
        buildList {
            add(AppLocale.AUTO to TvLocale.followSystemOptionLabel(context, activeLocale))
            for (tag in AppLocale.SUPPORTED) {
                add(tag to AppLocale.autonym(tag))
            }
        }
    }
    val requesters = remember(options.size) { List(options.size) { FocusRequester() } }
    val selectedIndex = options.indexOfFirst { it.first == currentPref }.coerceAtLeast(0)

    fun close() {
        onDismiss()
        returnFocus?.let { target -> runCatching { target.requestFocus() } }
    }

    BackHandler(onBack = ::close)
    InitialFocus(requesters[selectedIndex], key = selectedIndex)

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black.copy(alpha = 0.72f))
            .testTag("language_picker_dialog")
            .focusProperties { onExit = { cancelFocusChange() } }
            .focusGroup(),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            modifier = Modifier
                .width(720.pt)
                .glass()
                .padding(48.pt)
                .focusGroup(),
            verticalArrangement = Arrangement.spacedBy(24.pt),
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(16.pt),
            ) {
                Icon(
                    McIcons.Globe,
                    contentDescription = null,
                    tint = McColors.Text,
                    modifier = Modifier.size(38.pt),
                )
                Text(
                    TvStrings.languageTitle(activeLocale),
                    style = McType.Title3.copy(fontWeight = FontWeight.SemiBold),
                )
            }

            Column(verticalArrangement = Arrangement.spacedBy(12.pt)) {
                options.forEachIndexed { index, (prefTag, label) ->
                    val selected = prefTag == currentPref
                    Surface(
                        onClick = {
                            TvLocale.setPreference(context, prefTag)
                            close()
                        },
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(72.pt)
                            .testTag("lang_option_$prefTag")
                            .focusRequester(requesters[index])
                            .focusProperties {
                                up = if (index > 0) requesters[index - 1] else FocusRequester.Cancel
                                down = if (index < options.lastIndex) requesters[index + 1] else FocusRequester.Cancel
                                left = FocusRequester.Cancel
                                right = FocusRequester.Cancel
                            },
                        shape = ClickableSurfaceDefaults.shape(RoundedCornerShape(20.pt)),
                        scale = ClickableSurfaceDefaults.scale(focusedScale = 1.03f),
                        colors = ClickableSurfaceDefaults.colors(
                            containerColor = if (selected) Color.White.copy(alpha = 0.16f) else Color.White.copy(alpha = 0.06f),
                            contentColor = McColors.Text,
                            focusedContainerColor = Color.White,
                            focusedContentColor = Color.Black,
                            pressedContainerColor = Color.White,
                            pressedContentColor = Color.Black,
                        ),
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxSize()
                                .padding(horizontal = 28.pt),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = label,
                                style = McType.Body.copy(
                                    fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                                ),
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            Spacer(Modifier.weight(1f))
                            if (selected) {
                                Icon(
                                    McIcons.Check,
                                    contentDescription = null,
                                    modifier = Modifier.size(34.pt),
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}
