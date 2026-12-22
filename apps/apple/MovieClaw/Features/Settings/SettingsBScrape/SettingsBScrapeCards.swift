import SwiftUI

// 「编辑库 → 刮削设置」用的原生表单行（见 ManageScrapeOverrides）。

/// 卡片清单：顺序、标题、说明、覆盖判定所用的后端字段名都与 Web 一致
enum SettingsBScrapeCard: String, CaseIterable, Identifiable {
    case metaLanguage, certCountry, poster, backdrop, quality

    var id: String { rawValue }

    var title: String {
        switch self {
        case .metaLanguage: String(localized: .settingsScrapeMetadataLanguage)
        case .certCountry: String(localized: .settingsMembersAccessContentRating)
        case .poster: String(localized: .settingsScrapePoster)
        case .backdrop: String(localized: .settingsAppearanceBackdropTab)
        case .quality: String(localized: .settingsScrapeCardsQuality)
        }
    }

    var desc: String {
        switch self {
        case .metaLanguage:
            String(localized: .settingsScrapeCardsLanguagesHint)
        case .certCountry:
            String(localized: .settingsScrapeContentRatingHint)
        case .poster:
            String(localized: .settingsScrapePosterHint)
        case .backdrop:
            String(localized: .settingsScrapeCardsBackdropHint)
        case .quality:
            String(localized: .settingsScrapeCardsQualityHint)
        }
    }

    /// 本卡片管的后端字段（用于判定「N 个库已覆盖」）
    var keys: [String] {
        switch self {
        case .metaLanguage: ["language_priority"]
        case .certCountry: ["cert_country_priority"]
        case .poster: ["poster_mode", "poster_language_priority"]
        case .backdrop: ["backdrop_language_priority"]
        case .quality: ["poster_min_width", "backdrop_min_width", "poster_size", "backdrop_size", "still_size", "profile_size", "image_quality"]
        }
    }

    func summary(_ s: API.MetadataScrapeSetting) -> String {
        switch self {
        case .metaLanguage: SettingsBScrapeSummary.metaLanguage(s)
        case .certCountry: SettingsBScrapeSummary.certCountry(s)
        case .poster: SettingsBScrapeSummary.poster(s)
        case .backdrop: SettingsBScrapeSummary.backdrop(s)
        case .quality: SettingsBScrapeSummary.quality(s)
        }
    }
}

// MARK: - 海报模式

/// 海报：两种选图模式（单选）+ 按语言模式下才可编辑的语言优先级
struct SettingsBScrapePosterRows: View {
    @Binding var setting: API.MetadataScrapeSetting
    let extraImageLangs: [SettingsBScrapeChipOption]

    private let modes: [(id: String, title: String, desc: String)] = [
        ("default", String(localized: .settingsScrapeTmdbDefault), String(localized: .settingsScrapeDefaultPosterDescriptionApp)),
        ("language", String(localized: .settingsScrapeLanguagePoster), String(localized: .settingsScrapeLanguagePosterDescription)),
    ]

    var body: some View {
        ForEach(modes, id: \.id) { mode in
            Button {
                setting.posterMode = mode.id
            } label: {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(mode.title).font(.body.weight(.semibold)).foregroundStyle(Theme.text)
                        Text(mode.id == "default" && setting.fanartEnabled == true
                             ? String(localized: .settingsScrapeCardsPosterCompare) : mode.desc).font(.caption).foregroundStyle(Theme.textFaint)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    Spacer(minLength: 8)
                    Image(systemName: "checkmark")
                        .opacity(setting.posterMode == mode.id ? 1 : 0)
                        .foregroundStyle(setting.posterMode == mode.id ? Theme.accent : Theme.textFaint)
                        .font(.title3)
                }
                .contentShape(.rect)
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("scrape-poster-mode-\(mode.id)")
            .accessibilityAddTraits(setting.posterMode == mode.id ? .isSelected : [])
        }
        SettingsBScrapeOrderChips(
            options: SettingsBScrapeCatalog.commonImageLangs,
            extraOptions: extraImageLangs,
            moreLabel: String(localized: .settingsAppearanceLanguage),
            value: $setting.posterLanguagePriority,
            max: 4,
            primaryTag: String(localized: .settingsScrapePreferred),
            identifier: "scrape-poster-lang"
        )
        // Fanart 启用时，默认 TMDB 海报也需要按语言与 Fanart 候选比较。
        .disabled(setting.posterMode != "language" && setting.fanartEnabled != true)
        .opacity(setting.posterMode == "language" || setting.fanartEnabled == true ? 1 : 0.4)
    }
}

// MARK: - 画质与门槛

/// 「本地图片画质」四档单选 + 「最低分辨率门槛」（docs/design/image-sizing.md §8.1）。
///
/// 画质管的是**存多大**：刮削时下载到本地的图片尺寸，看图时各设备再按需从本地图缩出合适的宽度；
/// 门槛管的是**选哪张**（过滤模糊候选图），两件事分开摆。
/// - 选中哪一档：设置里 `imageQuality` 非空就用它；没选过（老配置、新装）看后端反推的 `effective.imageQuality`
///   ——四个档位都空是新默认「原图」，显式保存过档位的落在某个预设上就是那一档，否则是「自定义」；
/// - 选了预设时后端忽略四个档位字段，所以只有「自定义」才展开四个下拉；
/// - 每档旁边是按当前媒体库估算的磁盘占用（`scrapeStorageEstimate`），自定义只在它就是当前生效档时给得出数。
struct SettingsBScrapeQualityRows: View {
    @Binding var setting: API.MetadataScrapeSetting
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    /// 档位留空时的生效值（库覆盖页传全局生效值）；`imageQuality` 是没选过档时界面该选中的那一档
    let effective: API.ScrapeEffectiveView?
    /// 各档的磁盘估算；拿不到就不写
    var estimate: API.ImageStorageEstimateView?
    /// 库覆盖页：留空跟随的是全局设置（后端把库覆盖里的空值当「没覆盖」）
    var inheritsGlobal = false

    /// 界面上选中的档
    private var selected: String {
        if !setting.imageQuality.isEmpty { return setting.imageQuality }
        if let inferred = effective?.imageQuality, !inferred.isEmpty { return inferred }
        return "original"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(String(localized: .settingsScrapeLocalQuality)).font(.body.weight(.medium))
            Text(String(localized: .settingsScrapeCardsQualityPickerHint))
                .font(.caption).foregroundStyle(Theme.textFaint)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.top, 4)

        ForEach(SettingsBScrapeCatalog.imageQualities) { quality in
            qualityRow(quality)
        }

        if selected == "custom" {
            VStack(alignment: .leading, spacing: 4) {
                sizePicker(String(localized: .settingsScrapePoster), \.posterSize, SettingsBScrapeCatalog.posterSizes, effective?.posterSize, id: "scrape-poster-size")
                sizePicker(String(localized: .settingsScrapeBackdrop), \.backdropSize, SettingsBScrapeCatalog.backdropSizes, effective?.backdropSize, id: "scrape-backdrop-size")
                sizePicker(String(localized: .settingsScrapeStill), \.stillSize, SettingsBScrapeCatalog.stillSizes, effective?.stillSize, id: "scrape-still-size")
                sizePicker(String(localized: .settingsProfileAvatar), \.profileSize, SettingsBScrapeCatalog.profileSizes, effective?.profileSize, id: "scrape-profile-size")
            }
            .padding(.vertical, 4)
        }

        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(String(localized: .settingsScrapeMinResolution)).font(.body.weight(.medium))
                Text(String(localized: .settingsScrapeCardsThresholdHint))
                    .font(.caption).foregroundStyle(Theme.textFaint)
                    .fixedSize(horizontal: false, vertical: true)
            }
            widthField(String(localized: .settingsScrapePoster), \.posterMinWidth, id: "scrape-poster-min-width")
            widthField(String(localized: .settingsScrapeBackdrop), \.backdropMinWidth, id: "scrape-backdrop-min-width")
        }
        .padding(.vertical, 4)
    }

    /// 一档：名称 + 估算，下面一句说明，右边单选圈
    private func qualityRow(_ quality: SettingsBScrapeCatalog.ImageQuality) -> some View {
        let isSelected = selected == quality.id
        return Button {
            select(quality.id)
        } label: {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 2) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(quality.title).font(.body.weight(.semibold)).foregroundStyle(Theme.text)
                        if let bytes = estimatedBytes(quality.id) {
                            Text(String(localized: .settingsScrapeCardsEstimate(inheritsGlobal ? String(localized: .settingsScrapeCardsSiteWide) : "", Self.gigabytes(bytes))))
                                .font(.caption.monospacedDigit())
                                .foregroundStyle(Theme.textMuted)
                        }
                    }
                    Text(quality.desc).font(.caption).foregroundStyle(Theme.textFaint)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 8)
                Image(systemName: "checkmark")
                    .opacity(isSelected ? 1 : 0)
                    .foregroundStyle(isSelected ? Theme.accent : Theme.textFaint)
                    .font(.title3)
            }
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("scrape-image-quality-\(quality.id)")
        .accessibilityAddTraits(isSelected ? .isSelected : [])
    }

    /// 切档。切到「自定义」时把还空着的档位填成当前生效值：否则四个下拉都是「跟随」，
    /// 看不出刚才那一档具体是多大，保存后的行为也跟着环境变量变
    private func select(_ id: String) {
        var next = setting
        next.imageQuality = id
        if id == "custom", let effective {
            if next.posterSize.isEmpty { next.posterSize = effective.posterSize }
            if next.backdropSize.isEmpty { next.backdropSize = effective.backdropSize }
            if next.stillSize.isEmpty { next.stillSize = effective.stillSize }
            if next.profileSize.isEmpty { next.profileSize = effective.profileSize }
        }
        setting = next
    }

    /// 某一档的估算字节数：预设直接查表；自定义只在它就是当前生效档时有数（档位改了要保存后才重算）
    private func estimatedBytes(_ id: String) -> Int? {
        guard let estimate else { return nil }
        if let bytes = estimate.presets[id] { return bytes }
        return id == "custom" && estimate.currentQuality == "custom" ? estimate.currentBytes : nil
    }

    /// 「2.6 GB」「850 MB」：估算只是量级参考，GB 保留一位小数、MB 取整
    static func gigabytes(_ bytes: Int) -> String {
        let gb = Double(bytes) / 1_073_741_824
        if gb >= 1 { return String(format: "%.1f GB", gb) }
        return "\(max(1, Int((Double(bytes) / 1_048_576).rounded()))) MB"
    }

    /// 宽度门槛输入：直接绑字符串代理，边打字边写回（空 / 非数字 = 0 = 不限制）
    private func widthField(_ label: String, _ keyPath: WritableKeyPath<API.MetadataScrapeSetting, Int>, id: String) -> some View {
        let layout = dynamicTypeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
            : AnyLayout(HStackLayout(spacing: 12))
        return layout {
            Text(String(localized: .settingsScrapeCardsMinWidth(label))).foregroundStyle(Theme.textMuted)
            TextField("0", text: Binding(
                get: { String(setting[keyPath: keyPath]) },
                set: { setting[keyPath: keyPath] = Int($0.filter(\.isNumber)) ?? 0 }
            ))
            .keyboardType(.numberPad)
            .monospacedDigit()
            .multilineTextAlignment(dynamicTypeSize.isAccessibilitySize ? .leading : .trailing)
            .accessibilityLabel(String(localized: .settingsScrapeCardsMinWidthAria(label)))
            .accessibilityIdentifier(id)
        }
    }

    /// 留空选项的文案：库覆盖页是「跟随全局」；全局页是「跟随环境」，生效值只在确实留空时写出来
    /// ——选了具体档位时 effective 就是那个档位，不是环境变量的值
    private func inheritLabel(_ value: String, _ fallback: String) -> String {
        if inheritsGlobal { return String(localized: .settingsScrapeFollowValue(fallback)) }
        return value.isEmpty ? String(localized: .settingsScrapeCardsFollowEnvValue(fallback)) : String(localized: .settingsScrapeCardsFollowEnv)
    }

    private func sizePicker(
        _ label: String,
        _ keyPath: WritableKeyPath<API.MetadataScrapeSetting, String>,
        _ sizes: [String],
        _ fallback: String?,
        id: String
    ) -> some View {
        Picker(label, selection: $setting[dynamicMember: keyPath]) {
            Text(inheritLabel(setting[keyPath: keyPath], fallback ?? "")).tag("")
            ForEach(sizes, id: \.self) { Text($0).tag($0) }
        }
        .pickerStyle(.menu)
        .accessibilityIdentifier(id)
    }
}
