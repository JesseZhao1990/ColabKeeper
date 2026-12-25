import AppKit
import SwiftUI
import UserNotifications

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate, NSWindowDelegate, UNUserNotificationCenterDelegate {
    let store = Store()
    var item: NSStatusItem!
    var window: NSWindow!
    var host: NSHostingView<AnyView>!

    func applicationDidFinishLaunching(_ notification: Notification) {
        signal(SIGPIPE, SIG_IGN)
        let args = CommandLine.arguments
        if args.contains("--install-test") {
            // Runs the first-run installer exactly as the setup button does.
            Engine.shared.install(onLine: { print("|", $0) }) { ok in
                print("install finished:", ok, "ready:", Engine.shared.ready)
                exit(ok && Engine.shared.ready ? 0 : 1)
            }
            return
        }
        let snapshotAt = args.firstIndex(of: "--snapshot")
        if args.contains("--demo") || (snapshotAt != nil && !args.contains("--real")) {
            Engine.shared.demo = true
            let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("ColabKeeper-demo", isDirectory: true)
            try? FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
            Engine.shared.homeOverride = tmp.path
        }
        store.snapshot = snapshotAt != nil
        makeWindow()
        if let i = snapshotAt {
            snapshot(args: Array(args[(i + 1)...]))
            return
        }
        makeMenus()
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu
        updateStatusItem()
        UNUserNotificationCenter.current().delegate = self
        store.onChange = { [weak self] in self?.updateStatusItem() }
        store.boot()
        NSWorkspace.shared.notificationCenter.addObserver(
            self, selector: #selector(didWake), name: NSWorkspace.didWakeNotification, object: nil)
        let firstRun = !UserDefaults.standard.bool(forKey: "launchedBefore")
        UserDefaults.standard.set(true, forKey: "launchedBefore")
        if !args.contains("--background") && (firstRun || !launchedAsLoginItem()) { show() }
    }

    @objc func didWake(_ notification: Notification) {
        if store.gpuPlan?.active == true { store.planCommand("status") }
    }

    func launchedAsLoginItem() -> Bool {
        guard let event = NSAppleEventManager.shared().currentAppleEvent else { return false }
        return event.eventID == kAEOpenApplication
            && event.paramDescriptor(forKeyword: keyAEPropData)?.enumCodeValue == keyAELaunchedAsLogInItem
    }

    // MARK: window

    func makeWindow() {
        host = NSHostingView(rootView: AnyView(MainView().environmentObject(store).background(Color(nsColor: .windowBackgroundColor))))
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1120, height: 760),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered, defer: false)
        window.title = "Colab 算力管家"
        window.titlebarAppearsTransparent = true
        window.isReleasedWhenClosed = false
        window.minSize = NSSize(width: 920, height: 620)
        window.contentView = host
        window.delegate = self
        window.setFrameAutosaveName("MainWindow")
        if window.frame.origin == .zero { window.center() }
    }

    @objc func show() {
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func windowWillClose(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        show()
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    // MARK: menus

    func makeMenus() {
        let main = NSMenu()
        let appMenu = NSMenu(title: "Colab 算力管家")
        appMenu.addItem(withTitle: "关于 Colab 算力管家", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "隐藏", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "退出 Colab 算力管家", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        main.addItem(withTitle: "Colab 算力管家", action: nil, keyEquivalent: "").submenu = appMenu
        let edit = NSMenu(title: "编辑")
        for (title, action, key) in [
            ("撤销", "undo:", "z"), ("重做", "redo:", "Z"), ("剪切", "cut:", "x"), ("复制", "copy:", "c"),
            ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a"),
        ] {
            edit.addItem(withTitle: title, action: Selector(action), keyEquivalent: key)
        }
        main.addItem(withTitle: "编辑", action: nil, keyEquivalent: "").submenu = edit
        let view = NSMenu(title: "显示")
        let refresh = view.addItem(withTitle: "刷新", action: #selector(refreshNow), keyEquivalent: "r")
        refresh.target = self
        main.addItem(withTitle: "显示", action: nil, keyEquivalent: "").submenu = view
        let win = NSMenu(title: "窗口")
        win.addItem(withTitle: "关闭", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        win.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        main.addItem(withTitle: "窗口", action: nil, keyEquivalent: "").submenu = win
        NSApp.mainMenu = main
    }

    func updateStatusItem() {
        guard let button = item?.button else { return }
        let tick = store.tick
        var symbol = "bolt.fill"
        if tick == nil || tick?.signedIn == false {
            symbol = "bolt.slash"
        } else if !(tick?.runtimes ?? []).isEmpty {
            symbol = "bolt.circle.fill"
        }
        if tick?.alerts?.contains(where: { $0.level == "critical" }) == true { symbol = "exclamationmark.triangle.fill" }
        let image = NSImage(systemSymbolName: symbol, accessibilityDescription: "Colab 算力管家")
        image?.isTemplate = true
        button.image = image
        button.imagePosition = .imageLeading
        button.title = tick?.ccu.map { " " + Fmt.units($0.balance) } ?? ""
        var tip = "Colab 算力管家"
        if let ccu = tick?.ccu { tip += "\n余额 \(Fmt.units(ccu.balance)) 单元" }
        if let next = tick?.forecast?.next { tip += "\n\(Fmt.units(next.units)) 单元\(Fmt.daysLeft(next.expiresAt))过期" }
        if let plan = store.gpuPlan, plan.active {
            tip += "\n定时申请 \(plan.label) · \(plan.nextDescription)"
        }
        button.toolTip = tip
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        func add(_ title: String, _ action: Selector?, _ key: String = "", object: Any? = nil, to target: NSMenu? = nil) -> NSMenuItem {
            let entry = (target ?? menu).addItem(withTitle: title, action: action, keyEquivalent: key)
            entry.target = action == nil ? nil : self
            entry.representedObject = object
            return entry
        }
        func info(_ title: String) {
            let entry = menu.addItem(withTitle: title, action: nil, keyEquivalent: "")
            entry.isEnabled = false
        }
        let tick = store.tick
        if store.setup != .ready {
            info("需要先安装运行环境")
        } else if tick == nil {
            info(store.error?.message ?? "正在读取…")
        } else if tick?.signedIn == false {
            info(tick?.signInProblem == nil ? "还没有登录谷歌账号" : "需要重新登录谷歌账号")
            _ = add("登录…", #selector(openSettings))
        } else if let tick, let ccu = tick.ccu {
            info("余额 \(Fmt.units(ccu.balance)) 单元" + (ccu.rate > 0 ? " · 消耗 \(Fmt.rate(ccu.rate))/小时" : ""))
            if let next = tick.forecast?.next {
                info("\(Fmt.units(next.units)) 单元\(Fmt.daysLeft(next.expiresAt))过期（\(Fmt.date(next.expiresAt))）")
            }
            for alert in (tick.alerts ?? []).prefix(3) where alert.kind != "expiry" {
                info("• " + alert.title)
            }
            menu.addItem(.separator())
            let runtimes = tick.runtimes ?? []
            info(runtimes.isEmpty ? "没有运行中的运行时" : "运行中（\(runtimes.count)）")
            for rt in runtimes {
                let entry = add("\(rt.name) — \(Fmt.duration(minutes: rt.minutes)) · 约 \(String(format: "%.2f", rt.estCost)) 单元", nil)
                let sub = NSMenu()
                _ = add("打开控制台", #selector(openConsole(_:)), object: rt.endpoint, to: sub)
                _ = add("文件", #selector(openFiles(_:)), object: rt.endpoint, to: sub)
                if rt.jobId == nil {
                    let pin = add("保持运行（不自动停止）", #selector(togglePin(_:)), object: rt.endpoint, to: sub)
                    pin.state = rt.pinned ? .on : .off
                    sub.addItem(.separator())
                    _ = add("停止", #selector(stopRuntime(_:)), object: rt.endpoint, to: sub)
                }
                entry.submenu = sub
            }
            let start = add("新建运行时", nil)
            let startMenu = NSMenu()
            startMenu.autoenablesItems = false
            for accel in tick.catalog {
                let rate = tick.estimates?.first { $0.id == accel.id }?.rate ?? accel.refRate
                let entry = add("\(accel.label)  ·  约 \(String(format: "%g", rate))/小时", #selector(startRuntime(_:)), object: accel.id, to: startMenu)
                entry.isEnabled = store.startingAccel == nil && store.gpuPlan?.reserves(accel.id) != true
            }
            start.submenu = startMenu
            if runtimes.filter({ $0.jobId == nil }).count > 1 { _ = add("停止全部运行时", #selector(stopAll)) }
        }
        if let plan = store.gpuPlan {
            menu.addItem(.separator())
            let text = store.planAction == "step" ? "正在申请" : plan.nextDescription
            _ = add("定时申请 \(plan.label) · \(text)", #selector(openPlan))
            if plan.active && store.planAction == nil {
                if store.signedIn || !plan.paused {
                    _ = add(plan.paused ? "继续定时申请" : "暂停定时申请", #selector(togglePlan))
                }
                _ = add("取消定时申请", #selector(cancelPlan))
            }
        } else if store.signedIn {
            _ = add("定时申请 GPU…", #selector(openPlan))
        }
        menu.addItem(.separator())
        _ = add("打开 Colab 算力管家…", #selector(show), "o")
        _ = add("立即刷新", #selector(refreshNow), "r")
        _ = add("在浏览器打开 Colab", #selector(openColab))
        menu.addItem(.separator())
        _ = add("退出", #selector(quit), "q")
    }

    @objc func openPlan() {
        store.editingPlan = store.gpuPlan == nil
        store.page = .runtimes
        show()
    }
    @objc func togglePlan() {
        guard let plan = store.gpuPlan, plan.active else { return }
        store.planCommand(plan.paused ? "resume" : "pause")
    }
    @objc func cancelPlan() { store.planCommand("cancel") }
    @objc func refreshNow() { store.refresh() }
    @objc func openSettings() {
        store.page = .settings
        show()
    }
    @objc func openColab() { NSWorkspace.shared.open(URL(string: "https://colab.research.google.com/")!) }
    @objc func openConsole(_ sender: NSMenuItem) {
        store.consoleEndpoint = sender.representedObject as? String
        store.page = .console
        show()
    }
    @objc func openFiles(_ sender: NSMenuItem) {
        store.filesEndpoint = sender.representedObject as? String
        store.filesPath = "content"
        store.page = .files
        store.list("content")
        show()
    }
    @objc func togglePin(_ sender: NSMenuItem) {
        guard let ep = sender.representedObject as? String else { return }
        store.pin(ep, sender.state != .on)
    }
    @objc func stopRuntime(_ sender: NSMenuItem) {
        guard let ep = sender.representedObject as? String else { return }
        store.stop(ep)
    }
    @objc func startRuntime(_ sender: NSMenuItem) {
        guard let accel = sender.representedObject as? String else { return }
        store.start(accel, highMem: false, name: "")
    }
    @objc func stopAll() { store.stopAll() }
    @objc func quit() { NSApp.terminate(nil) }

    // MARK: notifications

    func userNotificationCenter(
        _ center: UNUserNotificationCenter, willPresent notification: UNNotification,
        withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void
    ) {
        completionHandler([.banner, .sound])
    }

    func userNotificationCenter(
        _ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
        withCompletionHandler completionHandler: @escaping () -> Void
    ) {
        let page = response.notification.request.content.userInfo["page"] as? String
        DispatchQueue.main.async {
            self.store.page = Page(rawValue: page ?? "overview") ?? .overview
            self.show()
            completionHandler()
        }
    }

    // MARK: snapshot (renders the window offscreen with demo data, for docs and checks)

    func snapshot(args: [String]) {
        guard let out = args.first else { exit(64) }
        let page = args.count > 1 ? Page(rawValue: args[1]) ?? .overview : .overview
        store.page = page
        if Engine.shared.demo {
            store.editingPlan = args.contains("--plan-editor")
            if args.contains("--compact") { window.setContentSize(NSSize(width: 920, height: 620)) }
            if args.contains("--plan-status") {
                Engine.shared.run("gpu-plan", ["action": "status"]) { [weak self] result in
                    guard let self, case .success(let data) = result else { return }
                    self.store.gpuPlan = self.store.decode((data as? JSON)?["plan"], as: GPUPlan.self)
                }
            }
        }
        window.setFrameOrigin(NSPoint(x: -10000, y: -10000))
        window.orderBack(nil)
        store.boot()
        let deadline = Date().addingTimeInterval(25)
        var prepared = false
        func capture() {
            let loaded = store.tick != nil
            if !loaded && Date() < deadline {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.2, execute: capture)
                return
            }
            if page == .console && !prepared {
                prepared = true
                store.execute("import torch\nprint(torch.__version__, torch.cuda.is_available())\ntorch.cuda.get_device_name(0)")
                store.draft = "!nvidia-smi"
                DispatchQueue.main.asyncAfter(deadline: .now() + 2.0, execute: capture)
                return
            }
            if page == .files && !prepared {
                prepared = true
                store.list("content")
                DispatchQueue.main.asyncAfter(deadline: .now() + 2.0, execute: capture)
                return
            }
            if CommandLine.arguments.contains("--signing-in") && !prepared {
                prepared = true  // shows the sign-in steps; the engine decides what login does
                store.login()
                DispatchQueue.main.asyncAfter(deadline: .now() + 2.0, execute: capture)
                return
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.0) {
                self.host.layoutSubtreeIfNeeded()
                if ProcessInfo.processInfo.environment["COLABKEEPER_DUMP"] == "1" {
                    func dump(_ view: NSView, _ depth: Int) {
                        guard depth < 14 else { return }
                        let f = view.frame
                        print(String(repeating: "  ", count: depth) + "\(type(of: view)) \(Int(f.minX)),\(Int(f.minY)) \(Int(f.width))x\(Int(f.height)) hidden=\(view.isHidden) alpha=\(view.alphaValue) layer=\(view.layer.map { "\(type(of: $0)) op=\($0.opacity)" } ?? "-")")
                        for sub in view.subviews { dump(sub, depth + 1) }
                    }
                    dump(self.host, 0)
                }
                guard let rep = self.host.bitmapImageRepForCachingDisplay(in: self.host.bounds) else { exit(2) }
                self.host.cacheDisplay(in: self.host.bounds, to: rep)
                guard let png = rep.representation(using: .png, properties: [:]) else { exit(3) }
                do { try png.write(to: URL(fileURLWithPath: out)) } catch { exit(4) }
                print("snapshot", page.rawValue, loaded ? "loaded" : "timeout", self.store.error?.text ?? "")
                exit(loaded ? 0 : 5)
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5, execute: capture)
    }
}

@main struct ColabKeeperApp {
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.setActivationPolicy(.accessory)
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }
}
