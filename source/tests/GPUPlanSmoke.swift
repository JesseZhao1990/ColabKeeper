import AppKit

/// Exercises real Swift timers and the packaged Python protocol in an isolated demo home.
@main struct GPUPlanSmoke {
    static func wait(_ description: String, _ store: Store, until done: () -> Bool) {
        let limit = Date().addingTimeInterval(description == "real five-minute retry" ? 365 : 35)
        while !done() {
            if let failure = store.error { fatalError(failure.text) }
            precondition(Date() < limit, "timeout: \(description)")
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }
        print("PASS", description)
    }

    static func main() throws {
        let home = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: home, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: home) }
        Engine.shared.demo = true
        Engine.shared.homeOverride = home.path
        let store = Store()
        store.boot()
        wait("demo boot", store) { store.signedIn && store.planAction == nil }
        precondition(store.gpuPlan == nil)
        var choice = GPUSelection()
        precondition(choice.ids.isEmpty)
        choice.toggle("H100")
        choice.toggle("G4")
        choice.toggle("H100")
        choice.toggle("H100")
        choice.toggle("L4")
        precondition(choice.ids == ["G4", "H100", "L4"])
        precondition(!choice.ids.contains("T4"))
        store.planCommand("create", ["accel": "A100", "interval": 5, "duration": 60,
                                     "start_at": Date().timeIntervalSince1970 + 3])
        wait("timer submits first request", store) {
            store.gpuPlan?.attempts == 1 && store.planAction == nil
        }
        precondition(store.gpuPlan?.status == "waiting")
        precondition(store.planTimer?.isValid == true)
        store.planCommand("pause")
        wait("pause disarms timer", store) { store.gpuPlan?.status == "paused" && store.planTimer == nil }
        store.planCommand("resume")
        wait("resume preserves cooldown", store) {
            (store.planTimer?.fireDate.timeIntervalSinceNow ?? 0) > 240 && store.planAction == nil
        }
        if CommandLine.arguments.contains("--full-interval") {
            let firstAttempt = store.gpuPlan!.lastAt!
            store.refresh()
            wait("real five-minute retry", store) {
                store.gpuPlan?.status == "success" && store.runtimes.contains { $0.accelerator == "A100" }
            }
            let elapsed = store.gpuPlan!.lastAt! - firstAttempt
            precondition(elapsed >= 300 && store.gpuPlan?.attempts == 2 && store.planTimer == nil)
            print("Second attempt after", elapsed, "seconds")
            return
        }
        store.planTimer?.invalidate()
        // Advance just the demo deadline as if the app were relaunched after a sleep.
        let url = home.appendingPathComponent("gpu-plan.json")
        var plan = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as! JSON
        plan["next_at"] = Date().timeIntervalSince1970 - 1
        try JSONSerialization.data(withJSONObject: plan).write(to: url, options: .atomic)
        let afterRestart = Store()
        afterRestart.boot()
        wait("restart acquires once and refreshes runtimes", afterRestart) {
            afterRestart.gpuPlan?.status == "success" && afterRestart.runtimes.contains { $0.accelerator == "A100" }
        }
        precondition(afterRestart.gpuPlan?.attempts == 2 && afterRestart.planTimer == nil)
        afterRestart.planCommand("clear")
        wait("clear leaves runtime running", afterRestart) {
            afterRestart.gpuPlan == nil && afterRestart.runtimes.contains { $0.accelerator == "A100" }
        }
        afterRestart.stop(afterRestart.runtimes.first { $0.accelerator == "A100" }!.endpoint)
        wait("released previous demo runtime", afterRestart) {
            !afterRestart.runtimes.contains { $0.accelerator == "A100" } && !afterRestart.refreshing
        }
        afterRestart.planCommand("create", ["accels": choice.ids, "interval": 5, "duration": 60,
                                            "start_at": Date().timeIntervalSince1970 + 5])
        wait("multi-model plan reserves every candidate", afterRestart) {
            afterRestart.gpuPlan?.status == "waiting"
        }
        guard let plan = afterRestart.gpuPlan else { fatalError("missing plan") }
        precondition(plan.label == "G4 → H100 → L4" && plan.reserves("H100") && !plan.reserves("T4"))
        wait("first unavailable, second wins, no further timer", afterRestart) {
            afterRestart.gpuPlan?.status == "success" && afterRestart.runtimes.contains { $0.accelerator == "H100" }
        }
        let result = afterRestart.gpuPlan!
        precondition(result.accel == "H100" && result.attempts == 2 && result.rounds == 1)
        precondition(result.label == "H100" && !result.reserves("G4") && afterRestart.planTimer == nil)
    }
}
