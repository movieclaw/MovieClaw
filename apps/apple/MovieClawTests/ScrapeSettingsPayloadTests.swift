import Foundation
import Testing
@testable import MovieClaw

struct ScrapeSettingsPayloadTests {
    private let setting = API.MetadataScrapeSetting(
        languagePriority: [], certCountryPriority: ["CN", "US"], posterMode: "language",
        posterLanguagePriority: ["meta", "en", "null"], backdropLanguagePriority: ["null", "meta"],
        posterMinWidth: 500, backdropMinWidth: 1920, posterSize: "w500", backdropSize: "original",
        stillSize: "w300", profileSize: "w185", imageQuality: "custom",
        logoLanguagePriority: ["meta", "en", "orig", "null"], fanartEnabled: true,
        posterSourceOrder: ["tmdb", "fanart"], backdropSourceOrder: ["tmdb", "fanart"],
        logoSourceOrder: ["fanart", "tmdb"], seasonPosterSourceOrder: ["fanart", "tmdb"],
        namingEntryDir: "", namingMovieFile: "", namingSeasonDir: "", namingEpisodeFile: "",
        mirrorImages: false, mirrorNfo: true, mirrorEpisodeThumbs: false
    )

    @Test func qualitySummaryKeepsWidthsUngrouped() {
        #expect(SettingsBScrapeSummary.quality(setting) == "画质自定义 w500/original/w300/w185 · 海报 ≥500 · 背景 ≥1920")
    }
}
