package io.movieclaw.android.i18n

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import io.movieclaw.core.i18n.AppLocale

@Composable
fun LanguagePickerPill(
    modifier: Modifier = Modifier,
) {
    val context = LocalContext.current
    val locale = LocalAppLocale.current
    var open by remember { mutableStateOf(false) }

    Surface(
        modifier = modifier
            .testTag("language-picker-pill")
            .clickable { open = true },
        shape = RoundedCornerShape(999.dp),
        color = Color.White.copy(alpha = 0.08f),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 7.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = Icons.Rounded.Language,
                contentDescription = MobileStrings.languageTitle(locale),
                tint = Color.White.copy(alpha = 0.85f),
                modifier = Modifier.size(16.dp),
            )
            Spacer(Modifier.width(6.dp))
            Text(
                text = AppLocale.autonym(locale),
                style = MaterialTheme.typography.labelLarge,
                color = Color.White.copy(alpha = 0.9f),
            )
        }
    }

    if (open) {
        LanguagePickerDialog(onDismiss = { open = false })
    }
}

@Composable
fun LanguagePickerDialog(
    onDismiss: () -> Unit,
) {
    val context = LocalContext.current
    val locale = LocalAppLocale.current
    val currentPref by PhoneLocale.preferenceFlow.collectAsState()
    val options = remember(locale) {
        listOf(
            AppLocale.AUTO to PhoneLocale.followSystemOptionLabel(context, locale),
            AppLocale.ZH_HANS to AppLocale.autonym(AppLocale.ZH_HANS),
            AppLocale.EN to AppLocale.autonym(AppLocale.EN),
            AppLocale.DE to AppLocale.autonym(AppLocale.DE),
            AppLocale.ES to AppLocale.autonym(AppLocale.ES),
        )
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(MobileStrings.languageTitle(locale)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                options.forEach { (value, label) ->
                    val selected = currentPref == value
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("language-option-$value")
                            .clickable {
                                PhoneLocale.setPreference(context, value)
                                onDismiss()
                            }
                            .padding(horizontal = 8.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = label,
                            style = MaterialTheme.typography.bodyLarge,
                        )
                        if (selected) {
                            Icon(
                                imageVector = Icons.Rounded.Check,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.primary,
                            )
                        }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) {
                Text(MobileStrings.languageCancel(locale))
            }
        },
    )
}
