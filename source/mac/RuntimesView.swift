import SwiftUI

struct RuntimesView: View {
    @EnvironmentObject var store: Store
    @State private var accel = "T4"
    @State private var pickedAccel = false
    @State private var highMem = false
    @State private var name = ""
    @State private var confirmStop: Runtime?

    var body: some View {
        PageScaffold(title: "运行时", subtitle: "运行时开着就按小时扣单元，不论是否在计算。") {
            HStack {
                if store.gpuPlan?.active != true && !store.editingPlan {
                    Button {
                        store.editingPlan = true
                    } label: {
                        Label("定时申请 GPU", systemImage: "clock.arrow.circlepath")
                    }.disabled(store.planAction != nil || store.startingAccel != nil)
                }
                if store.runtimes.count > 1 {
                    Button("全部停止") { store.stopAll() }
                }
                Button {
                    store.refresh()
                } label: {
                    Label("刷新", systemImage: "arrow.clockwise")
                }
                .disabled(store.refreshing)
            }
        } content: {
            if store.editingPlan && store.gpuPlan?.active != true {
                GPUPlanEditor(selection: GPUSelection(ids: initialGPUs), highMem: initialGPUs.contains(accel) && highMem)
            } else if let plan = store.gpuPlan {
                GPUPlanCard(plan: plan)
            }
            active
            if !store.editingPlan { newRuntime }
            history
        }
        .id(store.editingPlan)
        .confirmationDialog(
            "停止「\(confirmStop?.name ?? "")」？", isPresented: Binding(get: { confirmStop != nil }, set: { if !$0 { confirmStop = nil } }),
            presenting: confirmStop
        ) { rt in
            Button("停止运行时", role: .destructive) { store.stop(rt.endpoint) }
        } message: { _ in
            Text("运行时上 /content 里的文件会被清除，没下载的结果请先在「文件」里保存。")
        }
    }

    private var initialGPUs: [String] {
        if Engine.shared.demo && store.snapshot,
           let arg = CommandLine.arguments.first(where: { $0.hasPrefix("--plan-models=") }) {
            return arg.dropFirst("--plan-models=".count).split(separator: ",").map(String.init)
        }
        // The manual launcher's default T4 is not consent to schedule a T4.
        guard pickedAccel || highMem, store.catalog.contains(where: { $0.id == accel && $0.variant == "GPU" }) else { return [] }
        return [accel]
    }

    @ViewBuilder var active: some View {
        if store.runtimes.isEmpty {
            Card {
                HStack(spacing: 12) {
                    Image(systemName: "moon.zzz").font(.title2).foregroundStyle(.secondary)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("没有运行中的运行时").font(.headline)
                        Text(store.editingPlan ? "目前没有运行时扣费。申请成功后，新机器会显示在这里。" : "现在没有在扣单元。下面选一种加速器启动，或者到「任务」里提交脚本。")
                            .foregroundStyle(.secondary)
                    }
                }
            }
        } else {
            VStack(spacing: 12) {
                ForEach(store.runtimes) { rt in RuntimeCard(runtime: rt, confirmStop: $confirmStop) }
            }
        }
    }

    var newRuntime: some View {
        Card("新建运行时") {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 170), spacing: 10)], spacing: 10) {
                ForEach(store.catalog) { item in
                    Button {
                        pickedAccel = true
                        accel = item.id
                        if !item.highMem { highMem = false }
                    } label: {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack {
                                Text(item.label).font(.headline)
                                Spacer()
                                if accel == item.id { Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.accent) }
                            }
                            Text(item.memory.isEmpty ? "无加速器" : "显存 \(item.memory)").font(.caption).foregroundStyle(.secondary)
                            Text("约 \(String(format: "%g", rate(item))) 单元/小时").font(.caption.monospacedDigit())
                            Text(item.note).font(.caption2).foregroundStyle(.tertiary)
                        }
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(
                            RoundedRectangle(cornerRadius: 10)
                                .fill(accel == item.id ? Theme.accent.opacity(0.10) : Color.primary.opacity(0.03)))
                        .overlay(
                            RoundedRectangle(cornerRadius: 10)
                                .stroke(accel == item.id ? Theme.accent : Theme.line, lineWidth: accel == item.id ? 1.5 : 1))
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            HStack(spacing: 14) {
                TextField("名称（可选）", text: $name).textFieldStyle(.roundedBorder).frame(width: 220)
                Toggle("高内存", isOn: $highMem)
                    .disabled(!(store.catalog.first { $0.id == accel }?.highMem ?? false))
                    .help("CPU、T4、A100 提供高内存机型，消耗略高")
                Spacer()
                if store.startingAccel != nil {
                    ProgressView().controlSize(.small)
                    Text(store.startProgress).font(.callout).foregroundStyle(.secondary)
                }
                Button {
                    store.start(accel, highMem: highMem, name: name, openConsole: false)
                    name = ""
                } label: {
                    Label("启动", systemImage: "play.fill")
                }
                .buttonStyle(.borderedProminent)
                .disabled(store.startingAccel != nil || store.gpuPlan?.reserves(accel) == true)
            }
            if let plan = store.gpuPlan, plan.active {
                if plan.reserves(accel) {
                    Text("已有同型号定时申请。如需手动启动，请先暂停或取消计划。")
                        .font(.caption).foregroundStyle(.orange)
                }
            } else {
                Text("想等指定型号有空闲时再启动？选好 GPU 后，点右上角「定时申请 GPU」。")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    func rate(_ item: Accel) -> Double {
        store.tick?.estimates?.first { $0.id == item.id }?.rate ?? item.refRate
    }

    @ViewBuilder var history: some View {
        if let history = store.tick?.history, !history.isEmpty {
            Card("最近结束的运行时") {
                Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 6) {
                    ForEach(history.prefix(12)) { h in
                        GridRow {
                            Text(h.name).lineLimit(1)
                            Text(Fmt.dateTime(h.startedAt)).foregroundStyle(.secondary)
                            Text(Fmt.duration(minutes: h.minutes)).monospacedDigit()
                            Text("约 \(String(format: "%.2f", h.estCost)) 单元").monospacedDigit()
                            Badge(text: h.reasonLabel, color: h.reason.hasPrefix("autostop") ? .orange : .secondary)
                        }
                        .font(.callout)
                    }
                }
            }
        }
    }
}

struct RuntimeCard: View {
    @EnvironmentObject var store: Store
    var runtime: Runtime
    @Binding var confirmStop: Runtime?
    @State private var editing = false
    @State private var newName = ""

    var body: some View {
        Card {
            HStack(alignment: .top, spacing: 14) {
                Image(systemName: runtime.accelerator.hasPrefix("V") ? "square.grid.3x3.fill" : (runtime.accelerator == "CPU" ? "cpu" : "memorychip"))
                    .font(.system(size: 26))
                    .foregroundStyle(Theme.accent)
                    .frame(width: 36)
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 8) {
                        if editing {
                            TextField("名称", text: $newName, onCommit: {
                                store.rename(runtime.endpoint, newName)
                                editing = false
                            })
                            .textFieldStyle(.roundedBorder).frame(width: 220)
                        } else {
                            Text(runtime.name).font(.title3.weight(.semibold))
                            Button {
                                newName = runtime.name
                                editing = true
                            } label: {
                                Image(systemName: "pencil")
                            }
                            .buttonStyle(.borderless)
                        }
                        Badge(text: runtime.label, color: Theme.accent)
                        state
                        if runtime.jobId != nil { Badge(text: "任务专用", color: .purple) }
                        if runtime.pinned { Badge(text: "保持运行", color: .blue) }
                    }
                    HStack(spacing: 16) {
                        Label((runtime.startKnown ? "" : "至少 ") + Fmt.duration(minutes: runtime.minutes), systemImage: "clock")
                        Label("约 \(String(format: "%.2f", runtime.estCost)) 单元", systemImage: "bolt")
                        Label(
                            "\(String(format: "%g", runtime.rate)) 单元/小时\(runtime.rateSource == "measured" ? "（实测）" : "（参考）")",
                            systemImage: "speedometer")
                    }
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    if let note = autostopNote {
                        Text(note).font(.caption).foregroundStyle(.secondary)
                    }
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 8) {
                    HStack {
                        Button("控制台") {
                            store.consoleEndpoint = runtime.endpoint
                            store.page = .console
                        }
                        Button("文件") {
                            store.filesEndpoint = runtime.endpoint
                            store.filesPath = "content"
                            store.page = .files
                            store.list("content")
                        }
                        Button(role: .destructive) {
                            confirmStop = runtime
                        } label: {
                            if store.stopping.contains(runtime.endpoint) {
                                ProgressView().controlSize(.small)
                            } else {
                                Text("停止")
                            }
                        }
                        .disabled(store.stopping.contains(runtime.endpoint) || runtime.jobId != nil)
                    }
                    if runtime.jobId == nil {
                        Toggle("保持运行", isOn: Binding(get: { runtime.pinned }, set: { store.pin(runtime.endpoint, $0) }))
                            .toggleStyle(.switch)
                            .controlSize(.small)
                            .help("打开后不会因为闲置被自动停止，适合在后台跑长任务")
                    }
                }
            }
        }
    }

    @ViewBuilder var state: some View {
        if let busy = runtime.busy {
            if busy {
                Badge(text: "正在计算", color: .green)
            } else {
                Badge(text: "闲置 \(Fmt.duration(minutes: runtime.idleMinutes ?? 0))", color: (runtime.idleMinutes ?? 0) >= 20 ? .orange : .secondary)
            }
        } else {
            Badge(text: "状态未知", color: .secondary)
        }
    }

    var autostopNote: String? {
        guard let rule = store.config?.autostop else { return nil }
        if runtime.jobId != nil { return "任务结束后会自动停止。" }
        if runtime.pinned { return "已设为保持运行，不会自动停止。" }
        if !rule.enabled { return "自动停止已关闭。" }
        if rule.scope == "app" && !runtime.createdByApp { return "这台不是从算力管家启动的，不会自动停止（可在设置里改成「所有运行时」）。" }
        let limit = rule.idleMinutes + rule.graceMinutes
        return "闲置满 \(Int(limit)) 分钟会自动停止。"
    }
}
