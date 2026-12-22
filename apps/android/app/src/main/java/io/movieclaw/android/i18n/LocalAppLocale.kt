package io.movieclaw.android.i18n

import androidx.compose.runtime.compositionLocalOf
import io.movieclaw.core.i18n.AppLocale

val LocalAppLocale = compositionLocalOf { AppLocale.current }
