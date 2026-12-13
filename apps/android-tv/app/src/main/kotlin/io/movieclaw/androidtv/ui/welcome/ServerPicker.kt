package io.movieclaw.androidtv.ui.welcome

import androidx.compose.foundation.focusGroup
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import io.movieclaw.androidtv.ui.components.Text
import io.movieclaw.androidtv.LocalGraph
import io.movieclaw.androidtv.i18n.TvStrings
import io.movieclaw.core.network.ServerAddress
import io.movieclaw.androidtv.core.session.ServerDiscovery
import io.movieclaw.androidtv.ui.components.McIcons
import io.movieclaw.androidtv.ui.theme.McColors
import io.movieclaw.androidtv.ui.theme.McType
import io.movieclaw.androidtv.ui.theme.pt
import kotlinx.coroutines.launch

/**
 * 找服务器（TVServerPicker）：局域网自动发现 + 本机登录过的 + 手动输入。选了不测连接，直接进登录这一步。
 * 与 Apple 端的差别：局域网里找到几台就列几台（Apple 只显示第一台）。
 */
@Composable
fun ServerPicker(onPick: (ServerAddress) -> Unit) {
    val graph = LocalGraph.current
    val context = LocalContext.current.applicationContext
    val saved by graph.model.savedServers.collectAsState()
    var discovering by remember { mutableStateOf(true) }
    var found by remember { mutableStateOf<List<ServerDiscovery.Found>>(emptyList()) }
    // 加一就重新找一遍（「重新查找」）
    var round by remember { mutableIntStateOf(0) }
    var manual by rememberSaveable { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    // 手填的地址只写了主机，正在试端口
    var settling by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val firstSaved = remember { FocusRequester() }
    val field = remember { FocusRequester() }

    LaunchedEffect(round) {
        discovering = true
        found = emptyList()
        found = ServerDiscovery.discover(graph.http, context) { found = it }
        discovering = false
    }

    fun submitManual() {
        val input = manual.trim()
        if (ServerAddress.parse(input) == null) {
            error = TvStrings.serverPickerInvalidAddress()
            return
        }
        error = null
        if (settling) return
        settling = true
        scope.launch {
            // 只写了主机（如 192.168.1.10）时试一下 3000 / 80 / https，免得默认落到 80 端口连不上
            val address = ServerDiscovery.settle(graph.http, input)
            settling = false
            if (address != null) onPick(address)
        }
    }

    val recent = saved.filter { s -> found.none { it.address.toString() == s.origin } }
    // 系统默认的焦点是最上面那个可聚焦的：找服务器还在转圈时，是登录过的第一台服务器，否则是输入框
    InitialFocus(if (recent.isNotEmpty()) firstSaved else field)

    WelcomeCard(1400, 34) {
        Text(TvStrings.welcomeConnectServer(), style = welcomeSerif(52))
        Text(TvStrings.serverPickerSubtitle(), style = McType.Callout, color = McColors.Secondary)
        if (discovering) StatusLine(TvStrings.serverPickerDiscovering(), spacing = 18.pt)
        if (found.isNotEmpty()) {
            Column(Modifier.focusGroup(), verticalArrangement = Arrangement.spacedBy(16.pt)) {
                for (server in found) {
                    WelcomeButton(
                        TvStrings.serverPickerConnectDiscovered(server.name, server.address.fullDisplay),
                        onClick = { onPick(server.address) },
                        icon = McIcons.Wifi,
                    )
                }
            }
        } else if (!discovering) {
            Row(horizontalArrangement = Arrangement.spacedBy(20.pt), verticalAlignment = Alignment.CenterVertically) {
                Text(TvStrings.serverPickerNoneFound(), style = McType.Body, color = McColors.Secondary)
                WelcomeButton(TvStrings.serverPickerSearchAgain(), onClick = { round++ })
            }
        }
        if (recent.isNotEmpty()) {
            Column(verticalArrangement = Arrangement.spacedBy(16.pt)) {
                Text(TvStrings.serverPickerRecentServers(), style = McType.Headline)
                LazyRow(Modifier.focusGroup(), horizontalArrangement = Arrangement.spacedBy(24.pt)) {
                    items(recent, key = { it.origin }) { server ->
                        WelcomeButton(
                            server.origin,
                            onClick = { onPick(server.address) },
                            modifier = if (server == recent.first()) Modifier.focusRequester(firstSaved) else Modifier,
                        )
                    }
                }
            }
        }
        Row(Modifier.focusGroup(), horizontalArrangement = Arrangement.spacedBy(24.pt), verticalAlignment = Alignment.CenterVertically) {
            TvTextField(
                manual,
                { manual = it },
                TvStrings.serverPickerManualPlaceholder(),
                Modifier.width(900.pt),
                focusRequester = field,
                keyboardType = KeyboardType.Uri,
                imeAction = ImeAction.Go,
                onSubmit = ::submitManual,
            )
            WelcomeButton(TvStrings.serverPickerConnect(), onClick = ::submitManual, enabled = manual.isNotBlank())
        }
        error?.let { ErrorLabel(it) }
    }
}
