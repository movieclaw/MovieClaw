import Foundation

nonisolated enum AppLanguage {
    static var identifier: String {
        normalize(Bundle.main.preferredLocalizations.first ?? "en")
    }

    static func normalize(_ language: String) -> String {
        let lower = language.lowercased().replacingOccurrences(of: "_", with: "-")
        let primary = lower.split(separator: "-").first.map(String.init) ?? ""
        switch primary {
        case "zh": return "zh-Hans"
        case "de": return "de"
        case "es": return "es"
        default: return "en"
        }
    }

    static var locale: Locale { Locale(identifier: identifier) }

    static var germanLocale: Locale? { identifier == "de" ? locale : nil }

    static var name: String {
        switch identifier {
        case "zh-Hans": "简体中文" // i18n-ignore: autonyms are language data.
        case "de": "Deutsch"
        case "es": "Español"
        default: "English"
        }
    }
}
