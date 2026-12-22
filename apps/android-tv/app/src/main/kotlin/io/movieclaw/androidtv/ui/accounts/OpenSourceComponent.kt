package io.movieclaw.androidtv.ui.accounts

import io.movieclaw.androidtv.i18n.TvStrings

/**
 * 随包分发的一个开源组件（Apple 端 Shared/About/OpenSourceComponent.swift）：名称、许可、源码地址、
 * 随包许可全文的文件名（app/src/main/assets/licenses/<licenseFile>.txt）。
 *
 * 清单按 Android 版实际打进安装包的依赖写（gradle/libs.versions.toml、apps/android-core/ffmpeg）；加了组件要同步补上。
 */
data class OpenSourceComponent(
    val name: String,
    val license: String,
    val source: String,
    val licenseFiles: List<String>,
    val id: String = name,
) {
    companion object {
        private const val APACHE = "Apache License 2.0"
        private val apacheText = listOf("License-Apache-2.0")

        val all: List<OpenSourceComponent>
            get() = listOf(
                OpenSourceComponent(TvStrings.ossMedia3Name(), APACHE, "https://github.com/androidx/media", apacheText, id = "media3"),
                OpenSourceComponent(TvStrings.ossComposeName(), APACHE, "https://android.googlesource.com/platform/frameworks/support", apacheText, id = "compose"),
                OpenSourceComponent(TvStrings.ossKotlinName(), APACHE, TvStrings.ossKotlinSource(), apacheText, id = "kotlin"),
                OpenSourceComponent("kotlinx.serialization", APACHE, "https://github.com/Kotlin/kotlinx.serialization", apacheText, id = "serialization"),
                OpenSourceComponent(TvStrings.ossOkhttpName(), APACHE, "https://github.com/square/okhttp", apacheText, id = "okhttp"),
                OpenSourceComponent("Coil", APACHE, "https://github.com/coil-kt/coil", apacheText, id = "coil"),
                OpenSourceComponent("ZXing", APACHE, "https://github.com/zxing/zxing", apacheText, id = "zxing"),
                OpenSourceComponent(TvStrings.ossNotoSerifName(), "SIL Open Font License 1.1", "https://github.com/notofonts/noto-cjk", listOf("OFL"), id = "noto-serif"),
                OpenSourceComponent(TvStrings.ossLibassAndroidName(), "MIT License", "https://github.com/peerless2012/libass-android", listOf("MIT-libass-android"), id = "libass-android"),
                OpenSourceComponent("libass", "ISC License", "https://github.com/libass/libass", listOf("ISC-libass"), id = "libass"),
                // 以下随 libass.so 静态编入（libass-cmake）；FriBidi 是 LGPL，但 libass.so 是独立可替换的共享库
                OpenSourceComponent("FreeType", TvStrings.ossFreetypeLicense(), "https://gitlab.freedesktop.org/freetype/freetype", listOf("FTL-FreeType"), id = "freetype"),
                OpenSourceComponent("HarfBuzz", "MIT License", "https://github.com/harfbuzz/harfbuzz", listOf("MIT-HarfBuzz"), id = "harfbuzz"),
                OpenSourceComponent("FriBidi", TvStrings.ossLgpl21OrLater(), "https://github.com/fribidi/fribidi", listOf("LGPL-2.1"), id = "fribidi"),
                OpenSourceComponent("fontconfig", TvStrings.ossMitStyleLicense(), "https://gitlab.freedesktop.org/fontconfig/fontconfig", listOf("MIT-fontconfig"), id = "fontconfig"),
                OpenSourceComponent("libunibreak", TvStrings.ossZlibStyleLicense(), "https://github.com/adah1972/libunibreak", listOf("Zlib-libunibreak"), id = "libunibreak"),
                // 只编了音频解码器，LGPL-2.1，独立共享库动态链接（libavcodec / libavutil / libswresample）
                OpenSourceComponent(
                    TvStrings.ossFfmpegName(),
                    TvStrings.ossLgpl21OrLater(),
                    TvStrings.ossFfmpegSource(),
                    listOf("LGPL-2.1"),
                    id = "ffmpeg",
                ),
            )

        fun named(key: String): OpenSourceComponent? = all.firstOrNull { it.id == key || it.name == key }
    }
}
