import SwiftUI

struct GPUPlanEditor: View {
    @EnvironmentObject var store: Store
    @State var selection: GPUSelection
    @State var highMem: Bool
    @State private var later = false
    @State private var start = Date().addingTimeInterval(30 * 60)
    @State private var interval = 10
    @State private var duration = 360
    @State private var minimum = "0"

    private var models: [Accel] { store.catalog.filter { $0.variant == "GPU" } }
    private var chosen: [Accel] { models.filter { selection.ids.contains($0.id) } }
    private var highMemIDs: [String] { chosen.filter(\.highMem).map(\.id) }
    private var memoryTitle: String {
        guard !highMemIDs.isEmpty && highMemIDs.count < chosen.count else { return "高内存" }
        return "高内存（仅 \(highMemIDs.joined(separator: "、"))）"
    }
    private var threshold: Double? {
        guard let n = Double(minimum), (0...100000).contains(n) else { return nil }
        return n
    }
    private func rate(_ model: Accel) -> Double {
        let base = store.tick?.estimates?.first { $0.id == model.id }?.rate ?? model.refRate
        return base * (highMem && model.highMem ? 1.1 : 1)
    }

    private var estimate: String? {
        let rates = chosen.map(rate)
        guard let low = rates.min(), let high = rates.max() else { return nil }
        let range = low == high ? Fmt.rate(low) : "\(Fmt.rate(low))–\(Fmt.rate(high))"
        return "约 \(range) 单元/小时"
    }

    private var existing: String? {
        selection.ids.first { id in store.runtimes.contains { $0.accelerator == id } }
    }
    private var busy: Bool { store.planAction != nil }

    var body: some View {
        Card {
            HStack {
                Label("定时申请 GPU", systemImage: "clock.arrow.circlepath").font(.headline)
                Spacer()
                if let estimate {
                    Text(estimate).monospacedDigit().foregroundStyle(.secondary)
                        .help("单台运行时每小时的预计消耗，实际以 Colab 为准")
                }
            }
            Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 10) {
                GridRow {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("目标型号")
                        Text("可多选").font(.caption)
                    }.foregroundStyle(.secondary)
                    HStack(spacing: 8) {
                        ForEach(models) { model in modelButton(model) }
                    }
                }
                GridRow {
                    Color.clear.frame(width: 0, height: 0)
                    HStack {
                        if selection.ids.isEmpty {
                            Text("按点击顺序申请，缺货时尝试下一种。")
                                .foregroundStyle(.secondary)
                        } else {
                            Text("申请顺序  \(selection.ids.joined(separator: " → "))")
                                .fontWeight(.medium)
                                .help("再次点击可取消选择，重新选中会排到最后")
                        }
                        Spacer(minLength: 8)
                        Toggle(memoryTitle, isOn: $highMem).disabled(highMemIDs.isEmpty)
                            .help("仅提高支持机型的系统内存，显存不变")
                    }.font(.callout)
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
                }.buttonStyle(.borderedProminent).disabled(warning != nil || chosen.isEmpty)
            }
        }
        .disabled(busy)
    }

    private func modelButton(_ model: Accel) -> some View {
        let index = selection.ids.firstIndex(of: model.id)
        let selected = index != nil
        return Button {
            selection.toggle(model.id)
            if highMemIDs.isEmpty { highMem = false }
        } label: {
            VStack(spacing: 4) {
                HStack(spacing: 5) {
                    if let index {
                        Image(systemName: "\(index + 1).circle.fill").foregroundStyle(Theme.accent)
                    } else {
                        Image(systemName: "circle").foregroundStyle(.tertiary)
                    }
                    Text(model.id).font(.headline)
                }
                Text(model.memory).font(.caption).foregroundStyle(.secondary)
            }
            .lineLimit(1)
            .padding(.vertical, 7)
            .frame(maxWidth: .infinity)
            .background(RoundedRectangle(cornerRadius: 8)
                .fill(selected ? Theme.accent.opacity(0.10) : Color.primary.opacity(0.025)))
            .overlay(RoundedRectangle(cornerRadius: 8)
                .stroke(selected ? Theme.accent : Theme.line, lineWidth: selected ? 1.5 : 1))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("\(model.label) · \(model.memory) · 约 \(Fmt.rate(rate(model))) 单元/小时")
        .accessibilityLabel("\(model.label)，显存 \(model.memory)")
        .accessibilityValue(index.map { "已选，第 \($0 + 1) 顺位" } ?? "未选")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private var idleNote: String {
        guard let rule = store.config?.autostop, rule.enabled else { return "闲置自动停止已关闭，请记得手动停止。" }
        return "闲置满 \(Int(rule.idleMinutes + rule.graceMinutes)) 分钟会自动停止。"
    }

    private var warning: String? {
        guard threshold != nil else { return "请输入 0 到 100000 之间的余额。" }
        if later && start <= Date() { return "请选择未来的开始时间。" }
        if !later, let existing { return "已有 \(existing) 在运行，请取消选择该型号或指定稍后的时间。" }
        return nil
    }

    private func submit() {
        guard let threshold, warning == nil, !chosen.isEmpty else { return }
        var fields: JSON = ["accels": selection.ids, "high_mem": highMem && !highMemIDs.isEmpty, "interval": interval,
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
                Text(plan.progress + (plan.lastAt.map { " · 上次 \(Fmt.dateTime($0))" } ?? ""))
                    .monospacedDigit().foregroundStyle(.secondary)
            }.font(.caption)
        }
    }
}
