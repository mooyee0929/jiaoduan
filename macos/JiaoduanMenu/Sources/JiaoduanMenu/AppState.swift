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
        }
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
