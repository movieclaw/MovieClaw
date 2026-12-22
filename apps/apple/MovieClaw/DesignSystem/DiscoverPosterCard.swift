import SwiftUI

/// 海报卡片（发现页海报墙的最小单元）：点按进详情，长按给系统上下文菜单（预览 + 查看详情）。
/// 角标：左上「已入库」绿斜标，右上收藏红心 + 评分徽章（评分为 0 不显示）。
struct DiscoverPosterCard: View {
    let item: DiscoverPosterItem
    /// 自定义点按目标；nil = 进发现详情页
    var onOpen: (() -> Void)?
    /// 海报下方的附加一行（媒体库搜索结果的「第 1 季 · 12 集 · 2160p」）
    var footnote: String?

    @Environment(Router.self) private var router
    @Environment(\.api) private var api

    private var ribbon: DiscoverRibbon? {
        item.ribbon ?? (item.libraryStatus != nil ? DiscoverRibbon(label: String(localized: .mediaCardsInLibrary)) : nil)
    }

    var body: some View {
        Button(action: open) {
            VStack(alignment: .leading, spacing: 0) {
                poster
                VStack(alignment: .leading, spacing: 2) {
                    Text(item.title)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(Theme.text)
                        .lineLimit(1)
                    Text(metaLine)
                        .font(.caption)
                        .monospacedDigit()
                        .foregroundStyle(Theme.textMuted)
                        .lineLimit(1)
                    if let footnote {
                        Text(footnote)
                            .font(.caption)
                            .foregroundStyle(Theme.textMuted)
                            .lineLimit(1)
                    }
                }
                .padding(.top, 8)
            }
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("poster-card")
        .accessibilityLabel(accessibilityText)
        .contextMenu {
            Button(action: open) {
                Label(String(localized: .commonViewDetails), systemImage: "info.circle")
            }
        } preview: {
            DiscoverPosterInfoPreview(item: item)
                .environment(\.api, api)
        }
    }

    private var metaLine: String {
        // 始终保留一行，避免缺年份的卡片高低跳动
        [item.year.map(String.init), item.extent.isEmpty ? nil : item.extent].compactMap { $0 }.joined(separator: " · ")
    }

    private var accessibilityText: String {
        var parts = [String(localized: .mediaCardsQuotedTitle(item.title))]
        if let ribbon { parts.append(ribbon.label) }
        if item.rating > 0 { parts.append(String(localized: .mediaCardsRatingValue(String(format: "%.1f", locale: AppLanguage.germanLocale, item.rating)))) }
        return parts.joined(separator: AppLanguage.identifier == "zh-Hans" ? "，" : ", ")
    }

    private var poster: some View {
        Color.clear
            .aspectRatio(item.aspect, contentMode: .fit)
            .overlay {
                // 同一张卡出现在横滑行与各种网格里，按自己排出来的宽取图
                MeasuredRemoteImage(raw: item.posterUrl, aspect: item.aspect)
            }
            .overlay(alignment: .topLeading) {
                if let ribbon {
                    RibbonBadge(ribbon: ribbon)
                }
            }
            .overlay(alignment: .topTrailing) {
                HStack(spacing: 4) {
                    if item.favorite {
                        Image(systemName: "heart.fill")
                            .font(.caption2)
                            .foregroundStyle(Theme.danger)
                            .padding(.horizontal, 4).padding(.vertical, 3)
                            .background(.black.opacity(0.7), in: .rect(cornerRadius: 6))
                            .accessibilityLabel(String(localized: .mediaCardsFavorited))
                    }
                    if item.rating > 0 {
                        RatingBadge(rating: item.rating)
                    }
                }
                .padding(6)
            }
            .clipShape(.rect(cornerRadius: Theme.posterRadius))
            .overlay(RoundedRectangle(cornerRadius: Theme.posterRadius).strokeBorder(Color.white.opacity(0.08)))
            .shadow(color: .black.opacity(0.35), radius: 10, y: 6)
    }

    private func open() {
        if let onOpen {
            onOpen()
        } else {
            DiscoverMediaSeed.remember(item)
            router.push(.mediaDetail(titleRef: item.resolvedTitleRef))
        }
    }
}

/// 长按预览：Web 海报卡 hover 信息层的原生版（海报 + 类型 / 标题 / 年份 / 简介）
struct DiscoverPosterInfoPreview: View {
    let item: DiscoverPosterItem
    @Environment(\.api) private var api

    var body: some View {
        HStack(alignment: .top, spacing: 14) {
            RemoteImage(url: api.image(item.posterUrl, width: ImageWidth.points(96)))
                .frame(width: 96, height: 144)
                .clipShape(.rect(cornerRadius: 10))
            VStack(alignment: .leading, spacing: 6) {
                Text(item.title).font(.headline).foregroundStyle(Theme.text)
                if !item.originalTitle.isEmpty, item.originalTitle != item.title {
                    Text(item.originalTitle).font(.caption).foregroundStyle(Theme.textMuted).lineLimit(1)
                }
                let meta = [
                    item.typeLabel,
                    item.year.map(String.init),
                    item.rating > 0 ? String(format: "★ %.1f", locale: AppLanguage.germanLocale, item.rating) : nil,
                    item.extent.isEmpty ? nil : item.extent,
                ].compactMap { $0 }
                if !meta.isEmpty {
                    Text(meta.joined(separator: " · ")).font(.caption).foregroundStyle(Theme.accent2)
                }
                if !item.genres.isEmpty {
                    Text(item.genres.joined(separator: " · ")).font(.caption.weight(.medium)).foregroundStyle(Theme.accent2)
                }
                if !item.overview.isEmpty {
                    Text(item.overview).font(.caption).foregroundStyle(Theme.textMuted).lineLimit(6)
                }
                if item.libraryStatus != nil {
                    Label(String(localized: .libraryStatusInLibrary), systemImage: "circle.fill")
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(Theme.success)
                        .labelStyle(.titleAndIcon)
                        .imageScale(.small)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(16)
        .frame(width: 340)
        .background(Theme.background)
    }
}

/// 左上角斜标（已入库，绿）
struct RibbonBadge: View {
    let ribbon: DiscoverRibbon

    var body: some View {
        GeometryReader { proxy in
            // 同 Web：带宽 62%、左移 18%、距顶 8pt，绕中心逆时针 45°
            let width = proxy.size.width
            Text(ribbon.label)
                .font(.system(size: 9, weight: .bold))
                .tracking(0.8)
                .foregroundStyle(.white)
                .frame(width: width * 0.62)
                .padding(.vertical, 2)
                .background(gradient)
                .rotationEffect(.degrees(-45))
                .position(x: width * 0.13, y: 15)
        }
        .allowsHitTesting(false)
        .accessibilityLabel(ribbon.label)
    }

    private var gradient: LinearGradient {
        LinearGradient(colors: [Color(red: 0.06, green: 0.73, blue: 0.51), Color(red: 0.08, green: 0.72, blue: 0.65)], startPoint: .leading, endPoint: .trailing)
    }
}

/// 评分徽章：黑底 + 黄星 + 一位小数
struct RatingBadge: View {
    let rating: Double

    var body: some View {
        HStack(spacing: 3) {
            Image(systemName: "star.fill").font(.system(size: 9)).foregroundStyle(Theme.warning)
            Text(String(format: "%.1f", locale: AppLanguage.germanLocale, rating)).font(.caption2.weight(.semibold)).monospacedDigit()
        }
        .foregroundStyle(.white)
        .padding(.horizontal, 5).padding(.vertical, 2)
        .background(.black.opacity(0.7), in: .rect(cornerRadius: 6))
    }
}

/// 横滚海报行（对应 Web `MediaRow`）：标题 + 可选「查看完整榜单」+ 横滚卡片
struct DiscoverPosterRow: View {
    let title: String
    let items: [DiscoverPosterItem]
    var moreTitle = String(localized: .mediaDiscoveryFullList)
    var onMore: (() -> Void)?
    /// 不传按窗口宽度取（`CardMetrics.discoverPoster`）
    var cardWidth: CGFloat?
    @Environment(\.cardMetrics) private var cards

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(title)
                    .font(.title3.weight(.semibold))
                    .foregroundStyle(Theme.text)
                Spacer()
                if let onMore {
                    Button(moreTitle, action: onMore)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(Theme.textMuted)
                        .accessibilityIdentifier("row-more")
                }
            }
            .padding(.horizontal, cards.edge)
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(alignment: .top, spacing: cards.spacing) {
                    ForEach(items) { item in
                        DiscoverPosterCard(item: item)
                            .frame(width: cardWidth ?? cards.discoverPoster)
                    }
                }
                .padding(.horizontal, cards.edge)
                .padding(.vertical, 4)
            }
            .scrollClipDisabled()
        }
    }
}

/// 行加载骨架：标题实显、海报位闪烁（数据到达原位替换不跳版）
struct DiscoverRowSkeleton: View {
    let title: String
    var cardWidth: CGFloat?
    @Environment(\.cardMetrics) private var cards

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.title3.weight(.semibold))
                .foregroundStyle(Theme.text)
                .padding(.horizontal, cards.edge)
            HStack(spacing: cards.spacing) {
                // 张数按宽度定：iPad 横屏一行放得下 6～7 张，写死 4 张右边会空一截（真机反馈）
                ForEach(0 ..< cards.skeletonRowCount(cardWidth: cardWidth ?? cards.discoverPoster), id: \.self) { _ in
                    DiscoverSkeletonBlock(cornerRadius: Theme.posterRadius)
                        .frame(width: cardWidth ?? cards.discoverPoster, height: (cardWidth ?? cards.discoverPoster) * 1.5)
                }
            }
            .padding(.horizontal, cards.edge)
            // minWidth: 0 不能省：手机上 4 张占位共 572pt，宽过手机屏。只写 maxWidth 时外框会沿用
            // 子视图的 572，把整页 VStack 撑宽、居中后左右各溢出一截（首启时整页像被拉宽，
            // 等行数据到了才弹回）；两端都给才会老实取屏宽，多出的占位靠 clipped 裁掉
            .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)
            .clipped()
        }
        .accessibilityLabel(String(localized: .mediaDiscoveryLoadingRow(title)))
    }
}

/// 闪烁占位块
struct DiscoverSkeletonBlock: View {
    var cornerRadius: CGFloat = 8
    @State private var dim = false

    var body: some View {
        RoundedRectangle(cornerRadius: cornerRadius)
            .fill(Color.white.opacity(dim ? 0.04 : 0.08))
            .onAppear {
                withAnimation(.easeInOut(duration: 0.9).repeatForever(autoreverses: true)) { dim = true }
            }
    }
}

/// 海报网格的列定义
enum DiscoverGrid {
    /// 手机三列、宽屏自适应（影人作品页，同 Web）
    static let columns = [GridItem(.adaptive(minimum: 104, maximum: 170), spacing: 12, alignment: .top)]
    /// 手机两列、宽屏自适应（筛选结果、片单全列表 Web `grid-cols-2`；搜索结果 Web `minmax(148px,1fr)`）
    static let wideColumns = [GridItem(.adaptive(minimum: 148, maximum: 220), spacing: 16, alignment: .top)]
}
