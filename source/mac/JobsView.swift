import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct JobsView: View {
    @EnvironmentObject var store: Store
    @State private var script: URL?
    @State private var extras: [URL] = []
    @State private var accel = "T4"
    @State private var highMem = false
    @State private var args = ""
    @State private var pip = ""
    @State private var keep = false
    @State private var maxHours = 0.0
    @State private var logJob: Job?
    @State private var confirmCancel: Job?

    var jobs: [Job] { store.tick?.jobs ?? [] }

    var body: some View {
        PageScaffold(title: "任务", subtitle: "把本机的脚本或笔记本放到 GPU 上跑，跑完自动下载结果并停止运行时。") {
            Button {
                store.refresh()
            } label: {
                Label("刷新", systemImage: "arrow.clockwise")
            }
            .disabled(store.refreshing)
        } content: {
            form
            list
        }
        .sheet(item: $logJob) { job in LogSheet(job: job) }
        .confirmationDialog(
            "取消任务「\(confirmCancel?.name ?? "")」？", isPresented: Binding(get: { confirmCancel != nil }, set: { if !$0 { confirmCancel = nil } }),
            presenting: confirmCancel
        ) { job in
            Button("取消任务并停止运行时", role: .destructive) { store.cancelJob(job.id) }
        } message: { _ in
            Text("已经写进 outputs 文件夹的文件会先下载下来。")
        }
    }

    var form: some View {
        Card("新任务") {
            Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 10) {
                GridRow {
                    Text("脚本").foregroundStyle(.secondary)
                    HStack {
                        Text(script?.path ?? "选择 .py 脚本或 .ipynb 笔记本")
                            .foregroundStyle(script == nil ? .secondary : .primary)
                            .lineLimit(1).truncationMode(.middle)
                        Spacer()
                        Button("选择…") { pickScript() }
                    }
                }
                GridRow {
                    Text("附带文件").foregroundStyle(.secondary)
                    HStack {
                        Text(extras.isEmpty ? "可选：数据或依赖的模块，会放在脚本旁边" : extras.map(\.lastPathComponent).joined(separator: "、"))
                            .foregroundStyle(extras.isEmpty ? .secondary : .primary)
                            .lineLimit(1).truncationMode(.tail)
                        Spacer()
                        if !extras.isEmpty { Button("清除") { extras = [] } }
                        Button("添加…") { pickExtras() }
                    }
                }
                GridRow {
                    Text("加速器").foregroundStyle(.secondary)
                    HStack {
                        Picker("", selection: $accel) {
                            ForEach(store.catalog) { a in Text("\(a.label)  ·  约 \(String(format: "%g", rate(a))) 单元/小时").tag(a.id) }
                        }
                        .labelsHidden()
                        .frame(width: 280)
                        Toggle("高内存", isOn: $highMem)
                            .disabled(!(store.catalog.first { $0.id == accel }?.highMem ?? false))
                    }
                }
                GridRow {
                    Text("脚本参数").foregroundStyle(.secondary)
                    TextField("例如 --epochs 3（笔记本忽略）", text: $args).textFieldStyle(.roundedBorder)
                }
                GridRow {
                    Text("安装包").foregroundStyle(.secondary)
                    TextField("例如 transformers datasets（可选）", text: $pip).textFieldStyle(.roundedBorder)
                }
                GridRow {
                    Text("其他").foregroundStyle(.secondary)
                    HStack(spacing: 16) {
                        Toggle("跑完保留运行时", isOn: $keep)
                        HStack(spacing: 6) {
                            Text("最长")
                            TextField("", value: $maxHours, format: .number).frame(width: 44).textFieldStyle(.roundedBorder)
                            Text("小时（0 为不限）")
                        }
                    }
                }
            }
            Divider()
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("程序在 /content/job 里运行，把要带回来的结果写到 outputs/ 文件夹。")
                    Text("结果会下载到：\(store.config?.jobs.downloadTo ?? "~/Downloads")")
                }
                .font(.caption).foregroundStyle(.secondary)
                Spacer()
                Button {
                    submit()
                } label: {
                    if store.submittingJob {
                        ProgressView().controlSize(.small)
                    } else {
                        Label("提交任务", systemImage: "paperplane.fill")
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(script == nil || store.submittingJob || !store.signedIn)
            }
        }
    }

    func rate(_ a: Accel) -> Double { store.tick?.estimates?.first { $0.id == a.id }?.rate ?? a.refRate }

    @ViewBuilder var list: some View {
        if jobs.isEmpty {
            Card {
                Text("还没有任务。比较适合的用法：批量转写音频、跑一遍评测、微调一个小模型、渲染或批处理数据。")
                    .foregroundStyle(.secondary)
            }
        } else {
            VStack(spacing: 10) {
                ForEach(jobs) { job in JobRow(job: job, showLog: { logJob = job }, cancel: { confirmCancel = job }) }
            }
        }
    }

    func pickScript() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [UTType(filenameExtension: "py"), UTType(filenameExtension: "ipynb")].compactMap { $0 }
        panel.allowsMultipleSelection = false
        if panel.runModal() == .OK { script = panel.url }
    }

    func pickExtras() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        if panel.runModal() == .OK { extras.append(contentsOf: panel.urls) }
    }

    func submit() {
        guard let script else { return }
        let spec: JSON = [
            "script": script.path,
            "files": extras.map(\.path),
            "accel": accel,
            "high_mem": highMem,
            "args": args,
            "pip": pip,
            "keep": keep,
            "max_hours": maxHours,
        ]
        store.submitJob(spec) { ok in
            if ok {
                self.script = nil
                extras = []
                args = ""
            }
        }
    }
}

struct JobRow: View {
    @EnvironmentObject var store: Store
    var job: Job
    var showLog: () -> Void
    var cancel: () -> Void

    var body: some View {
        Card {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: job.kind == "ipynb" ? "book.closed" : "doc.text")
                    .font(.title2).foregroundStyle(Theme.accent).frame(width: 30)
                VStack(alignment: .leading, spacing: 5) {
                    HStack(spacing: 8) {
                        Text(job.name).font(.headline)
                        Badge(text: job.label ?? job.accel, color: Theme.accent)
                        Badge(text: job.statusLabel, color: color)
                        if job.active { ProgressView().controlSize(.mini) }
                    }
                    Text(detail).font(.callout).foregroundStyle(.secondary)
                    if let error = job.error, !error.isEmpty {
                        Text(error).font(.callout).foregroundStyle(.red)
                    }
                }
                Spacer()
                HStack {
                    Button("日志") { showLog() }
                    if !job.active {
                        Button("打开结果") {
                            let url = URL(fileURLWithPath: (job.downloadTo as NSString).expandingTildeInPath)
                            if FileManager.default.fileExists(atPath: url.path) {
                                NSWorkspace.shared.open(url)
                            } else {
                                store.banner("这个任务没有下载到输出文件")
                            }
                        }
                        Button {
                            store.removeJob(job.id)
                        } label: {
                            Image(systemName: "trash")
                        }
                        .help("删除记录（不会删除已下载的结果）")
                    } else {
                        Button("取消", role: .destructive) { cancel() }
                    }
                }
            }
        }
    }

    var color: Color {
        switch job.status {
        case "done": return .green
        case "failed": return .red
        case "cancelled": return .secondary
        default: return .blue
        }
    }

    var detail: String {
        var parts = ["提交于 " + Fmt.dateTime(job.createdAt)]
        if let start = job.startedAt {
            let end = job.finishedAt ?? Date().timeIntervalSince1970
            parts.append("用时 " + Fmt.duration(minutes: (end - start) / 60))
        }
        if let cost = job.estCost { parts.append(String(format: "约 %.2f 单元", cost)) }
        if !job.active, let n = job.outputs { parts.append("\(n) 个输出文件") }
        return parts.joined(separator: " · ")
    }
}

struct LogSheet: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) var dismiss
    var job: Job
    @State private var text = ""
    let timer = Timer.publish(every: 3, on: .main, in: .common).autoconnect()

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("任务日志 · \(job.name)").font(.headline)
                Spacer()
                Button("在访达中显示") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: job.log)]) }
                Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction)
            }
            ScrollViewReader { proxy in
                ScrollView {
                    Text(text.isEmpty ? "（暂时没有输出）" : text)
                        .font(.system(size: 12, design: .monospaced))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(10)
                    Color.clear.frame(height: 1).id("end")
                }
                .background(RoundedRectangle(cornerRadius: 8).fill(Color(nsColor: .textBackgroundColor)))
                .onChange(of: text) { _, _ in proxy.scrollTo("end") }
            }
        }
        .padding(18)
        .frame(width: 760, height: 520)
        .onAppear(perform: load)
        .onReceive(timer) { _ in load() }
    }

    func load() {
        guard let handle = FileHandle(forReadingAtPath: job.log) else { return }
        defer { try? handle.close() }
        let size = (try? handle.seekToEnd()) ?? 0
        let start = size > 400_000 ? size - 400_000 : 0
        try? handle.seek(toOffset: start)
        let data = (try? handle.readToEnd()) ?? Data()
        let body = String(decoding: data, as: UTF8.self)
        text = start > 0 ? "…（只显示最后 400 KB）\n" + body : body
    }
}
