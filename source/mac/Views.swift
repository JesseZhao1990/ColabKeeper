import AppKit
import SwiftUI

enum Theme {
    static let accent = Color(red: 0.95, green: 0.52, blue: 0.05)
    static let card = Color(nsColor: .controlBackgroundColor)
    static let line = Color.primary.opacity(0.08)
    static func level(_ level: String) -> Color {
        switch level {
        case "critical": return .red
        case "warn": return .orange
        default: return .blue
        }
    }
    static func levelIcon(_ level: String) -> String {
        switch level {
        case "critical": return "exclamationmark.octagon.fill"
        case "warn": return "exclamationmark.triangle.fill"
        default: return "info.circle.fill"
        }
    }
}

struct Card<Content: View>: View {
    var title: String?
    var trailing: AnyView?
    @ViewBuilder var content: Content
    init(_ title: String? = nil, trailing: AnyView? = nil, @ViewBuilder content: () -> Content) {
        self.title = title
        self.trailing = trailing
        self.content = content()
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if title != nil || trailing != nil {
                HStack {
                    if let title { Text(title).font(.headline) }
                    Spacer()
                    trailing
                }
            }
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 12).fill(Theme.card))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.line))
    }
}

struct Badge: View {
    var text: String
    var color: Color = .secondary
    var body: some View {
        Text(text)
            .font(.caption.weight(.medium))
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(Capsule().fill(color.opacity(0.14)))
            .foregroundStyle(color)
    }
}

struct AlertRow: View {
    @EnvironmentObject var store: Store
    var alert: Alert
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: Theme.levelIcon(alert.level))
                .foregroundStyle(Theme.level(alert.level))
                .font(.title3)
            VStack(alignment: .leading, spacing: 3) {
                Text(alert.title).font(.body.weight(.semibold))
                Text(alert.body).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer()
            actions
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 10).fill(Theme.level(alert.level).opacity(0.08)))
    }

    @ViewBuilder var actions: some View {
        if alert.kind == "idle", let ep = alert.endpoint {
            Button("保持运行") { store.pin(ep, true) }
            Button("立即停止") { store.stop(ep) }
        } else if alert.kind == "long_run", let ep = alert.endpoint {
            Button("停止") { store.stop(ep) }
        } else if alert.kind == "expiry" || alert.kind == "unused" {
            Button("开一台 T4") { store.start("T4", highMem: false, name: "", openConsole: true) }
                .disabled(store.startingAccel != nil)
            Button("提交任务") { store.page = .jobs }
        } else if alert.kind == "job" {
            Button("查看任务") { store.page = .jobs }
        }
    }
}

struct EmptyState: View {
    var icon: String
    var title: String
    var message: String
    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: icon).font(.system(size: 34)).foregroundStyle(.tertiary)
            Text(title).font(.title3.weight(.semibold))
            Text(message).foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 420)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(40)
    }
}

struct RuntimePicker: View {
    @EnvironmentObject var store: Store
    @Binding var selection: String?
    var body: some View {
        Picker("运行时", selection: $selection) {
            if store.runtimes.isEmpty { Text("没有运行中的运行时").tag(String?.none) }
            ForEach(store.runtimes) { rt in
                Text("\(rt.name) · \(rt.label)").tag(Optional(rt.endpoint))
            }
        }
        .frame(maxWidth: 320)
    }
}

struct MainView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        HStack(spacing: 0) {
            sidebar
            Divider().ignoresSafeArea()
            ZStack(alignment: .top) {
                content
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                VStack(spacing: 8) {
                    if let error = store.error { ErrorBar(error: error) }
                    if !store.toast.isEmpty { ToastView(text: store.toast) }
                }
                .padding(.top, 10)
                .padding(.horizontal, 24)
                .animation(.easeOut(duration: 0.2), value: store.toast)
            }
            .background(Color(nsColor: .windowBackgroundColor).ignoresSafeArea())
        }
        .tint(Theme.accent)
    }

    // A plain sidebar instead of NavigationSplitView: no collapsing column,
    // and it renders the same on screen and in offscreen snapshots.
    var sidebar: some View {
        VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 8) {
                Image(systemName: "bolt.circle.fill").font(.title2).foregroundStyle(Theme.accent)
                Text("Colab 算力管家").font(.headline)
            }
            .padding(.horizontal, 8)
            .padding(.bottom, 14)
            ForEach(Page.allCases) { page in
                let selected = store.page == page
                Button {
                    store.page = page
                } label: {
                    HStack(spacing: 10) {
                        Image(systemName: page.icon).frame(width: 20)
                        Text(page.title)
                        Spacer()
                        if let count = badge(page) {
                            Text("\(count)")
                                .font(.caption.weight(.semibold)).monospacedDigit()
                                .padding(.horizontal, 6).padding(.vertical, 1)
                                .background(Capsule().fill(selected ? Theme.accent.opacity(0.22) : Color.primary.opacity(0.08)))
                        }
                    }
                    .font(.body.weight(selected ? .semibold : .regular))
                    .foregroundStyle(selected ? Theme.accent : Color.primary)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .background(RoundedRectangle(cornerRadius: 8).fill(selected ? Theme.accent.opacity(0.14) : Color.clear))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            Spacer()
            sidebarFooter
        }
        .padding(.horizontal, 10)
        .padding(.top, 6)
        .padding(.bottom, 14)
        .frame(width: 204)
        .frame(maxHeight: .infinity, alignment: .top)
        .background(Color.primary.opacity(0.035).ignoresSafeArea())
    }

    func badge(_ page: Page) -> Int? {
        switch page {
        case .runtimes:
            let n = store.runtimes.count
            return n > 0 ? n : nil
        case .jobs:
            let n = (store.tick?.jobs ?? []).filter(\.active).count
            return n > 0 ? n : nil
        default:
            return nil
        }
    }

    var sidebarFooter: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let ccu = store.tick?.ccu {
                Text("余额 \(Fmt.units(ccu.balance)) 单元").font(.callout.weight(.semibold))
                Text(ccu.rate > 0 ? "正在消耗 \(Fmt.rate(ccu.rate))/小时" : "当前没有消耗")
                    .font(.caption).foregroundStyle(.secondary)
            }
            HStack(spacing: 6) {
                if store.refreshing { ProgressView().controlSize(.mini) }
                Text(store.lastRefresh.map { "更新于 " + Fmt.dayTime.string(from: $0) } ?? "")
                    .font(.caption2).foregroundStyle(.tertiary)
            }
        }
        .padding(.horizontal, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder var content: some View {
        switch store.setup {
        case .checking:
            ProgressView()
        case .needed, .installing, .failed:
            SetupView()
        case .ready:
            if store.tick == nil {
                if store.error != nil {
                    EmptyState(icon: "bolt.horizontal.circle", title: "暂时读不到数据", message: "检查网络后点「刷新」。")
                        .overlay(alignment: .bottom) { Button("刷新") { store.refresh() }.padding(30) }
                } else {
                    ProgressView("正在读取 Colab 状态…")
                }
            } else if !store.signedIn && store.page != .settings && store.page != .jobs {
                SignInView()
            } else {
                switch store.page {
                case .overview: OverviewView()
                case .runtimes: RuntimesView()
                case .console: ConsoleView()
                case .files: FilesView()
                case .jobs: JobsView()
                case .settings: SettingsView()
                }
            }
        }
    }
}

struct ErrorBar: View {
    @EnvironmentObject var store: Store
    var error: EngineFailure
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "xmark.octagon.fill").foregroundStyle(.red)
            VStack(alignment: .leading, spacing: 2) {
                Text(error.message).font(.callout.weight(.semibold))
                if !error.hint.isEmpty {
                    Text(error.hint).font(.caption).foregroundStyle(.secondary).lineLimit(4)
                }
            }
            Spacer()
            Button {
                store.error = nil
            } label: {
                Image(systemName: "xmark")
            }
            .buttonStyle(.borderless)
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 10).fill(.regularMaterial))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.red.opacity(0.35)))
        .shadow(color: .black.opacity(0.08), radius: 8, y: 3)
        .frame(maxWidth: 640)
    }
}

struct ToastView: View {
    var text: String
    var body: some View {
        Label(text, systemImage: "checkmark.circle.fill")
            .font(.callout.weight(.medium))
            .padding(.horizontal, 14)
            .padding(.vertical, 8)
            .background(Capsule().fill(.regularMaterial))
            .overlay(Capsule().stroke(Theme.line))
            .shadow(color: .black.opacity(0.08), radius: 8, y: 3)
            .transition(.move(edge: .top).combined(with: .opacity))
    }
}

struct SetupView: View {
    @EnvironmentObject var store: Store
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Label("第一次使用：安装运行环境", systemImage: "shippingbox").font(.title2.weight(.semibold))
            Text("算力管家用谷歌官方的 google-colab-cli 连接 Colab。安装会在「应用支持」文件夹里建一个独立的 Python 环境，不会改动系统里的 Python。需要 Python 3.12 或更高版本（Homebrew 的 python3 即可），大约 1 分钟。")
                .foregroundStyle(.secondary)
            HStack {
                Button {
                    store.install()
                } label: {
                    Label(store.setup == .installing ? "正在安装…" : "安装运行环境", systemImage: "arrow.down.circle")
                }
                .buttonStyle(.borderedProminent)
                .disabled(store.setup == .installing)
                if store.setup == .installing { ProgressView().controlSize(.small) }
            }
            if case .failed(let msg) = store.setup {
                Text("安装失败：\(msg)").foregroundStyle(.red)
            }
            if !store.installLog.isEmpty {
                ScrollView {
                    Text(store.installLog.suffix(200).joined(separator: "\n"))
                        .font(.system(.caption, design: .monospaced))
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .textSelection(.enabled)
                }
                .padding(10)
                .background(RoundedRectangle(cornerRadius: 8).fill(Color.black.opacity(0.04)))
            }
            Spacer()
        }
        .padding(32)
        .frame(maxWidth: 720, alignment: .leading)
    }
}

struct SignInView: View {
    @EnvironmentObject var store: Store
    var body: some View {
        VStack(spacing: 18) {
            Image(systemName: "person.crop.circle.badge.checkmark").font(.system(size: 44)).foregroundStyle(Theme.accent)
            Text("登录谷歌账号").font(.title2.weight(.semibold))
            if let problem = store.tick?.signInProblem, !store.signingIn {
                SignInNotice(message: problem.message, hint: problem.hint).frame(maxWidth: 520)
            }
            Text("用有 Colab 计算单元的那个谷歌账号登录（就是开通 Gemini 订阅的账号）。登录由谷歌官方 google-colab-cli 完成，凭据保存在本机钥匙串。")
                .foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 460)
            LoginControls()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(40)
    }
}

/// Why the last sign-in can't be used (e.g. the Colab permission was not granted).
struct SignInNotice: View {
    var message: String
    var hint: String
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange).font(.title3)
            VStack(alignment: .leading, spacing: 3) {
                Text(message).font(.callout.weight(.semibold))
                if !hint.isEmpty { Text(hint).font(.callout).foregroundStyle(.secondary) }
            }
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(RoundedRectangle(cornerRadius: 10).fill(Color.orange.opacity(0.1)))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.orange.opacity(0.3)))
    }
}

struct LoginControls: View {
    @EnvironmentObject var store: Store
    var body: some View {
        VStack(spacing: 12) {
            if !store.signingIn {
                Button {
                    store.login()
                } label: {
                    Label("登录谷歌账号", systemImage: "arrow.right.circle.fill").padding(.horizontal, 6)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
            } else {
                VStack(alignment: .leading, spacing: 10) {
                    Text("1. 在打开的浏览器页面里选择有计算单元的账号。页面上的应用名是「Google Cloud SDK」，这是 colab-cli 用的谷歌官方登录。")
                        .font(.callout)
                    Text("2. 在权限列表里勾选「全选」（英文界面是 Select all），再点「继续」。不勾选的话读不到计算单元。")
                        .font(.callout.weight(.semibold)).foregroundStyle(Theme.accent)
                    Text("3. 谷歌会显示一串授权码，复制后粘贴到这里：").font(.callout)
                    HStack {
                        TextField("粘贴授权码", text: $store.code)
                            .textFieldStyle(.roundedBorder)
                            .frame(width: 320)
                            .onSubmit { store.submitCode() }
                        Button("完成登录") { store.submitCode() }
                            .buttonStyle(.borderedProminent)
                            .disabled(store.code.trimmingCharacters(in: .whitespaces).isEmpty)
                    }
                    HStack(spacing: 14) {
                        if let url = store.authURL {
                            Button("重新打开授权页") { NSWorkspace.shared.open(url) }
                            Button("复制授权链接") {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(url.absoluteString, forType: .string)
                            }
                        } else {
                            ProgressView().controlSize(.small)
                            Text("正在准备授权页…").font(.caption).foregroundStyle(.secondary)
                        }
                        Button("取消") { store.cancelLogin() }
                    }
                    .buttonStyle(.link)
                }
                .frame(maxWidth: 480, alignment: .leading)
                .padding(16)
                .background(RoundedRectangle(cornerRadius: 12).fill(Theme.card))
            }
        }
    }
}

/// Fixed page header with the content scrolling below it.
struct PageScaffold<Trailing: View, Content: View>: View {
    var title: String
    var subtitle: String?
    @ViewBuilder var trailing: Trailing
    @ViewBuilder var content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            PageHeader(title: title, subtitle: subtitle) { trailing }
                .padding(.horizontal, 24)
                .padding(.top, 20)
                .padding(.bottom, 14)
            Divider().opacity(0.6)
            ScrollView {
                VStack(alignment: .leading, spacing: 18) { content }
                    .padding(24)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }
}

struct PageHeader<Trailing: View>: View {
    var title: String
    var subtitle: String?
    @ViewBuilder var trailing: Trailing
    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.largeTitle.weight(.bold))
                if let subtitle { Text(subtitle).foregroundStyle(.secondary) }
            }
            Spacer()
            trailing
        }
    }
}
