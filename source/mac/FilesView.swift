import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct FilesView: View {
    @EnvironmentObject var store: Store
    @State private var selection = Set<FileItem.ID>()
    @State private var newFolder = ""
    @State private var askFolder = false
    @State private var confirmDelete: FileItem?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                Text("文件").font(.largeTitle.weight(.bold))
                Spacer()
                RuntimePicker(selection: $store.filesEndpoint)
                    .onChange(of: store.filesEndpoint) { _, _ in
                        store.filesPath = "content"
                        store.list("content")
                    }
            }
            if store.filesEndpoint == nil {
                EmptyState(icon: "folder", title: "没有运行中的运行时", message: "启动运行时后，可以在这里浏览、上传和下载运行时上的文件。")
            } else {
                toolbar
                table
                HStack {
                    if store.filesBusy { ProgressView().controlSize(.small) }
                    Text(store.filesStatus).font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Text("运行时停止后 /content 会被清空，重要结果记得下载。").font(.caption).foregroundStyle(.tertiary)
                }
            }
        }
        .padding(24)
        .onAppear { if store.listing.isEmpty { store.list() } }
        .alert("新建文件夹", isPresented: $askFolder) {
            TextField("名称", text: $newFolder)
            Button("创建") {
                store.makeFolder(newFolder)
                newFolder = ""
            }
            Button("取消", role: .cancel) {}
        }
        .confirmationDialog(
            "删除「\(confirmDelete?.name ?? "")」？", isPresented: Binding(get: { confirmDelete != nil }, set: { if !$0 { confirmDelete = nil } }),
            presenting: confirmDelete
        ) { item in
            Button("删除", role: .destructive) { store.delete(item) }
        } message: { _ in
            Text("只删除运行时上的这份，本机文件不受影响。")
        }
    }

    var toolbar: some View {
        HStack(spacing: 8) {
            Button {
                store.goUp()
            } label: {
                Image(systemName: "chevron.up")
            }
            .disabled(store.filesPath.isEmpty)
            .help("上一级")
            Text("/" + store.filesPath)
                .font(.system(.callout, design: .monospaced))
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .background(RoundedRectangle(cornerRadius: 6).fill(Color.primary.opacity(0.05)))
            Spacer()
            Button {
                store.list()
            } label: {
                Image(systemName: "arrow.clockwise")
            }
            .help("刷新")
            Button("新建文件夹") { askFolder = true }
            Button {
                let panel = NSOpenPanel()
                panel.allowsMultipleSelection = true
                panel.canChooseDirectories = false
                if panel.runModal() == .OK { store.upload(panel.urls) }
            } label: {
                Label("上传", systemImage: "arrow.up.doc")
            }
            Button {
                downloadSelected()
            } label: {
                Label("下载", systemImage: "arrow.down.doc")
            }
            .disabled(selectedFiles.isEmpty)
        }
        .disabled(store.filesBusy)
    }

    var selectedFiles: [FileItem] { store.listing.filter { selection.contains($0.id) && !$0.isDir } }

    var table: some View {
        Table(store.listing, selection: $selection) {
            TableColumn("名称") { item in
                Label(item.name, systemImage: item.isDir ? "folder.fill" : icon(for: item.name))
                    .foregroundStyle(item.isDir ? Theme.accent : Color.primary)
            }
            TableColumn("大小") { item in
                Text(item.isDir ? "—" : Fmt.bytes(item.size)).monospacedDigit().foregroundStyle(.secondary)
            }
            .width(90)
            TableColumn("修改时间") { item in
                Text(Fmt.modified(item.modified)).foregroundStyle(.secondary)
            }
            .width(130)
        }
        .contextMenu(forSelectionType: FileItem.ID.self) { ids in
            if let item = store.listing.first(where: { ids.contains($0.id) }) {
                if item.isDir {
                    Button("打开") { store.list(item.path) }
                } else {
                    Button("下载…") { download(item) }
                }
                Button("删除…", role: .destructive) { confirmDelete = item }
            }
        } primaryAction: { ids in
            guard let item = store.listing.first(where: { ids.contains($0.id) }) else { return }
            if item.isDir { store.list(item.path) } else { download(item) }
        }
        .onDrop(of: [.fileURL], isTargeted: nil) { providers in
            var urls: [URL] = []
            let group = DispatchGroup()
            for provider in providers {
                group.enter()
                _ = provider.loadObject(ofClass: URL.self) { url, _ in
                    DispatchQueue.main.async {
                        if let url { urls.append(url) }
                        group.leave()
                    }
                }
            }
            group.notify(queue: .main) { store.upload(urls) }
            return true
        }
    }

    func icon(for name: String) -> String {
        let ext = (name as NSString).pathExtension.lowercased()
        switch ext {
        case "py", "ipynb", "sh", "json", "yaml", "yml": return "doc.text"
        case "png", "jpg", "jpeg", "gif", "webp": return "photo"
        case "csv", "tsv", "parquet": return "tablecells"
        case "zip", "gz", "tar", "tgz": return "doc.zipper"
        case "pt", "pth", "bin", "safetensors", "ckpt", "gguf": return "shippingbox"
        default: return "doc"
        }
    }

    func download(_ item: FileItem) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = item.name
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        if panel.runModal() == .OK, let url = panel.url { store.download(item, to: url) }
    }

    func downloadSelected() {
        let files = selectedFiles
        if files.count == 1 { return download(files[0]) }
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.prompt = "下载到这里"
        guard panel.runModal() == .OK, let dir = panel.url else { return }
        for item in files { store.download(item, to: dir.appendingPathComponent(item.name)) }
    }
}
