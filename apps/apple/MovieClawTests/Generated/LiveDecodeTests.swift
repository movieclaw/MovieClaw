// 由 apps/apple/scripts/gen_api.py 生成，勿手改。
// 需要一台运行中的 MovieClaw；设置环境变量 MC_LIVE=1 才会执行
// （xcodebuild 传 TEST_RUNNER_MC_LIVE=1），地址/账号见 LiveServer。
import Testing
@testable import MovieClaw

@Suite("生成模型对真实服务器解码", .enabled(if: LiveServer.enabled), .serialized)
struct LiveDecodeTests {
    @Test func authDevicesList() async throws {
        try await LiveServer.check { try await $0.authDevicesList() }
    }
    @Test func authMe() async throws {
        try await LiveServer.check { try await $0.authMe() }
    }
    @Test func cloudStatus() async throws {
        try await LiveServer.check { try await $0.cloudStatus() }
    }
    @Test func collectionList() async throws {
        try await LiveServer.check { try await $0.collectionList() }
    }
    @Test func discoverRegionShow() async throws {
        try await LiveServer.check { try await $0.discoverRegionShow() }
    }
    @Test func fsBrowse() async throws {
        try await LiveServer.check { try await $0.fsBrowse() }
    }
    @Test func jobsList() async throws {
        try await LiveServer.check { try await $0.jobsList() }
    }
    @Test func libraryList() async throws {
        try await LiveServer.check { try await $0.libraryList() }
    }
    @Test func libraryDuplicatesList() async throws {
        try await LiveServer.check { try await $0.libraryDuplicatesList() }
    }
    @Test func libraryIdentificationListIgnoredFiles() async throws {
        try await LiveServer.check { try await $0.libraryIdentificationListIgnoredFiles() }
    }
    @Test func libraryIdentificationListReviewCases() async throws {
        try await LiveServer.check { try await $0.libraryIdentificationListReviewCases() }
    }
    @Test func libraryIdentificationListUnidentifiedFiles() async throws {
        try await LiveServer.check { try await $0.libraryIdentificationListUnidentifiedFiles() }
    }
    @Test func libraryRecycleList() async throws {
        try await LiveServer.check { try await $0.libraryRecycleList() }
    }
    @Test func llmModels() async throws {
        try await LiveServer.check { try await $0.llmModels() }
    }
    @Test func membersList() async throws {
        try await LiveServer.check { try await $0.membersList() }
    }
    @Test func playbackActivity() async throws {
        try await LiveServer.check { try await $0.playbackActivity() }
    }
    @Test func playbackFavorites() async throws {
        try await LiveServer.check { try await $0.playbackFavorites() }
    }
    @Test func playbackFavoritesGallery() async throws {
        try await LiveServer.check { try await $0.playbackFavoritesGallery() }
    }
    @Test func playbackHistory() async throws {
        try await LiveServer.check { try await $0.playbackHistory() }
    }
    @Test func playbackStatsWatch() async throws {
        try await LiveServer.check { try await $0.playbackStatsWatch() }
    }
    @Test func playbackUpNext() async throws {
        try await LiveServer.check { try await $0.playbackUpNext() }
    }
    @Test func pushMeShow() async throws {
        try await LiveServer.check { try await $0.pushMeShow() }
    }
    @Test func reelsFeed() async throws {
        try await LiveServer.check { try await $0.reelsFeed() }
    }
    @Test func reelsFacets() async throws {
        try await LiveServer.check { try await $0.reelsFacets() }
    }
    @Test func scrapeShow() async throws {
        try await LiveServer.check { try await $0.scrapeShow() }
    }
    @Test func scrapeCountries() async throws {
        try await LiveServer.check { try await $0.scrapeCountries() }
    }
    @Test func scrapeLanguages() async throws {
        try await LiveServer.check { try await $0.scrapeLanguages() }
    }
    @Test func scrapeStorageEstimate() async throws {
        try await LiveServer.check { try await $0.scrapeStorageEstimate() }
    }
    @Test func searchLibrary() async throws {
        try await LiveServer.check { try await $0.searchLibrary(q: "xjcy") }
    }
    @Test func appAddressesList() async throws {
        try await LiveServer.check { try await $0.appAddressesList() }
    }
    @Test func sessionList() async throws {
        try await LiveServer.check { try await $0.sessionList() }
    }
    @Test func sharesList() async throws {
        try await LiveServer.check { try await $0.sharesList() }
    }
    @Test func tipsStateShow() async throws {
        try await LiveServer.check { try await $0.tipsStateShow() }
    }
    @Test func uiPrefsShow() async throws {
        try await LiveServer.check { try await $0.uiPrefsShow() }
    }
}
