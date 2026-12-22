import Foundation

// 「编辑库 → 刮削设置」的静态数据与摘要（对应 Web `scrape-settings-section.tsx` 顶部常量与 describeScrapeValues）。

/// 排序芯片的候选项：id 是落库值（语言标签 / 地区码 / meta·orig·null 特殊 token）
struct SettingsBScrapeChipOption: Hashable {
    let id: String
    let name: String
    /// 特殊 token 的说明（Web 悬停提示，App 直接写在芯片下方）
    var tip: String?
}

enum SettingsBScrapeCatalog {
    /// 常用语种快捷芯片（元数据语言，值为带地区的语言标签）
    static let commonMetaLangs: [SettingsBScrapeChipOption] = [
        .init(id: "zh-CN", name: String(localized: .settingsScrapeSimplifiedChinese)),
        .init(id: "zh-TW", name: String(localized: .settingsScrapeTraditionalChinese)),
        .init(id: "en-US", name: "English"),
        .init(id: "ja-JP", name: String(localized: .settingsScrapeJapaneseLanguage)),
        .init(id: "ko-KR", name: "한국어"),
        .init(id: "fr-FR", name: "Français"),
    ]

    /// 图片语言的特殊 token + 常用语种（值为 TMDB 图片语言码）
    static let commonImageLangs: [SettingsBScrapeChipOption] = [
        .init(id: "meta", name: String(localized: .settingsScrapeMetadataPrimary), tip: String(localized: .settingsScrapeMetadataPrimaryHint)),
        .init(id: "orig", name: String(localized: .settingsScrapeOriginalLanguage), tip: String(localized: .settingsScrapeOriginalLanguageHint)),
        .init(id: "en", name: "English"),
        .init(id: "null", name: String(localized: .settingsScrapeTextless), tip: String(localized: .settingsScrapeTextlessHint)),
        .init(id: "ja", name: String(localized: .settingsScrapeJapaneseLanguage)),
    ]

    static let commonCertCountries: [SettingsBScrapeChipOption] = [
        .init(id: "CN", name: String(localized: .settingsScrapeChina)),
        .init(id: "US", name: String(localized: .settingsScrapeUnitedStates)),
        .init(id: "JP", name: String(localized: .settingsScrapeJapan)),
        .init(id: "GB", name: String(localized: .settingsScrapeUnitedKingdom)),
    ]

    /// 可选的 TMDB 图床档位：后端 settings/metadata.py 合法集合里实用的那部分（同 Web，过小的档位不提供）；
    /// 空串 = 跟随上一级（全局页是环境变量，库覆盖页是全局设置）
    static let posterSizes = ["w342", "w500", "w780", "original"]
    static let backdropSizes = ["w780", "w1280", "original"]
    static let stillSizes = ["w185", "w300", "original"]
    /// 演职员头像档位（TMDB 头像档位本身就这几档，h632 是按高 632 的那一档）
    static let profileSizes = ["w185", "h632", "original"]

    /// 本地图片画质的四档（docs/design/image-sizing.md §8.1）：前三档是后端的预设，选了预设时四个档位字段被忽略；
    /// 「自定义」才看四个档位。文案说的是「在哪些设备上够不够清楚」，不是 TMDB 档位名
    struct ImageQuality: Identifiable {
        let id: String
        let title: String
        let desc: String
    }

    static let imageQualities: [ImageQuality] = [
        .init(id: "original", title: String(localized: .settingsScrapeOriginalDefault), desc: String(localized: .settingsScrapeOriginalHint)),
        .init(id: "standard", title: String(localized: .settingsAppearanceStandard), desc: String(localized: .settingsScrapeStandardHint)),
        .init(id: "compact", title: String(localized: .settingsScrapeCompact), desc: String(localized: .settingsScrapeCompactHint)),
        .init(id: "custom", title: String(localized: .settingsScrapeCustom), desc: String(localized: .settingsScrapeModelCustomQualityHint)),
    ]

    /// 画质档的简称（折叠头摘要用）
    static func imageQualityName(_ id: String) -> String {
        switch id {
        case "original": String(localized: .settingsScrapeOriginalSummary)
        case "standard": String(localized: .settingsAppearanceStandard)
        case "compact": String(localized: .settingsScrapeCompact)
        default: String(localized: .settingsScrapeCustom)
        }
    }

    /// 「更多」面板的完整候选：从后端全量表派生，剔除已在常用行里的项（同 Web useScrapeChipOptions）
    static func extraMetaLangs(_ languages: [API.LanguageOption]) -> [SettingsBScrapeChipOption] {
        languages
            .filter { l in !commonMetaLangs.contains { $0.id.hasPrefix("\(l.code)-") } }
            .map { .init(id: $0.code, name: displayName($0)) }
    }

    static func extraImageLangs(_ languages: [API.LanguageOption]) -> [SettingsBScrapeChipOption] {
        languages
            .filter { l in !commonImageLangs.contains { $0.id == l.code } }
            .map { .init(id: $0.code, name: displayName($0)) }
    }

    static func extraCountries(_ countries: [API.CountryOption]) -> [SettingsBScrapeChipOption] {
        countries
            .filter { c in !commonCertCountries.contains { $0.id == c.code } }
            .map { .init(id: $0.code, name: $0.name) }
    }

    private static func displayName(_ l: API.LanguageOption) -> String {
        if !l.name.isEmpty { return l.name }
        if !l.englishName.isEmpty { return l.englishName }
        return l.code
    }
}

// MARK: - 折叠头摘要

/// 各卡片折叠头上的「人话」摘要（Web describeScrapeValues 的逐卡拆分）。
///
/// 不给原始值：折叠头要露的是「日本語 → 中文（简体）」而不是 `ja-JP → zh-CN`；
/// 未知语种/地区（从「更多」选的长尾项）回落显示代码本身，不编造名字——与 Web 同口径。
enum SettingsBScrapeSummary {
    private static func label(_ options: [SettingsBScrapeChipOption], _ id: String) -> String {
        options.first { $0.id == id }?.name ?? id
    }

    private static func join(_ options: [SettingsBScrapeChipOption], _ values: [String]) -> String {
        values.map { label(options, $0) }.joined(separator: " → ")
    }

    static func metaLanguage(_ s: API.MetadataScrapeSetting) -> String {
        join(SettingsBScrapeCatalog.commonMetaLangs, s.languagePriority)
    }

    static func certCountry(_ s: API.MetadataScrapeSetting) -> String {
        join(SettingsBScrapeCatalog.commonCertCountries, s.certCountryPriority)
    }

    /// 海报卡把「模式 + 语言优先级」并成一句：默认模式下语言优先级不生效，列出来只会误导
    static func poster(_ s: API.MetadataScrapeSetting) -> String {
        s.posterMode == "default"
            ? String(localized: .settingsScrapeTmdbDefault)
            : String(localized: .settingsScrapeLanguageSummary(join(SettingsBScrapeCatalog.commonImageLangs, s.posterLanguagePriority)))
    }

    static func backdrop(_ s: API.MetadataScrapeSetting) -> String {
        join(SettingsBScrapeCatalog.commonImageLangs, s.backdropLanguagePriority)
    }

    /// 画质一句话：选过档就写档名；没选过时四个档位都空 = 新默认「原图」，否则是老配置留下的档位，按自定义列出
    /// （后端按档位反推时，恰好等于某个预设会显示成那一档——这里只看设置本身，不做反推）
    static func quality(_ s: API.MetadataScrapeSetting) -> String {
        let sizes = [s.posterSize, s.backdropSize, s.stillSize, s.profileSize]
        let quality: String
        if !s.imageQuality.isEmpty, s.imageQuality != "custom" {
            quality = String(localized: .settingsScrapeModelQualityNamed(SettingsBScrapeCatalog.imageQualityName(s.imageQuality)))
        } else if s.imageQuality.isEmpty, sizes.allSatisfy(\.isEmpty) {
            quality = String(localized: .settingsScrapeModelQualityOriginal)
        } else {
            quality = String(localized: .settingsScrapeModelQualityCustom(sizes.map { $0.isEmpty ? String(localized: .settingsScrapeModelEnv) : $0 }.joined(separator: "/")))
        }
        return [
            quality,
            s.posterMinWidth > 0 ? String(localized: .settingsScrapePosterWidth(String(s.posterMinWidth))) : String(localized: .settingsScrapePosterUnlimited),
            s.backdropMinWidth > 0 ? String(localized: .settingsScrapeBackdropWidth(String(s.backdropMinWidth))) : String(localized: .settingsScrapeBackdropUnlimited),
        ].joined(separator: " · ")
    }

}
