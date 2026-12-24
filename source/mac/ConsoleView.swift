import AppKit
import SwiftUI

/// Plain-text code editor without smart quotes or auto-correct (they break Python).
struct CodeEditor: NSViewRepresentable {
    @Binding var text: String
    var onRun: () -> Void

    final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: CodeEditor
        init(_ parent: CodeEditor) { self.parent = parent }
        func textDidChange(_ notification: Notification) {
            guard let view = notification.object as? NSTextView else { return }
            parent.text = view.string
        }
        func textView(_ textView: NSTextView, doCommandBy selector: Selector) -> Bool {
            if selector == #selector(NSResponder.insertTab(_:)) {
                textView.insertText("    ", replacementRange: textView.selectedRange())
                return true
            }
            return false
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSTextView.scrollableTextView()
        let view = scroll.documentView as! NSTextView
        view.delegate = context.coordinator
        view.font = .monospacedSystemFont(ofSize: 13, weight: .regular)
        view.isRichText = false
        view.allowsUndo = true
        view.isAutomaticQuoteSubstitutionEnabled = false
        view.isAutomaticDashSubstitutionEnabled = false
        view.isAutomaticTextReplacementEnabled = false
        view.isAutomaticSpellingCorrectionEnabled = false
        view.isContinuousSpellCheckingEnabled = false
        view.isAutomaticLinkDetectionEnabled = false
        view.textContainerInset = NSSize(width: 6, height: 8)
        view.string = text
        scroll.borderType = .noBorder
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        context.coordinator.parent = self
        guard let view = scroll.documentView as? NSTextView else { return }
        if view.string != text { view.string = text }
    }
}

struct OutputView: View {
    var piece: OutputPiece
    var body: some View {
        switch piece {
        case .text(_, let text, let isError):
            Text(text)
                .font(.system(size: 12, design: .monospaced))
                .foregroundStyle(isError ? Color.red : Color.primary)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
        case .image(_, let data):
            if let image = NSImage(data: data) {
                Image(nsImage: image)
                    .resizable()
                    .scaledToFit()
                    .frame(maxWidth: min(image.size.width, 640), alignment: .leading)
            }
        case .notice(_, let text):
            Label(text, systemImage: "info.circle").font(.caption).foregroundStyle(.secondary)
        }
    }
}

struct CellView: View {
    @ObservedObject var cell: Cell
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .top, spacing: 8) {
                Text(cell.count.map { "[\($0)]" } ?? "[ ]")
                    .font(.system(size: 12, design: .monospaced))
                    .foregroundStyle(.secondary)
                    .frame(width: 40, alignment: .trailing)
                Text(cell.code)
                    .font(.system(size: 12, design: .monospaced))
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(8)
                    .background(RoundedRectangle(cornerRadius: 6).fill(Color.primary.opacity(0.05)))
                stateIcon
            }
            if !cell.outputs.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(cell.outputs) { OutputView(piece: $0) }
                }
                .padding(.leading, 48)
            }
        }
    }

    @ViewBuilder var stateIcon: some View {
        switch cell.state {
        case "running": ProgressView().controlSize(.small)
        case "ok": Image(systemName: "checkmark.circle").foregroundStyle(.green)
        default: Image(systemName: "xmark.circle").foregroundStyle(.red)
        }
    }
}

struct ConsoleView: View {
    @EnvironmentObject var store: Store

    let snippets: [(String, String)] = [
        ("查看 GPU", "!nvidia-smi"),
        ("磁盘和内存", "!df -h /content && free -h"),
        ("PyTorch 环境", "import torch\nprint(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else '')"),
        ("JAX / TPU 设备", "import jax\nprint(jax.devices())"),
        ("安装 Python 包", "%pip install -q transformers datasets accelerate"),
        ("列出 /content", "!ls -la /content"),
    ]

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Text("控制台").font(.largeTitle.weight(.bold))
                Spacer()
                RuntimePicker(selection: $store.consoleEndpoint)
                Menu("常用代码") {
                    ForEach(snippets, id: \.0) { item in
                        Button(item.0) { store.draft = item.1 }
                    }
                }
                .frame(width: 110)
                Button("重启内核") { store.restartKernel() }.disabled(store.consoleEndpoint == nil || store.execTask != nil)
                Button("清空") { store.clearConsole() }
            }
            .padding(.horizontal, 24)
            .padding(.top, 24)
            .padding(.bottom, 12)

            if store.consoleEndpoint == nil {
                EmptyState(
                    icon: "terminal", title: "先启动一台运行时",
                    message: "控制台在 Colab 运行时上执行代码，变量会保留到下一次运行，用法和笔记本一样。以 ! 开头可以运行 shell 命令。")
                HStack {
                    Button("启动 T4") { store.start("T4", highMem: false, name: "", openConsole: true) }
                        .buttonStyle(.borderedProminent)
                        .disabled(store.startingAccel != nil)
                    if store.startingAccel != nil { ProgressView().controlSize(.small); Text(store.startProgress) }
                }
                .padding(.bottom, 60)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 16) {
                            if store.consoleCells.isEmpty {
                                Text("在下面输入代码，⌘↩ 运行。")
                                    .foregroundStyle(.secondary).padding(.top, 20)
                            }
                            ForEach(store.consoleCells) { cell in
                                CellView(cell: cell).id(cell.id)
                            }
                        }
                        .padding(.horizontal, 24)
                        .padding(.bottom, 12)
                    }
                    .onChange(of: store.consoleCells.count) { _, _ in
                        if let last = store.consoleCells.last { withAnimation { proxy.scrollTo(last.id, anchor: .bottom) } }
                    }
                }
                Divider()
                editor
            }
        }
    }

    var editor: some View {
        VStack(alignment: .leading, spacing: 8) {
            CodeEditor(text: $store.draft) { run() }
                .frame(minHeight: 90, maxHeight: 200)
                .background(RoundedRectangle(cornerRadius: 8).fill(Color(nsColor: .textBackgroundColor)))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.line))
            HStack {
                Text("⌘↩ 运行 · Tab 缩进 4 空格 · 变量在内核里保留").font(.caption).foregroundStyle(.secondary)
                Spacer()
                if store.execTask != nil {
                    Button {
                        store.interrupt()
                    } label: {
                        Label("中断", systemImage: "stop.fill")
                    }
                }
                Button {
                    run()
                } label: {
                    Label("运行", systemImage: "play.fill")
                }
                .buttonStyle(.borderedProminent)
                .keyboardShortcut(.return, modifiers: .command)
                .disabled(store.execTask != nil)
            }
        }
        .padding(.horizontal, 24)
        .padding(.vertical, 12)
    }

    func run() {
        let code = store.draft
        store.execute(code)
        if store.execTask != nil { store.draft = "" }
    }
}
