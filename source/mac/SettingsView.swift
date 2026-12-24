import AppKit
import SwiftUI

struct SettingsView: View {
    @EnvironmentObject var store: Store
    @State private var draft: Config?
    @State private var grantDate = Date()
    @State private var grantUnits = 100.0
    @State private var grantNote = ""
    @State private var confirmLogout = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            PageHeader(title: "设置", subtitle: nil) { EmptyView() }
                .padding(.horizontal, 24)
                .padding(.top, 20)
                .padding(.bottom, 6)
            form
        }
    }

    var form: some View {
        Form {
            account
            if let draft {
                plan(draft)
                grants(draft)
                reminders(draft)
                autostop(draft)
                jobs(draft)
            }
            app
        }
        .formStyle(.grouped)
        .onAppear { draft = store.config }
        .onChange(of: store.config) { _, new in draft = new }
        .confirmationDialog("退出登录？", isPresented: $confirmLogout) {
            Button("退出登录", role: .destructive) { store.logout() }
        } message: {
            Text("会删除本机钥匙串里的 Colab 登录信息，官方 colab 命令也会一起退出。不会停止正在运行的运行时。")
        }
    }

    // MARK: sections

    var account: some View {
        Section("谷歌账号") {
            if store.signedIn {
                LabeledContent("已登录", value: store.tick?.account?.email ?? "已登录")
                if let tier = store.tick?.account?.tierLabel { LabeledContent("订阅", value: tier) }
                HStack {
                    Spacer()
                    Button("在浏览器打开 Colab") { NSWorkspace.shared.open(URL(string: "https://colab.research.google.com/")!) }
                    Button("退出登录…") { confirmLogout = true }
                }
            } else {
                if let problem = store.tick?.signInProblem, !store.signingIn {
                    SignInNotice(message: problem.message, hint: problem.hint)
                } else {
                    Text("还没有登录。登录后才能查看余额、启动运行时。").foregroundStyle(.secondary)
                }
                LoginControls().frame(maxWidth: .infinity)
            }
        }
    }

    func plan(_ cfg: Config) -> some View {
        Section {
            Toggle("我的订阅每月发放计算单元", isOn: bind(cfg, \.plan.enabled, ["plan": ["enabled": "$"]]))
            if cfg.plan.enabled {
                Picker("订阅", selection: Binding(
                    get: { cfg.plan.name },
                    set: { name in
                        let units = store.tick?.presets?.first { $0.name == name }?.units ?? cfg.plan.units
                        update { $0.plan.name = name; $0.plan.units = units }
                        store.setConfig(["plan": ["name": name, "units": units]])
                    })
                ) {
                    ForEach(store.tick?.presets ?? [], id: \.name) { p in Text("\(p.name)（每月 \(Int(p.units))）").tag(p.name) }
                    Text("其他").tag("其他")
                }
                row("每月单元数", "\(Int(cfg.plan.units))", bind(cfg, \.plan.units, ["plan": ["units": "$"]]), 0...100000, step: 50)
                row("每月几号发放", "\(Int(cfg.plan.day)) 号", bind(cfg, \.plan.day, ["plan": ["day": "$"]]), 1...31)
            }
        } header: {
            Text("订阅")
        } footer: {
            Text("用来推算余额里每一批单元什么时候过期（发放后 90 天）。发放日一般是订阅的扣费日，可以在 Google One 或 Colab 的账单页面查到。")
        }
    }

    func grants(_ cfg: Config) -> some View {
        Section {
            ForEach(cfg.grants) { g in
                HStack {
                    Text(g.date).monospacedDigit()
                    Text("\(Int(g.units)) 单元")
                    if !g.note.isEmpty { Text(g.note).foregroundStyle(.secondary) }
                    Spacer()
                    Button(role: .destructive) {
                        store.removeGrant(g.id)
                    } label: {
                        Image(systemName: "minus.circle")
                    }
                    .buttonStyle(.borderless)
                }
            }
            HStack(spacing: 10) {
                DatePicker("发放日期", selection: $grantDate, in: ...Date(), displayedComponents: .date)
                    .labelsHidden()
                TextField("单元数", value: $grantUnits, format: .number, prompt: Text("单元数"))
                    .labelsHidden()
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 80)
                Text("单元").foregroundStyle(.secondary)
                TextField("备注", text: $grantNote, prompt: Text("备注（如：赠送）"))
                    .labelsHidden()
                    .textFieldStyle(.roundedBorder)
                Button("记录") {
                    store.addGrant(date: grantDate, units: grantUnits, note: grantNote)
                    grantNote = ""
                }
                .disabled(grantUnits <= 0)
            }
        } header: {
            Text("一次性发放")
        } footer: {
            Text("谷歌额外赠送或单独购买的单元记在这里。余额突然增加时，算力管家也会自动记一笔。")
        }
    }

    func reminders(_ cfg: Config) -> some View {
        Section("提醒") {
            Toggle("发送系统通知", isOn: bind(cfg, \.reminders.notify, ["reminders": ["notify": "$"]]))
            row("单元快过期时提醒", "提前 \(Int(cfg.reminders.expiryDays)) 天", bind(cfg, \.reminders.expiryDays, ["reminders": ["expiry_days": "$"]]), 1...60)
            row("很久没用时提醒", "\(Int(cfg.reminders.unusedDays)) 天没用", bind(cfg, \.reminders.unusedDays, ["reminders": ["unused_days": "$"]]), 1...60)
            row("运行时开太久时提醒", "每 \(Int(cfg.reminders.longRunHours)) 小时", bind(cfg, \.reminders.longRunHours, ["reminders": ["long_run_hours": "$"]]), 1...24)
        }
    }

    func autostop(_ cfg: Config) -> some View {
        Section {
            Toggle("自动停止闲置的运行时", isOn: bind(cfg, \.autostop.enabled, ["autostop": ["enabled": "$"]]))
            if cfg.autostop.enabled {
                row("闲置多久后提醒", "\(Int(cfg.autostop.idleMinutes)) 分钟", bind(cfg, \.autostop.idleMinutes, ["autostop": ["idle_minutes": "$"]]), 5...600, step: 5)
                row("提醒后再等", "\(Int(cfg.autostop.graceMinutes)) 分钟", bind(cfg, \.autostop.graceMinutes, ["autostop": ["grace_minutes": "$"]]), 0...120, step: 5)
                Picker("适用范围", selection: bind(cfg, \.autostop.scope, ["autostop": ["scope": "$"]])) {
                    Text("只管算力管家启动的运行时").tag("app")
                    Text("所有运行时（包括网页版和 VS Code 打开的）").tag("all")
                }
                row("单台最长运行", cfg.autostop.maxHours == 0 ? "不限制" : "\(Int(cfg.autostop.maxHours)) 小时", bind(cfg, \.autostop.maxHours, ["autostop": ["max_hours": "$"]]), 0...24)
            }
        } header: {
            Text("自动停止")
        } footer: {
            Text("“闲置”指内核没有在执行代码。用 nohup 等方式在后台跑的程序不算执行，这种情况请在运行时上打开「保持运行」。网络断开或读不到状态时不会自动停止。")
        }
    }

    func jobs(_ cfg: Config) -> some View {
        Section("任务") {
            LabeledContent("结果下载到") {
                HStack {
                    Text(cfg.jobs.downloadTo).lineLimit(1).truncationMode(.middle)
                    Button("更改…") {
                        let panel = NSOpenPanel()
                        panel.canChooseFiles = false
                        panel.canChooseDirectories = true
                        panel.canCreateDirectories = true
                        if panel.runModal() == .OK, let url = panel.url {
                            update { $0.jobs.downloadTo = url.path }
                            store.setConfig(["jobs": ["download_to": url.path]])
                        }
                    }
                }
            }
        }
    }

    var app: some View {
        Section("应用") {
            Toggle("登录 Mac 时自动打开", isOn: Binding(get: { store.launchAtLogin }, set: { store.launchAtLogin = $0 }))
            LabeledContent("数据文件夹") {
                Button("在访达中打开") { NSWorkspace.shared.open(Engine.shared.dataFolder) }
            }
            LabeledContent("运行环境") {
                HStack {
                    Text(Engine.shared.ready ? "已安装" : "未安装").foregroundStyle(.secondary)
                    Button("重新安装") {
                        store.install()
                        store.page = .overview
                    }
                }
            }
        }
    }

    // MARK: helpers

    /// Title on the left, value and stepper arrows on the right.
    private func row(_ title: String, _ value: String, _ binding: Binding<Double>, _ range: ClosedRange<Double>, step: Double = 1) -> some View {
        LabeledContent(title) {
            HStack(spacing: 6) {
                Text(value).monospacedDigit()
                Stepper(title, value: binding, in: range, step: step).labelsHidden()
            }
        }
    }

    private func update(_ change: (inout Config) -> Void) {
        guard var cfg = draft else { return }
        change(&cfg)
        draft = cfg
    }

    /// Binding into the local draft that also sends a one-key patch ("$" is replaced by the value).
    private func bind<T>(_ cfg: Config, _ path: WritableKeyPath<Config, T>, _ template: [String: [String: String]]) -> Binding<T> {
        Binding(
            get: { (draft ?? cfg)[keyPath: path] },
            set: { value in
                update { $0[keyPath: path] = value }
                var patch: JSON = [:]
                for (section, fields) in template {
                    var inner: JSON = [:]
                    for (key, _) in fields { inner[key] = value }
                    patch[section] = inner
                }
                store.setConfig(patch)
            })
    }
}
