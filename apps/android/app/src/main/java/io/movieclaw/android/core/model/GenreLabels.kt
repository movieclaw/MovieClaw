package io.movieclaw.android.core.model

import io.movieclaw.android.i18n.MobileStrings

/**
 * TMDB 类型名称（跨库墙的标题）：与 Web `lib/genre-labels.ts` / iOS `GenreLabels` 同表，
 * 27 项逐条一致；唯一真相源在后端 `movieclaw_media.genres`（上游有跨端契约测试比对完整名称表）。
 *
 * 首页类型色块的 `label` 由服务端下发（`/libraries/kinds/{kind}/genres`），这份表只服务一个场景：
 * 墙页从路由里只拿到 genre id（`kind/movie?genre=18`），标题要按 id 反查名字——与 Web/iOS
 * 在墙里查表是同一条路；查不到时用上游的兜底文案「类型 N」。
 */
object GenreLabels {
    val names: Map<Int, String>
        get() = mapOf(
            28 to MobileStrings.coreGenre28(),
            12 to MobileStrings.coreGenre12(),
            16 to MobileStrings.coreGenre16(),
            35 to MobileStrings.coreGenre35(),
            80 to MobileStrings.coreGenre80(),
            99 to MobileStrings.coreGenre99(),
            18 to MobileStrings.coreGenre18(),
            10751 to MobileStrings.coreGenre10751(),
            14 to MobileStrings.coreGenre14(),
            36 to MobileStrings.coreGenre36(),
            27 to MobileStrings.coreGenre27(),
            10402 to MobileStrings.coreGenre10402(),
            9648 to MobileStrings.coreGenre9648(),
            10749 to MobileStrings.coreGenre10749(),
            878 to MobileStrings.coreGenre878(),
            10770 to MobileStrings.coreGenre10770(),
            53 to MobileStrings.coreGenre53(),
            10752 to MobileStrings.coreGenre10752(),
            37 to MobileStrings.coreGenre37(),
            10759 to MobileStrings.coreGenre10759(),
            10762 to MobileStrings.coreGenre10762(),
            10763 to MobileStrings.coreGenre10763(),
            10764 to MobileStrings.coreGenre10764(),
            10765 to MobileStrings.coreGenre10765(),
            10766 to MobileStrings.coreGenre10766(),
            10767 to MobileStrings.coreGenre10767(),
            10768 to MobileStrings.coreGenre10768(),
        )

    fun nameOf(id: Int): String = names[id] ?: MobileStrings.coreGenreFallback(id)
}
