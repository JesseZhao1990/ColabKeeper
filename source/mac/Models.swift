import Foundation

// Shapes of the engine's JSON (snake_case keys are converted automatically).

struct Tick: Decodable {
    var signedIn: Bool
    var reason: String?
    var reasonHint: String?
    var reasonCode: String?
    /// Why sign-in is needed, when it is more than "never signed in".
    var signInProblem: (message: String, hint: String)? {
        guard !signedIn, let reason, let code = reasonCode, code != "signed_out" else { return nil }
        return (reason, reasonHint ?? "")
    }
    var account: Account?
    var ccu: CCU?
    var runtimes: [Runtime]?
    var forecast: Forecast?
    var estimates: [Estimate]?
    var usage: Usage?
    var series: [SeriesPoint]?
    var trackingSince: Double?
    var alerts: [Alert]?
    var jobs: [Job]?
    var history: [HistoryEntry]?
    var config: Config
    var catalog: [Accel]
    var presets: [Preset]?
    var nextPoll: Double?
    var now: Double?
}

struct Account: Decodable {
    var email: String?
    var tier: String?
    var tierLabel: String? {
        switch tier {
        case "SUBSCRIPTION_TIER_PRO": return "Colab Pro 权益"
        case "SUBSCRIPTION_TIER_PRO_PLUS": return "Colab Pro+ 权益"
        case "SUBSCRIPTION_TIER_FREE": return "免费版"
        default: return nil
        }
    }
}

struct CCU: Decodable {
    var balance: Double
    var rate: Double
    var count: Int
}

struct Runtime: Decodable, Identifiable, Equatable {
    var endpoint: String
    var name: String
    var accelerator: String
    var label: String
    var shape: String
    var startedAt: Double
    var startKnown: Bool
    var minutes: Double
    var rate: Double
    var rateSource: String
    var estCost: Double
    var busy: Bool?
    var idleMinutes: Double?
    var kernels: Int?
    var pinned: Bool
    var createdByApp: Bool
    var jobId: String?
    var id: String { endpoint }
}

struct Chunk: Decodable, Identifiable {
    var grantedAt: Double
    var expiresAt: Double
    var units: Double
    var source: String
    var note: String?
    var id: Double { expiresAt }
    var sourceLabel: String {
        switch source {
        case "manual": return "手动记录"
        case "detected": return "自动检测"
        default: return "按订阅推算"
        }
    }
}

struct Forecast: Decodable {
    var chunks: [Chunk]
    var unknownUnits: Double
    var next: Chunk?
}

struct Estimate: Decodable, Identifiable {
    var id: String
    var label: String
    var memory: String
    var rate: Double
    var source: String
    var hours: Double?
}

struct Usage: Decodable {
    var week: Double
    var month: Double
}

struct SeriesPoint: Decodable, Identifiable {
    var day: String
    var balance: Double
    var id: String { day }
    var date: Date { Fmt.isoDay.date(from: day) ?? Date() }
}

struct Alert: Decodable, Identifiable, Equatable {
    var id: String
    var kind: String
    var level: String
    var title: String
    var body: String
    var notify: Bool?
    var endpoint: String?
    var jobId: String?
}

struct Job: Decodable, Identifiable, Equatable {
    var id: String
    var name: String
    var kind: String
    var script: String
    var accel: String
    var label: String?
    var status: String
    var createdAt: Double
    var startedAt: Double?
    var finishedAt: Double?
    var estCost: Double?
    var outputs: Int?
    var error: String?
    var exitCode: Int?
    var downloadTo: String
    var log: String
    var endpoint: String?

    var active: Bool { !["done", "failed", "cancelled"].contains(status) }
    var statusLabel: String {
        switch status {
        case "queued": return "排队中"
        case "allocating": return "申请运行时"
        case "uploading": return "上传文件"
        case "installing": return "安装依赖"
        case "running": return "运行中"
        case "collecting": return "下载输出"
        case "stopping": return "释放运行时"
        case "done": return "已完成"
        case "failed": return "失败"
        case "cancelled": return "已取消"
        default: return status
        }
    }
}

struct HistoryEntry: Decodable, Identifiable {
    var endpoint: String
    var name: String
    var accelerator: String
    var shape: String
    var startedAt: Double
    var endedAt: Double
    var minutes: Double
    var estCost: Double
    var reason: String
    var id: String { endpoint + String(endedAt) }
    var reasonLabel: String {
        switch reason {
        case "manual": return "手动停止"
        case "gpu_mismatch": return "配置不符已释放"
        case "autostop_idle": return "闲置自动停止"
        case "autostop_max_hours": return "超时自动停止"
        case "job_done": return "任务完成"
        case "job_failed": return "任务失败"
        case "job_cancelled": return "任务取消"
        default: return "已结束"
        }
    }
}

struct Accel: Decodable, Identifiable, Hashable {
    var id: String
    var label: String
    var variant: String
    var memory: String
    var refRate: Double
    var highMem: Bool
    var note: String
}

struct Preset: Decodable, Hashable {
    var name: String
    var units: Double
}

struct Config: Decodable, Equatable {
    struct Plan: Decodable, Equatable {
        var enabled: Bool
        var name: String
        var units: Double
        var day: Double
    }
    struct Grant: Decodable, Identifiable, Equatable {
        var id: String
        var date: String
        var units: Double
        var note: String
    }
    struct Reminders: Decodable, Equatable {
        var notify: Bool
        var expiryDays: Double
        var unusedDays: Double
        var longRunHours: Double
    }
    struct AutoStop: Decodable, Equatable {
        var enabled: Bool
        var idleMinutes: Double
        var graceMinutes: Double
        var scope: String
        var maxHours: Double
    }
    struct Jobs: Decodable, Equatable {
        var downloadTo: String
    }
    var plan: Plan
    var grants: [Grant]
    var reminders: Reminders
    var autostop: AutoStop
    var jobs: Jobs
}

struct FileItem: Decodable, Identifiable, Hashable {
    var name: String
    var path: String
    var type: String
    var size: Int?
    var modified: String?
    var id: String { path }
    var isDir: Bool { type == "directory" }
}

struct Listing: Decodable {
    var path: String
    var items: [FileItem]
}

// One output block in the console.
enum OutputPiece: Identifiable {
    case text(id: UUID, String, isError: Bool)
    case image(id: UUID, Data)
    case notice(id: UUID, String)
    var id: UUID {
        switch self {
        case .text(let id, _, _), .image(let id, _), .notice(let id, _): return id
        }
    }
}

final class Cell: ObservableObject, Identifiable {
    let id = UUID()
    let code: String
    @Published var count: Int?
    @Published var outputs: [OutputPiece] = []
    @Published var state: String = "running"  // running / ok / error / failed
    init(code: String) { self.code = code }

    func append(text: String, isError: Bool = false) {
        if case .text(let id, let old, let wasError)? = outputs.last, wasError == isError {
            var merged = old + text
            if merged.count > 60_000 { merged = "…（前面的输出已省略）\n" + merged.suffix(50_000) }
            outputs[outputs.count - 1] = .text(id: id, merged, isError: isError)
        } else {
            outputs.append(.text(id: UUID(), text, isError: isError))
        }
    }
}

enum Fmt {
    static let isoDay: DateFormatter = {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        return f
    }()
    static let monthDay: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "zh_CN")
        f.dateFormat = "M月d日"
        return f
    }()
    static let dayTime: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "zh_CN")
        f.dateFormat = "M月d日 HH:mm"
        return f
    }()

    static func units(_ v: Double) -> String {
        v >= 100 ? String(format: "%.0f", v) : String(format: "%.1f", v)
    }
    static func rate(_ v: Double) -> String { String(format: "%.2f", v) }
    static func duration(minutes: Double) -> String {
        if minutes < 1 { return "不到 1 分钟" }
        if minutes < 60 { return "\(Int(minutes)) 分钟" }
        let h = Int(minutes / 60)
        let m = Int(minutes.truncatingRemainder(dividingBy: 60))
        return m == 0 ? "\(h) 小时" : "\(h) 小时 \(m) 分"
    }
    static func hours(_ h: Double?) -> String {
        guard let h else { return "—" }
        if h >= 100 { return String(format: "%.0f 小时", h) }
        return String(format: "%.1f 小时", h)
    }
    static func date(_ ts: Double) -> String { monthDay.string(from: Date(timeIntervalSince1970: ts)) }
    static func dateTime(_ ts: Double) -> String { dayTime.string(from: Date(timeIntervalSince1970: ts)) }
    /// Reference time for "N 天后": the engine's clock at the last refresh,
    /// so tiles, alerts and the menu all show the same day count.
    static var reference: Double?
    static func daysLeft(_ ts: Double) -> String {
        let days = (ts - (reference ?? Date().timeIntervalSince1970)) / 86400
        if days < 1 { return "24 小时内" }
        return "\(Int(days)) 天后"
    }
    static func bytes(_ n: Int?) -> String {
        guard let n else { return "—" }
        return ByteCountFormatter.string(fromByteCount: Int64(n), countStyle: .file)
    }
    static func modified(_ iso: String?) -> String {
        guard let iso else { return "" }
        let parser = ISO8601DateFormatter()
        parser.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let date = parser.date(from: iso) ?? ISO8601DateFormatter().date(from: iso)
        return date.map { dayTime.string(from: $0) } ?? ""
    }
}
