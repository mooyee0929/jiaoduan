import AppKit
import Foundation
import SwiftUI

@MainActor
final class AppState: ObservableObject {
    @Published var snapshot: OperatorSnapshot?
    @Published var daemonOnline = false
    @Published var statusNote = "Checking jiaoduand..."
    /// Errors stay with the window that caused them, so one window never shows another's.
    @Published var lastError: String?
    @Published var gateError: String?
    @Published var secretsError: String?
    @Published var secrets: [SecretItem] = []
    @Published var isBusy = false
    @Published var doctorReport: DoctorReport?
    @Published var doctorRawError: String?
    @Published var activeGateForDialog: GateItem?

    // What agents did, and what their tabs look like now.
    @Published var activity: [ActivityEntry] = []
    @Published var activityError: String?
    @Published var previews: [String: NSImage] = [:]
    @Published var previewErrors: [String: String] = [:]
    /// The tab the live view shows; nil means the newest.
    @Published var liveSurface: String?
    private var activitySeq: Int?
    private var previewViewers = 0
    private var previewTask: Task<Void, Never>?

    // First-run setup.
    @Published var cliPath: String? = DaemonClient.findCLI(named: "jiaoduan")
    @Published var clients: [ClientSetup]?
    @Published var setupError: String?
    @Published var showBrowserSetting: Bool?
    @Published var setupDone: Bool = UserDefaults.standard.bool(forKey: "setupDone") {
        didSet { UserDefaults.standard.set(setupDone, forKey: "setupDone") }
    }
    static let samplePrompt =
        "Use jiaoduan to open https://news.ycombinator.com and tell me the top three stories."

    private let client = DaemonClient()
    private var pollTask: Task<Void, Never>?
    private var seenGateIDs: Set<String> = []
    var onNewPendingGate: (() -> Void)?

    func startPolling() {
        guard pollTask == nil else { return }
        NotificationHelper.requestPermissionIfBundled()
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(for: .milliseconds(1200))
            }
        }
    }

    func stopPolling() {
        pollTask?.cancel()
        pollTask = nil
    }

    func refresh() async {
        do {
            let snap = try await Task.detached(priority: .utility) { [client] in
                try client.fetchSnapshot()
            }.value
            self.snapshot = snap
            self.daemonOnline = true
            self.statusNote = "Running · PID \(snap.pid) · policy: \(snap.policy)"
            await refreshActivity()

            let currentIDs = Set(snap.gates.map(\.id))
            let newGates = snap.gates.filter { !seenGateIDs.contains($0.id) }
            seenGateIDs = currentIDs
            if let firstNew = newGates.first {
                self.activeGateForDialog = firstNew
                NotificationHelper.notifyNewGate(firstNew)
                onNewPendingGate?()
            } else if let current = activeGateForDialog, !currentIDs.contains(current.id) {
                self.activeGateForDialog = snap.gates.first
            } else if activeGateForDialog == nil {
                self.activeGateForDialog = snap.gates.first
            }
        } catch {
            self.daemonOnline = false
            self.snapshot = nil
            self.seenGateIDs = []
            self.activeGateForDialog = nil
            self.statusNote = "Offline (starts on demand)"
            self.activitySeq = nil
            self.previews = [:]
        }
    }

    // MARK: Activity and previews

    private func refreshActivity() async {
        let since = activitySeq ?? 0
        do {
            let page = try await Task.detached(priority: .utility) { [client] in
                try client.fetchActivity(since: since)
            }.value
            if let known = activitySeq, page.seq < known {
                // A new daemon counts from zero again.
                activitySeq = nil
                activity = []
                return
            }
            activity = Array((activity + page.entries).suffix(200))
            activitySeq = page.seq
            activityError = nil
        } catch {
            activityError = error.localizedDescription
        }
    }

    /// Views showing tab previews call this on appear, and `endPreviews` on disappear.
    func beginPreviews() {
        previewViewers += 1
        guard previewTask == nil else { return }
        previewTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refreshPreviews()
                try? await Task.sleep(for: .milliseconds(2500))
            }
        }
    }

    func endPreviews() {
        previewViewers = max(0, previewViewers - 1)
        if previewViewers == 0 {
            previewTask?.cancel()
            previewTask = nil
            // Pictures are only for open views; a few decoded tabs would otherwise stay resident.
            previews = [:]
            previewErrors = [:]
        }
    }

    private func refreshPreviews() async {
        let tabs = (snapshot?.surfaces ?? []).filter { $0.kind == "web" }.map(\.id)
        for id in tabs {
            do {
                let data = try await Task.detached(priority: .utility) { [client] in
                    try client.fetchPreview(surface: id, width: 640)
                }.value
                if Task.isCancelled { return }
                if let image = NSImage(data: data) {
                    previews[id] = image
                    previewErrors[id] = nil
                }
            } catch {
                previewErrors[id] = error.localizedDescription
            }
        }
        for gone in Set(previews.keys).union(previewErrors.keys).subtracting(tabs) {
            previews[gone] = nil
            previewErrors[gone] = nil
        }
    }

    // MARK: Setup

    func recheckCLI() {
        cliPath = DaemonClient.findCLI(named: "jiaoduan")
    }

    /// The AI apps on this Mac and whether jiaoduan is set up in them; changes nothing.
    func loadClients() async {
        await runInit(arguments: ["init", "--dry-run", "--json"])
    }

    func connectClients() async {
        await runInit(arguments: ["init", "--json"])
    }

    private func runInit(arguments: [String]) async {
        guard let cli = cliPath else {
            setupError = DaemonClientError.cliNotFound.localizedDescription
            return
        }
        isBusy = true
        defer { isBusy = false }
        do {
            let out = try await runProcess(executable: cli, arguments: arguments)
            clients = try JSONDecoder().decode([ClientSetup].self, from: Data(out.utf8))
            setupError = nil
        } catch {
            setupError = error.localizedDescription
        }
    }

    func loadSettings() async {
        guard let cli = cliPath else { return }
        do {
            let out = try await runProcess(executable: cli, arguments: ["settings", "--json"])
            showBrowserSetting = try DaemonClient.decoder
                .decode(AppSettings.self, from: Data(out.utf8)).showBrowser
        } catch {
            setupError = error.localizedDescription
        }
    }

    func setShowBrowser(_ on: Bool) async {
        guard let cli = cliPath else {
            setupError = DaemonClientError.cliNotFound.localizedDescription
            return
        }
        do {
            let out = try await runProcess(
                executable: cli, arguments: ["settings", "show-browser", on ? "on" : "off", "--json"]
            )
            showBrowserSetting = try DaemonClient.decoder
                .decode(AppSettings.self, from: Data(out.utf8)).showBrowser
            setupError = nil
        } catch {
            setupError = error.localizedDescription
        }
    }

    /// The running daemon was started with the other choice; it applies after a restart.
    var browserSettingPending: Bool {
        guard daemonOnline, let wanted = showBrowserSetting,
              let running = snapshot?.browserVisible else { return false }
        return wanted != running
    }

    func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }

    func approveWithTouchID(_ gate: GateItem) async {
        isBusy = true
        defer { isBusy = false }
        do {
            // jiaoduand shows the macOS authentication sheet itself, whoever asks to approve.
            _ = try await Task.detached(priority: .userInitiated) { [client] in
                try client.approveGate(id: gate.id)
            }.value
            gateError = nil
            await refresh()
        } catch {
            gateError = error.localizedDescription
        }
    }

    func rejectGate(_ gate: GateItem) async {
        isBusy = true
        defer { isBusy = false }
        do {
            _ = try await Task.detached(priority: .userInitiated) { [client] in
                try client.rejectGate(id: gate.id)
            }.value
            gateError = nil
            await refresh()
        } catch {
            gateError = error.localizedDescription
        }
    }

    func startDaemon() async {
        isBusy = true
        defer { isBusy = false }
        guard let cli = DaemonClient.findCLI(named: "jiaoduan") else {
            lastError = DaemonClientError.cliNotFound.localizedDescription
            return
        }
        do {
            _ = try await runProcess(executable: cli, arguments: ["surfaces"])
            lastError = nil
            await refresh()
        } catch {
            lastError = error.localizedDescription
        }
    }

    func stopDaemon() async {
        isBusy = true
        defer { isBusy = false }
        do {
            _ = try await Task.detached(priority: .userInitiated) { [client] in
                try client.shutdown()
            }.value
            lastError = nil
            try? await Task.sleep(for: .milliseconds(300))
            await refresh()
        } catch {
            lastError = error.localizedDescription
        }
    }

    func openLogin(url: String) async {
        guard let cli = DaemonClient.findCLI(named: "jiaoduan") else {
            lastError = DaemonClientError.cliNotFound.localizedDescription
            return
        }
        let target = url.trimmingCharacters(in: .whitespacesAndNewlines)
        let finalURL = target.isEmpty ? "about:blank" : target
        // `jiaoduan login` returns when the person closes the browser window, or at once with
        // a reason (for example, open tabs that a restart would close).
        do {
            _ = try await runProcess(executable: cli, arguments: ["login", finalURL])
            lastError = nil
        } catch {
            lastError = "Sign in did not open: \(error.localizedDescription)"
        }
        await refresh()
    }

    func addSecret(name: String, origin: String, kind: String, value: String) async -> Bool {
        guard let cli = DaemonClient.findCLI(named: "jiaoduan") else {
            secretsError = DaemonClientError.cliNotFound.localizedDescription
            return false
        }
        isBusy = true
        defer { isBusy = false }
        do {
            _ = try await runProcess(
                executable: cli,
                arguments: ["secret", "add", name, "--origin", origin, "--kind", kind, "--stdin"],
                stdinText: value + "\n"
            )
            secretsError = nil
            await loadSecrets()
            return true
        } catch {
            secretsError = error.localizedDescription
            return false
        }
    }

    func removeSecret(name: String) async {
        guard let cli = DaemonClient.findCLI(named: "jiaoduan") else {
            secretsError = DaemonClientError.cliNotFound.localizedDescription
            return
        }
        isBusy = true
        defer { isBusy = false }
        do {
            _ = try await runProcess(executable: cli, arguments: ["secret", "remove", name])
            secretsError = nil
            await loadSecrets()
        } catch {
            secretsError = error.localizedDescription
        }
    }

    /// Reads the Keychain index through the CLI, so the list shows while the daemon is off.
    func loadSecrets() async {
        guard let cli = DaemonClient.findCLI(named: "jiaoduan") else {
            secretsError = DaemonClientError.cliNotFound.localizedDescription
            return
        }
        do {
            let out = try await runProcess(executable: cli, arguments: ["secret", "list", "--json"])
            secrets = try JSONDecoder().decode([SecretItem].self, from: Data(out.utf8))
        } catch {
            secretsError = error.localizedDescription
        }
    }

    func loadDoctor() async {
        guard let cli = DaemonClient.findCLI(named: "jiaoduan") else {
            doctorRawError = DaemonClientError.cliNotFound.localizedDescription
            return
        }
        do {
            let out = try await runProcess(executable: cli, arguments: ["doctor", "--json"])
            let data = Data(out.utf8)
            doctorReport = try JSONDecoder().decode(DoctorReport.self, from: data)
            doctorRawError = nil
        } catch {
            doctorRawError = error.localizedDescription
        }
    }

    private func runProcess(
        executable: String,
        arguments: [String],
        stdinText: String? = nil
    ) async throws -> String {
        try await Task.detached(priority: .userInitiated) {
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: executable)
            proc.arguments = arguments

            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe

            if let text = stdinText {
                let inPipe = Pipe()
                proc.standardInput = inPipe
                inPipe.fileHandleForWriting.write(Data(text.utf8))
                try? inPipe.fileHandleForWriting.close()
            }

            try proc.run()
            proc.waitUntilExit()

            let outData = outPipe.fileHandleForReading.readDataToEndOfFile()
            let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
            let outStr = String(data: outData, encoding: .utf8) ?? ""
            let errStr = String(data: errData, encoding: .utf8) ?? ""

            if proc.terminationStatus != 0 {
                let msg = errStr.trimmingCharacters(in: .whitespacesAndNewlines)
                throw DaemonClientError.commandFailed(msg.isEmpty ? "exit \(proc.terminationStatus)" : msg)
            }
            return outStr
        }.value
    }
}
