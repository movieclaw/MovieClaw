/// 工作量计数：一次操作做了多少事（视图刷新几次、菜单生成几次），给性能预算测试用（docs/design/performance.md §3.1）。
///
/// 耗时随机器、系统版本波动，次数不会：系统 26 上才卡的问题，在系统 27 上数次数一样看得出来。
/// 只在 Debug 构建里计数，Release 是空函数。
enum WorkCounter {
    #if DEBUG
    private(set) static var counts: [String: Int] = [:]

    static func add(_ work: String) { counts[work, default: 0] += 1 }
    static func reset() { counts = [:] }
    #else
    static func add(_: String) {}
    #endif
}
