import Foundation

typealias JSON = [String: Any]

struct EngineFailure: Error, Equatable {
    var code: String
    var message: String
    var hint: String = ""
    var text: String { hint.isEmpty ? message : "\(message) \(hint)" }
}

/// Reads a pipe on a background thread until EOF, in order.
private func drain(_ handle: FileHandle, onChunk: @escaping (Data) -> Void, onEOF: @escaping () -> Void) {
    DispatchQueue.global(qos: .userInitiated).async {
        while true {
            let data = handle.availableData
            if data.isEmpty { break }
            onChunk(data)
        }
        onEOF()
    }
}

/// One running engine command. The task keeps itself alive until the engine
/// has exited and its output is fully read; events and the result are
/// delivered on the main queue.
final class EngineTask {
    let process = Process()
    let command: String
    private let input = Pipe()
    private let output = Pipe()
    private let errors = Pipe()
    private let queue = DispatchQueue(label: "engine.parse")  // owns buffer / result / stderrTail
    private let finished = DispatchGroup()
    private var buffer = Data()
    private var stderrTail = Data()
    private var result: Result<Any?, EngineFailure>?
    fileprivate var onEvent: ((JSON) -> Void)?
    fileprivate var onDone: ((Result<Any?, EngineFailure>) -> Void)?
    private(set) var cancelled = false

    init(command: String) { self.command = command }

    fileprivate func start(executable: URL, arguments: [String], environment: [String: String], payload: JSON?, keepInput: Bool) {
        process.executableURL = executable
        process.arguments = arguments
        process.environment = environment
        process.standardInput = input
        process.standardOutput = output
        process.standardError = errors
        finished.enter()  // process exit
        process.terminationHandler = { proc in
            proc.terminationHandler = nil
            self.finished.leave()
        }
        do {
            try process.run()
        } catch {
            process.terminationHandler = nil
            let failure = EngineFailure(code: "launch", message: "无法启动后台引擎：\(error.localizedDescription)")
            DispatchQueue.main.async { self.deliver(.failure(failure)) }
            return
        }
        finished.enter()  // stdout EOF
        finished.enter()  // stderr EOF
        drain(output.fileHandleForReading, onChunk: { data in self.queue.async { self.consume(data) } }) {
            self.queue.async { self.finished.leave() }
        }
        drain(errors.fileHandleForReading, onChunk: { data in
            self.queue.async {
                self.stderrTail.append(data)
                if self.stderrTail.count > 8000 { self.stderrTail = self.stderrTail.suffix(8000) }
            }
        }) {
            self.queue.async { self.finished.leave() }
        }
        finished.notify(queue: queue) {
            self.consume(Data([0x0a]))
            let status = self.process.terminationStatus
            let outcome: Result<Any?, EngineFailure> =
                self.result
                ?? .failure(
                    self.cancelled
                        ? EngineFailure(code: "cancelled", message: "已取消。")
                        : EngineFailure(
                            code: "crashed",
                            message: "后台引擎意外退出（\(status)）。",
                            hint: String(decoding: self.stderrTail.suffix(600), as: UTF8.self)))
            DispatchQueue.main.async { self.deliver(outcome) }
        }
        if let payload, let data = try? JSONSerialization.data(withJSONObject: payload) {
            try? input.fileHandleForWriting.write(contentsOf: data)
        }
        if !keepInput { try? input.fileHandleForWriting.close() }
    }

    private func deliver(_ outcome: Result<Any?, EngineFailure>) {
        try? input.fileHandleForWriting.close()
        let done = onDone
        onDone = nil
        onEvent = nil
        done?(outcome)
    }

    private func consume(_ data: Data) {
        buffer.append(data)
        while let newline = buffer.firstIndex(of: 0x0a) {
            let line = buffer[buffer.startIndex..<newline]
            buffer.removeSubrange(buffer.startIndex...newline)
            guard !line.isEmpty,
                let object = try? JSONSerialization.jsonObject(with: Data(line)) as? JSON,
                let type = object["type"] as? String
            else { continue }
            if type == "done" {
                if object["ok"] as? Bool == true {
                    result = .success(object["data"] is NSNull ? nil : object["data"])
                } else {
                    let err = object["error"] as? JSON ?? [:]
                    result = .failure(
                        EngineFailure(
                            code: err["code"] as? String ?? "error",
                            message: err["message"] as? String ?? "操作失败。",
                            hint: err["hint"] as? String ?? ""))
                }
            } else {
                DispatchQueue.main.async { self.onEvent?(object) }
            }
        }
    }

    /// Send one line to the engine's stdin (used for the sign-in code).
    func send(line: String) {
        try? input.fileHandleForWriting.write(contentsOf: Data((line + "\n").utf8))
    }

    func cancel() {
        cancelled = true
        if process.isRunning { process.terminate() }
    }
}

final class Engine {
    static let shared = Engine()
    var demo = false
    var homeOverride: String?
    private var installer: Process?

    var support: URL {
        if let custom = ProcessInfo.processInfo.environment["COLABKEEPER_SUPPORT"] {
            return URL(fileURLWithPath: custom, isDirectory: true)
        }
        return FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("ColabKeeper", isDirectory: true)
    }
    var python: URL {
        if let custom = ProcessInfo.processInfo.environment["COLABKEEPER_PYTHON"] {
            return URL(fileURLWithPath: custom)
        }
        return support.appendingPathComponent("venv/bin/python3")
    }
    var resources: URL { Bundle.main.resourceURL ?? URL(fileURLWithPath: ".") }
    var script: URL { resources.appendingPathComponent("engine.pyz") }
    var ready: Bool { FileManager.default.isExecutableFile(atPath: python.path) }
    var dataFolder: URL { homeOverride.map { URL(fileURLWithPath: $0) } ?? support }

    private var environment: [String: String] {
        var env = ProcessInfo.processInfo.environment
        env["PYTHONIOENCODING"] = "utf-8"
        env["LANG"] = env["LANG"] ?? "zh_CN.UTF-8"
        if demo { env["COLABKEEPER_DEMO"] = "1" }
        if let homeOverride { env["COLABKEEPER_HOME"] = homeOverride }
        return env
    }

    @discardableResult
    func run(
        _ command: String,
        _ payload: JSON = [:],
        keepInput: Bool = false,
        onEvent: ((JSON) -> Void)? = nil,
        completion: @escaping (Result<Any?, EngineFailure>) -> Void
    ) -> EngineTask {
        let task = EngineTask(command: command)
        task.onEvent = onEvent
        task.onDone = completion
        task.start(
            executable: python,
            arguments: ["-I", script.path, command],
            environment: environment,
            payload: keepInput ? nil : payload,
            keepInput: keepInput)
        return task
    }

    /// Create the Python environment (venv + google-colab-cli) with the bundled script.
    func install(onLine: @escaping (String) -> Void, completion: @escaping (Bool) -> Void) {
        guard installer == nil else { return }
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/bash")
        proc.arguments = [resources.appendingPathComponent("setup-engine.sh").path]
        var env = ProcessInfo.processInfo.environment
        env["COLABKEEPER_VENV"] = support.appendingPathComponent("venv").path
        proc.environment = env
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = pipe
        let group = DispatchGroup()
        group.enter()
        proc.terminationHandler = { p in
            p.terminationHandler = nil
            group.leave()
        }
        do {
            try proc.run()
        } catch {
            proc.terminationHandler = nil
            onLine("无法运行安装脚本：\(error.localizedDescription)")
            completion(false)
            return
        }
        installer = proc
        group.enter()
        var pending = Data()
        drain(pipe.fileHandleForReading, onChunk: { data in
            pending.append(data)
            while let nl = pending.firstIndex(of: 0x0a) {
                let line = String(decoding: pending[pending.startIndex..<nl], as: UTF8.self)
                pending.removeSubrange(pending.startIndex...nl)
                DispatchQueue.main.async { onLine(line) }
            }
        }) {
            if !pending.isEmpty {
                let rest = String(decoding: pending, as: UTF8.self)
                DispatchQueue.main.async { onLine(rest) }
            }
            group.leave()
        }
        group.notify(queue: .main) {
            self.installer = nil
            completion(proc.terminationStatus == 0)
        }
    }
}
