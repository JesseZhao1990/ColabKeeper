import AppKit
import ServiceManagement
import SwiftUI
import UserNotifications

enum Page: String, CaseIterable, Identifiable {
    case overview, runtimes, console, files, jobs, settings
    var id: String { rawValue }
    var title: String {
        switch self {
        case .overview: return "概览"
        case .runtimes: return "运行时"
        case .console: return "控制台"
        case .files: return "文件"
        case .jobs: return "任务"
        case .settings: return "设置"
        }
    }
    var icon: String {
        switch self {
        case .overview: return "gauge.with.dots.needle.33percent"
        case .runtimes: return "cpu"
        case .console: return "chevron.left.forwardslash.chevron.right"
        case .files: return "folder"
        case .jobs: return "tray.full"
        case .settings: return "gearshape"
        }
    }
}

enum Setup: Equatable {
    case checking, needed, installing, failed(String), ready
}

final class Store: ObservableObject {
    @Published var page: Page = .overview
    @Published var setup: Setup = .checking
    @Published var installLog: [String] = []
    @Published var tick: Tick?
    @Published var refreshing = false
    @Published var lastRefresh: Date?
    @Published var error: EngineFailure?
    @Published var toast = ""

    // Sign-in
    @Published var signingIn = false
    @Published var authURL: URL?
    @Published var needCode = false
    @Published var code = ""
    private var loginTask: EngineTask?

    // Runtimes
    @Published var startingAccel: String?
    @Published var startProgress = ""
    @Published var stopping: Set<String> = []

    // Scheduled GPU request. The balance timer must not drive allocations.
    @Published var gpuPlan: GPUPlan?
    @Published var planAction: String?
    @Published var editingPlan = false
    var planTimer: Timer?
    var refreshAfterPlan = false

    // Console
    @Published var consoleEndpoint: String?
    @Published var cells: [String: [Cell]] = [:]
    @Published var draft = "import torch\nprint(torch.__version__, torch.cuda.is_available())"
    @Published var execTask: EngineTask?

    // Files
    @Published var filesEndpoint: String?
    @Published var filesPath = "content"
    @Published var listing: [FileItem] = []
    @Published var filesBusy = false
    @Published var filesStatus = ""

    // Jobs
    @Published var submittingJob = false

    var onChange: (() -> Void)?
    var snapshot = false
    private var timer: Timer?

    var runtimes: [Runtime] { tick?.runtimes ?? [] }
    var config: Config? { tick?.config }
    var catalog: [Accel] { tick?.catalog ?? [] }
    var signedIn: Bool { tick?.signedIn == true }

    // MARK: lifecycle

    func boot() {
        if Engine.shared.ready {
            setup = .ready
            refresh()
            if !snapshot { planCommand("status") }
        } else {
            setup = .needed
        }
        if !snapshot && !Engine.shared.demo {
            UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
        }
    }

    func install() {
        setup = .installing
        installLog = ["开始安装运行环境…"]
        Engine.shared.install(onLine: { [weak self] line in
            self?.installLog.append(line)
        }) { [weak self] ok in
            guard let self else { return }
            if ok {
                self.setup = .ready
                self.refresh()
                if !self.snapshot { self.planCommand("status") }
            } else {
                self.setup = .failed(self.installLog.last ?? "安装失败")
            }
        }
    }

    func banner(_ text: String) {
        toast = text
        DispatchQueue.main.asyncAfter(deadline: .now() + 3.5) { [weak self] in
            if self?.toast == text { self?.toast = "" }
        }
    }

    func decode<T: Decodable>(_ value: Any?, as type: T.Type) -> T? {
        guard let value, JSONSerialization.isValidJSONObject(value),
            let data = try? JSONSerialization.data(withJSONObject: value)
        else { return nil }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        do {
            return try decoder.decode(T.self, from: data)
        } catch {
            NSLog("decode %@ failed: %@", String(describing: T.self), String(describing: error))
            return nil
        }
    }

    // MARK: polling

    func refresh(then: (() -> Void)? = nil) {
        guard setup == .ready, !refreshing else {
            then?()
            return
        }
        refreshing = true
        Engine.shared.run("tick") { [weak self] result in
            guard let self else { return }
            self.refreshing = false
            switch result {
            case .success(let data):
                if let tick = self.decode(data, as: Tick.self) {
                    self.apply(tick)
                    self.error = nil
                } else {
                    self.error = EngineFailure(code: "decode", message: "无法读取引擎返回的数据。")
                }
            case .failure(let failure):
                self.error = failure
                self.schedule(after: 300)
            }
            if self.refreshAfterPlan {
                self.refreshAfterPlan = false
                self.refresh()
            }
            self.lastRefresh = Date()
            self.onChange?()
            then?()
        }
    }

    private func apply(_ tick: Tick) {
        Fmt.reference = tick.now
        self.tick = tick
        if let ep = consoleEndpoint, !tick.runtimes.orEmpty.contains(where: { $0.endpoint == ep }) {
            consoleEndpoint = nil
        }
        if consoleEndpoint == nil { consoleEndpoint = tick.runtimes.orEmpty.first?.endpoint }
        if let ep = filesEndpoint, !tick.runtimes.orEmpty.contains(where: { $0.endpoint == ep }) {
            filesEndpoint = nil
            listing = []
        }
        if filesEndpoint == nil { filesEndpoint = tick.runtimes.orEmpty.first?.endpoint }
        postNotifications(tick.alerts.orEmpty.filter { $0.notify == true })
        schedule(after: tick.nextPoll ?? 900)
    }

    func schedule(after seconds: Double) {
        timer?.invalidate()
        guard !snapshot else { return }
        timer = Timer.scheduledTimer(withTimeInterval: max(30, seconds), repeats: false) { [weak self] _ in
            self?.refresh()
        }
    }

    func postNotifications(_ alerts: [Alert]) {
        guard !snapshot, !Engine.shared.demo, !alerts.isEmpty else { return }
        let center = UNUserNotificationCenter.current()
        for alert in alerts {
            let content = UNMutableNotificationContent()
            content.title = alert.title
            content.body = alert.body
            if alert.level != "info" || alert.kind == "gpu" { content.sound = .default }
            content.userInfo = ["page": alert.kind == "job" ? "jobs" : (alert.kind == "gpu" || alert.endpoint != nil ? "runtimes" : "overview")]
            center.add(UNNotificationRequest(identifier: alert.id, content: content, trigger: nil))
        }
    }

    // MARK: account

    func login() {
        guard loginTask == nil else { return }
        signingIn = true
        error = nil
        needCode = false
        authURL = nil
        code = ""
        loginTask = Engine.shared.run(
            "login", keepInput: true,
            onEvent: { [weak self] event in
                guard let self else { return }
                if event["type"] as? String == "auth_url", let raw = event["url"] as? String, let url = URL(string: raw) {
                    self.authURL = url
                    NSWorkspace.shared.open(url)
                }
                if event["type"] as? String == "need_code" { self.needCode = true }
            }
        ) { [weak self] result in
            guard let self else { return }
            self.loginTask = nil
            self.signingIn = false
            self.needCode = false
            self.authURL = nil
            self.code = ""
            switch result {
            case .success(let data):
                let email = (data as? JSON)?["email"] as? String
                self.banner(email.map { "已登录 \($0)" } ?? "已登录")
                self.refresh()
            case .failure(let failure):
                if failure.code != "cancelled" { self.error = failure }
            }
        }
    }

    func submitCode() {
        let trimmed = code.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        loginTask?.send(line: trimmed)
        needCode = false
    }

    func cancelLogin() {
        loginTask?.cancel()
    }

    func logout() {
        Engine.shared.run("logout") { [weak self] result in
            self?.planCommand("status")
            if case .failure(let f) = result { self?.error = f }
            self?.refresh()
        }
    }

    // MARK: runtimes

    func start(_ accel: String, highMem: Bool, name: String, openConsole: Bool = false) {
        guard startingAccel == nil else { return }
        startingAccel = accel
        startProgress = "正在申请运行时…"
        Engine.shared.run(
            "start", ["accel": accel, "high_mem": highMem, "name": name],
            onEvent: { [weak self] event in
                if let text = event["text"] as? String { self?.startProgress = text }
            }
        ) { [weak self] result in
            guard let self else { return }
            self.startingAccel = nil
            self.startProgress = ""
            switch result {
            case .success(let data):
                let rt = self.decode(data, as: Runtime.self)
                self.banner("\(rt?.name ?? "运行时") 已启动")
                if let rt, openConsole {
                    self.consoleEndpoint = rt.endpoint
                    self.page = .console
                }
                self.refresh()
            case .failure(let failure):
                self.error = failure
                self.refresh()
            }
        }
    }

    func stop(_ endpoint: String) {
        guard !stopping.contains(endpoint) else { return }
        stopping.insert(endpoint)
        Engine.shared.run("stop", ["endpoint": endpoint]) { [weak self] result in
            guard let self else { return }
            self.stopping.remove(endpoint)
            switch result {
            case .success(let data):
                let info = data as? JSON
                if let minutes = info?["minutes"] as? Double, let cost = info?["est_cost"] as? Double {
                    self.banner("已停止：用了 \(Fmt.duration(minutes: minutes))，约 \(String(format: "%.2f", cost)) 单元")
                } else {
                    self.banner("已停止")
                }
            case .failure(let failure):
                self.error = failure
            }
            self.refresh()
        }
    }

    func stopAll() {
        for rt in runtimes where rt.jobId == nil { stop(rt.endpoint) }
    }

    func pin(_ endpoint: String, _ pinned: Bool) {
        Engine.shared.run("pin", ["endpoint": endpoint, "pinned": pinned]) { [weak self] _ in
            self?.banner(pinned ? "已设为保持运行，不会被自动停止" : "已恢复闲置自动停止")
            self?.refresh()
        }
    }

    func rename(_ endpoint: String, _ name: String) {
        Engine.shared.run("rename", ["endpoint": endpoint, "name": name]) { [weak self] _ in self?.refresh() }
    }

    // MARK: console

    var consoleCells: [Cell] { consoleEndpoint.flatMap { cells[$0] } ?? [] }

    func execute(_ code: String) {
        guard let endpoint = consoleEndpoint, execTask == nil else { return }
        let source = code.trimmingCharacters(in: .newlines)
        guard !source.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        let cell = Cell(code: source)
        cells[endpoint, default: []].append(cell)
        execTask = Engine.shared.run(
            "exec", ["endpoint": endpoint, "code": source],
            onEvent: { event in
                switch event["type"] as? String {
                case "started":
                    cell.count = event["count"] as? Int
                case "stream":
                    cell.append(text: event["text"] as? String ?? "", isError: event["name"] as? String == "stderr")
                case "display":
                    let data = event["data"] as? JSON ?? [:]
                    if let b64 = (data["image/png"] ?? data["image/jpeg"]) as? String,
                        let bytes = Data(base64Encoded: b64, options: .ignoreUnknownCharacters)
                    {
                        cell.outputs.append(.image(id: UUID(), bytes))
                    } else if let text = data["text/plain"] as? String {
                        cell.outputs.append(.text(id: UUID(), text, isError: false))
                    }
                case "error":
                    let trace = (event["traceback"] as? [String])?.joined(separator: "\n") ?? ""
                    let head = "\(event["ename"] as? String ?? "Error"): \(event["evalue"] as? String ?? "")"
                    cell.outputs.append(.text(id: UUID(), trace.isEmpty ? head : trace, isError: true))
                    cell.state = "error"
                case "clear":
                    cell.outputs.removeAll()
                case "notice":
                    cell.outputs.append(.notice(id: UUID(), event["text"] as? String ?? ""))
                default:
                    break
                }
            }
        ) { [weak self] result in
            guard let self else { return }
            self.execTask = nil
            switch result {
            case .success(let data):
                let info = data as? JSON
                if cell.state != "error" { cell.state = (info?["status"] as? String) == "ok" ? "ok" : "error" }
            case .failure(let failure):
                cell.state = "failed"
                cell.outputs.append(.notice(id: UUID(), failure.text))
            }
        }
    }

    func interrupt() {
        guard let endpoint = consoleEndpoint else { return }
        Engine.shared.run("interrupt", ["endpoint": endpoint]) { [weak self] result in
            if case .failure(let f) = result { self?.error = f }
        }
    }

    func restartKernel() {
        guard let endpoint = consoleEndpoint else { return }
        Engine.shared.run("restart", ["endpoint": endpoint]) { [weak self] result in
            switch result {
            case .success: self?.banner("内核已重启，之前的变量已清空")
            case .failure(let f): self?.error = f
            }
        }
    }

    func clearConsole() {
        if let endpoint = consoleEndpoint { cells[endpoint] = [] }
    }

    // MARK: files

    func list(_ path: String? = nil) {
        guard let endpoint = filesEndpoint else { return }
        let target = path ?? filesPath
        filesBusy = true
        Engine.shared.run("ls", ["endpoint": endpoint, "path": target]) { [weak self] result in
            guard let self else { return }
            self.filesBusy = false
            switch result {
            case .success(let data):
                if let listing = self.decode(data, as: Listing.self) {
                    self.filesPath = listing.path
                    self.listing = listing.items
                    self.filesStatus = "\(listing.items.count) 项"
                }
            case .failure(let f):
                self.error = f
            }
        }
    }

    func goUp() {
        var parts = filesPath.split(separator: "/").map(String.init)
        guard !parts.isEmpty else { return }
        parts.removeLast()
        list(parts.joined(separator: "/"))
    }

    func upload(_ urls: [URL]) {
        guard let endpoint = filesEndpoint, !urls.isEmpty else { return }
        var queue = urls
        filesBusy = true
        func next() {
            guard let url = queue.first else {
                filesBusy = false
                banner("上传完成")
                list()
                return
            }
            queue.removeFirst()
            let remote = (filesPath.isEmpty ? "" : filesPath + "/") + url.lastPathComponent
            filesStatus = "上传 \(url.lastPathComponent)…"
            Engine.shared.run(
                "upload", ["endpoint": endpoint, "local": url.path, "remote": remote],
                onEvent: { [weak self] event in
                    if let sent = event["sent"] as? Double, let total = event["total"] as? Double, total > 0 {
                        self?.filesStatus = "上传 \(url.lastPathComponent) \(Int(sent / total * 100))%"
                    }
                }
            ) { [weak self] result in
                if case .failure(let f) = result { self?.error = f }
                next()
            }
        }
        next()
    }

    func download(_ item: FileItem, to url: URL) {
        guard let endpoint = filesEndpoint else { return }
        filesBusy = true
        filesStatus = "下载 \(item.name)…"
        Engine.shared.run("download", ["endpoint": endpoint, "remote": item.path, "local": url.path]) { [weak self] result in
            guard let self else { return }
            self.filesBusy = false
            switch result {
            case .success:
                self.filesStatus = "已下载 \(item.name)"
                NSWorkspace.shared.activateFileViewerSelecting([url])
            case .failure(let f):
                self.error = f
            }
        }
    }

    func delete(_ item: FileItem) {
        guard let endpoint = filesEndpoint else { return }
        Engine.shared.run("rm", ["endpoint": endpoint, "path": item.path]) { [weak self] result in
            if case .failure(let f) = result { self?.error = f }
            self?.list()
        }
    }

    func makeFolder(_ name: String) {
        guard let endpoint = filesEndpoint, !name.isEmpty else { return }
        let path = (filesPath.isEmpty ? "" : filesPath + "/") + name
        Engine.shared.run("mkdir", ["endpoint": endpoint, "path": path]) { [weak self] result in
            if case .failure(let f) = result { self?.error = f }
            self?.list()
        }
    }

    // MARK: jobs

    func submitJob(_ spec: JSON, done: @escaping (Bool) -> Void) {
        submittingJob = true
        Engine.shared.run("job-start", spec) { [weak self] result in
            guard let self else { return }
            self.submittingJob = false
            switch result {
            case .success:
                self.banner("任务已提交，会在后台运行并自动停止运行时")
                done(true)
                self.refresh()
            case .failure(let f):
                self.error = f
                done(false)
            }
        }
    }

    func cancelJob(_ id: String) {
        Engine.shared.run("job-cancel", ["id": id]) { [weak self] result in
            if case .failure(let f) = result { self?.error = f }
            self?.banner("已请求取消，正在停止运行时")
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) { self?.refresh() }
        }
    }

    func removeJob(_ id: String) {
        Engine.shared.run("job-remove", ["id": id]) { [weak self] result in
            if case .failure(let f) = result { self?.error = f }
            self?.refresh()
        }
    }

    // MARK: settings

    func setConfig(_ patch: JSON) {
        Engine.shared.run("config-set", ["patch": patch]) { [weak self] result in
            guard let self else { return }
            switch result {
            case .success: self.refresh()
            case .failure(let f): self.error = f
            }
        }
    }

    func addGrant(date: Date, units: Double, note: String) {
        let day = Fmt.isoDay.string(from: date)
        Engine.shared.run("grant-add", ["date": day, "units": units, "note": note]) { [weak self] result in
            switch result {
            case .success: self?.banner("已记录这笔发放"); self?.refresh()
            case .failure(let f): self?.error = f
            }
        }
    }

    func removeGrant(_ id: String) {
        Engine.shared.run("grant-remove", ["id": id]) { [weak self] _ in self?.refresh() }
    }

    var launchAtLogin: Bool {
        get { SMAppService.mainApp.status == .enabled }
        set {
            do {
                if newValue { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() }
            } catch {
                self.error = EngineFailure(code: "login_item", message: "设置登录启动失败：\(error.localizedDescription)", hint: "可以在 系统设置 › 通用 › 登录项 里手动添加。")
            }
            objectWillChange.send()
        }
    }
}

extension Optional where Wrapped: RangeReplaceableCollection {
    var orEmpty: Wrapped { self ?? Wrapped() }
}
