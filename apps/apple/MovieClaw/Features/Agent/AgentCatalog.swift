import Foundation

/// 对话框可选的模型清单。
///
/// 会话页与新任务页共享同一份：模块级缓存，一分钟内不重复请求；失败与空清单不缓存，
/// 下次进入重试（用户去网页接入模型后回来就能用）。
@MainActor
enum AgentCatalog {
    private static var models: (list: [API.LlmModelOptionView], at: Date)?

    /// 空清单 = 服务器还没接入模型（锁定输入框）；nil = 加载失败（不锁定，交给提交时的服务端错误兜底）
    static func modelOptions(api: APIClient) async -> [API.LlmModelOptionView]? {
        if let models, Date.now.timeIntervalSince(models.at) < 60 { return models.list }
        guard let list = try? await api.llmModels() else { return nil }
        if !list.isEmpty { models = (list, .now) }
        return list
    }

    /// 选择器当前生效的选项：显式引用命中的项，否则全局默认项
    static func resolve(_ options: [API.LlmModelOptionView], ref: String?) -> API.LlmModelOptionView? {
        if let ref, let hit = options.first(where: { $0.ref == ref }) { return hit }
        return options.first(where: \.isDefault) ?? options.first
    }
}

/// 对话框「模型 / 思维链」最近一次的选择（本机记忆，对应 Web `lib/composer-prefs.ts`）。
///
/// 会话里的选择随消息写进轨迹、由服务端沿用；新任务页没有历史可沿用，以这里记下的上次选择为起点。
/// 记忆不是事实源：读回来要对着模型清单校验，失效的直接丢弃。
struct AgentComposerPrefs: Equatable, Codable {
    /// 模型引用；nil = 默认模型
    var model: String?
    /// 思维链档位；nil = 模型默认
    var thinking: String?

    private static let key = "movieclaw.composer.choice"

    static func load() -> AgentComposerPrefs {
        guard let data = UserDefaults.standard.data(forKey: key),
              let prefs = try? JSONDecoder().decode(AgentComposerPrefs.self, from: data) else { return .init() }
        return prefs
    }

    func save() {
        if model == nil, thinking == nil {
            UserDefaults.standard.removeObject(forKey: Self.key)
        } else if let data = try? JSONEncoder().encode(self) {
            UserDefaults.standard.set(data, forKey: Self.key)
        }
    }

    /// 对着已加载的清单校验：模型不在清单里 → 模型与档位一起丢弃；档位不在生效模型的菜单里 → 只丢档位
    func reconciled(with options: [API.LlmModelOptionView]) -> AgentComposerPrefs {
        guard !options.isEmpty else { return self }
        let effective: API.LlmModelOptionView
        if let model {
            guard let hit = options.first(where: { $0.ref == model }) else { return .init() }
            effective = hit
        } else {
            guard let fallback = options.first(where: \.isDefault) ?? options.first else { return self }
            effective = fallback
        }
        let thinking = thinking.flatMap { effective.thinkingLevels.contains($0) ? $0 : nil }
        return AgentComposerPrefs(model: model, thinking: thinking)
    }
}

/// 思维链强度控件的纯逻辑（对应 Web `lib/thinking-level-control.ts`）。
///
/// 服务端只下发一个字符串菜单（thinking_levels），前端按菜单形状决定控件长相：
/// 空 → 不渲染；一档 → 两格分段（默认 / 该档）；两档及以上 → 横向离散滑杆（更快 ↔ 更聪明）。
/// 「默认」= 不发参数、用模型自身行为，不是强度轴上的一点：滑杆上不占刻度，靠「恢复默认」回去。
enum AgentThinking {
    static let order = ["off", "minimal", "low", "medium", "high", "xhigh", "max"]
    static let labels: [String: String] = [
        "off": String(localized: .agentThinkingOff), "minimal": String(localized: .agentThinkingMinimal), "low": String(localized: .agentThinkingLow), "medium": String(localized: .agentThinkingMedium), "high": String(localized: .agentThinkingHigh), "xhigh": String(localized: .agentThinkingXhigh), "max": String(localized: .agentThinkingMax),
    ]

    enum Shape { case hidden, toggle, slider }

    /// 服务端菜单 → 按词汇表排序的刻度（词汇表外的值丢弃）
    static func stops(_ levels: [String]) -> [String] { order.filter(levels.contains) }

    static func shape(_ stops: [String]) -> Shape {
        stops.isEmpty ? .hidden : stops.count == 1 ? .toggle : .slider
    }

    static func label(_ value: String?) -> String {
        guard let value else { return String(localized: .mediaTracksDefault) }
        return labels[value] ?? value
    }

    struct ListItem: Identifiable {
        var level: String?
        var label: String
        var description: String
        var id: String { level ?? "default" }
    }

    /// 分段形态的格子：只有「关」的模型（kimi-k2.6、glm-5.x）写成「开启（模型默认）/ 关闭」
    static func listItems(_ stops: [String]) -> [ListItem] {
        if stops == ["off"] {
            return [
                ListItem(level: nil, label: String(localized: .agentThinkingEnabled), description: String(localized: .agentThinkingEnabledDescription)),
                ListItem(level: "off", label: String(localized: .commonOff), description: String(localized: .agentThinkingDisabledDescription)),
            ]
        }
        return [ListItem(level: nil, label: String(localized: .mediaTracksDefault), description: String(localized: .agentThinkingDefaultDescription))]
            + stops.map { ListItem(level: $0, label: label($0), description: String(localized: .agentThinkingLevelDescription(label($0)))) }
    }
}
