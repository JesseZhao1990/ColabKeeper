import SwiftUI

struct GPUPlanEditor: View {
    @EnvironmentObject var store: Store
    @State var accel: String
    @State var highMem: Bool
    @State private var later = false
    @State private var start = Date().addingTimeInterval(30 * 60)
    @State private var interval = 10
    @State private var duration = 360
    @State private var minimum = "0"

    private var selection: Accel? { store.catalog.first { $0.id == accel && $0.variant == "GPU" } }
    private var threshold: Double? {
        guard let n = Double(minimum), (0...100000).contains(n) else { return nil }
        return n
    }
    private var rate: Double {
        let base = store.tick?.estimates?.first { $0.id == accel }?.rate ?? selection?.refRate ?? 0
        return base * (highMem ? 1.1 : 1)
    }
    private var existing: Bool { store.runtimes.contains { $0.accelerator == accel } }
    private var busy: Bool { store.planAction != nil }

    var body: some View {
        Card {
            HStack {
                Label("定时申请 GPU", systemImage: "clock.arrow.circlepath").font(.headline)
                Spacer()
                Text("约 \(Fmt.rate(rate)) 单元/小时").monospacedDigit().foregroundStyle(.secondary)
            }
            Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 10) {
                GridRow {
                    Text("目标型号").foregroundStyle(.secondary)
                    HStack(spacing: 16) {
                        Picker("目标型号", selection: $accel) {
                            ForEach(store.catalog.filter { $0.variant == "GPU" }) { a in
                                Text("\(a.label) · \(a.memory)").tag(a.id)
                            }
                        }
                        .labelsHidden().frame(width: 244)
                        .onChange(of: accel) { _, _ in if selection?.highMem != true { highMem = false } }
                        Toggle("高内存", isOn: $highMem).disabled(selection?.highMem != true)
                            .help("提高系统内存，显存不变")
                    }
                }
                GridRow {
                    Text("开始时间").foregroundStyle(.secondary)
                    HStack {
                        Picker("开始时间", selection: $later) {
                            Text("现在").tag(false)
                            Text("指定时间").tag(true)
                        }
                        .labelsHidden().pickerStyle(.segmented).frame(width: 170)
                        if later {
                            DatePicker("首次申请", selection: $start, displayedComponents: [.date, .hourAndMinute])
                                .labelsHidden().environment(\.locale, Locale(identifier: "zh_CN"))
                        }
                    }
                }
                GridRow {
                    Text("缺货重试").foregroundStyle(.secondary)
                    HStack(spacing: 14) {
                        Picker("间隔", selection: $interval) {
                            ForEach([5, 10, 15, 30, 60], id: \.self) { n in Text("每 \(n) 分钟").tag(n) }
                        }.labelsHidden().frame(width: 130)
                        Text("持续").foregroundStyle(.secondary)
                        Picker("持续时间", selection: $duration) {
                            ForEach([1, 3, 6, 12, 24, 48, 72], id: \.self) { h in Text("\(h) 小时").tag(h * 60) }
                            Text("直到成功").tag(0)
                        }.labelsHidden().frame(width: 140)
                    }
                }
                GridRow {
                    Text("最低余额").foregroundStyle(.secondary)
                    HStack {
                        TextField("0", text: $minimum).textFieldStyle(.roundedBorder).frame(width: 76)
                        Text("单元").foregroundStyle(.secondary)
                        Text("余额为零或低于此值时停止申请，不限制开机后的消耗。")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            Divider()
            HStack(alignment: .center, spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    if let warning {
                        Text(warning).foregroundStyle(.orange)
                    } else {
                        Text("只申请一台，成功后停止重试。\(idleNote)")
                    }
                    Text("关窗后菜单栏继续运行。休眠或退出时暂停，唤醒或重新打开后继续。")
                        .foregroundStyle(.secondary)
                    if store.config?.reminders.notify == false {
                        Text("系统通知已在设置中关闭。").foregroundStyle(.orange)
                    }
                }
                .font(.caption).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                Button("取消") { store.editingPlan = false }
                Button(action: submit) {
                    if busy { ProgressView().controlSize(.small) }
                    else { Text("启用定时申请") }
                }.buttonStyle(.borderedProminent).disabled(warning != nil || selection == nil)
            }
        }
        .disabled(busy)
    }

    private var idleNote: String {
        guard let rule = store.config?.autostop, rule.enabled else { return "闲置自动停止已关闭，请记得手动停止。" }
        return "闲置满 \(Int(rule.idleMinutes + rule.graceMinutes)) 分钟会自动停止。"
    }

    private var warning: String? {
        guard threshold != nil else { return "请输入 0 到 100000 之间的余额。" }
        if later && start <= Date() { return "请选择未来的开始时间。" }
        if !later && existing { return "已有同型号运行时，请先检查现有机器，或指定稍后的时间。" }
        return nil
    }

    private func submit() {
        guard let threshold, warning == nil else { return }
        var fields: JSON = ["accel": accel, "high_mem": highMem, "interval": interval,
                            "duration": duration, "min_balance": threshold]
        if later { fields["start_at"] = start.timeIntervalSince1970 }
        if let email = store.tick?.account?.email { fields["email"] = email }
        store.planCommand("create", fields)
    }
}

struct GPUPlanCard: View {
    @EnvironmentObject var store: Store
    let plan: GPUPlan

    private var running: Bool { store.planAction == "step" }
    private var color: Color {
        switch plan.status {
        case "success": return .green
        case "failed", "attention": return .red
        case "waiting": return Theme.accent
        default: return .secondary
        }
    }

    var body: some View {
        Card {
            HStack(spacing: 10) {
                Label("定时申请 \(plan.label)", systemImage: "clock.arrow.circlepath").font(.headline)
                if running { ProgressView().controlSize(.small) }
                Badge(text: running ? "正在核对并申请" : plan.statusLabel, color: color)
                Spacer()
                Group {
                    if plan.active {
                        Button(plan.paused ? "继续" : "暂停") { store.planCommand(plan.paused ? "resume" : "pause") }
                        Button("取消申请", role: .destructive) { store.planCommand("cancel") }
                    } else {
                        if let endpoint = plan.endpoint, store.runtimes.contains(where: { $0.endpoint == endpoint && $0.jobId == nil }) {
                            Button("打开控制台") {
                                store.consoleEndpoint = endpoint
                                store.page = .console
                            }
                        }
                        Button("收起") { store.planCommand("clear") }.help("仅清除计划记录，保留已启动的运行时")
                    }
                }
                .disabled(store.planAction != nil)
            }
            if plan.active {
                HStack(spacing: 14) {
                    if !plan.paused && !running { Text(plan.nextDescription).fontWeight(.medium) }
                    Text("每 \(plan.interval) 分钟")
                    if let end = plan.endAt { Text("截止 \(Fmt.dateTime(end))") }
                    else { Text("直到成功") }
                    if plan.minBalance > 0 { Text("最低余额 \(Fmt.units(plan.minBalance))") }
                }.font(.callout).monospacedDigit()
            }
            HStack {
                Text(running ? "正在检查账号、余额和实际配置，请稍候。" : plan.message)
                    .foregroundStyle(plan.status == "attention" ? Color.red : Color.secondary)
                Spacer()
                Text("已申请 \(plan.attempts) 次" + (plan.lastAt.map { " · 上次 \(Fmt.dateTime($0))" } ?? ""))
                    .monospacedDigit().foregroundStyle(.secondary)
            }.font(.caption)
        }
    }
}
