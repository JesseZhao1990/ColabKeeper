import Foundation

/// Selection order is request order. Toggling off and back on moves a GPU to the end.
struct GPUSelection {
    private(set) var ids: [String]

    init(ids: [String] = []) { self.ids = ids }

    mutating func toggle(_ id: String) {
        if let index = ids.firstIndex(of: id) {
            ids.remove(at: index)
        } else {
            ids.append(id)
        }
    }
}

struct GPUPlan: Decodable, Identifiable {
    let id: String
    let accel: String
    let accels: [String]
    let rounds: Int
    let highMem: Bool
    let interval: Int
    let minBalance: Double
    let startAt: Double
    let endAt: Double?
    let nextAt: Double?
    let lastAt: Double?
    let attempts: Int
    let status: String
    let message: String
    let endpoint: String?

    var active: Bool { status == "waiting" || status == "paused" }
    func reserves(_ model: String) -> Bool { status == "waiting" && accels.contains(model) }
    var paused: Bool { status == "paused" }
    var label: String {
        if status == "success" || status == "existing" { return accel }
        return accels.joined(separator: " → ") + (highMem ? " · 高内存" : "")
    }
    var progress: String {
        let prefix = accels.count > 1 ? "\(rounds) 轮 · " : ""
        return prefix + "已申请 \(attempts) 次"
    }
    var statusLabel: String {
        switch status {
        case "waiting": return attempts == 0 ? "等待申请" : "等待重试"
        case "paused": return "已暂停"
        case "success": return "申请成功"
        case "existing": return "已有同型号"
        case "cancelled": return "已取消"
        case "expired": return "已到期"
        case "attention": return "需要核对"
        default: return "申请已停止"
        }
    }

    var wakeAt: Double? {
        guard status == "waiting", let nextAt else { return nil }
        return min(nextAt, endAt ?? nextAt)
    }

    var nextDescription: String {
        guard let nextAt, status == "waiting" else { return statusLabel }
        if let endAt, nextAt >= endAt { return "\(Fmt.dateTime(endAt)) 到期，无下一轮" }
        return "下次 \(Fmt.dateTime(nextAt))"
    }
}

private struct GPUPlanReply: Decodable {
    let plan: GPUPlan?
    let alert: Alert?
}

extension Store {
    // Only this one-shot timer triggers allocation. Refresh, menu opens and
    // status queries cannot initiate another attempt before the saved time.
    func planCommand(_ action: String, _ fields: JSON = [:]) {
        guard !snapshot, setup == .ready, planAction == nil else { return }
        planTimer?.invalidate()
        planTimer = nil
        planAction = action
        var payload = fields
        payload["action"] = action
        if let id = gpuPlan?.id { payload["id"] = id }
        Engine.shared.run("gpu-plan", payload) { [weak self] result in
            guard let self else { return }
            self.planAction = nil
            defer { self.onChange?() }
            switch result {
            case .failure(let failure):
                self.error = failure
                // Re-read durable state after crashes or another instance's operation.
                // Never retry an unknown POST directly from the UI.
                let delay = failure.code == "plan_busy" ? 30 : (action == "step" ? 300 : 5)
                self.setPlanTimer(after: Double(action == "status" ? 60 : delay), action: "status")
            case .success(let data):
                guard let reply = self.decode(data, as: GPUPlanReply.self) else {
                    self.error = EngineFailure(code: "decode", message: "无法读取定时申请状态。")
                    return
                }
                self.gpuPlan = reply.plan
                if action == "create" { self.editingPlan = false }
                guard let plan = reply.plan else { return }
                if let wake = plan.wakeAt {
                    self.setPlanTimer(after: wake - Date().timeIntervalSince1970, action: "step")
                }
                if let alert = reply.alert {
                    if alert.notify == true { self.postNotifications([alert]) }
                    if action == "step" || alert.notify == true {
                        self.banner(alert.title)
                        if self.refreshing { self.refreshAfterPlan = true } else { self.refresh() }
                    }
                }
            }
        }
    }

    private func setPlanTimer(after delay: Double, action: String) {
        let timer = Timer(timeInterval: max(0.2, delay), repeats: false) { [weak self] _ in
            self?.planCommand(action)
        }
        planTimer = timer
        RunLoop.main.add(timer, forMode: .common)
    }
}
