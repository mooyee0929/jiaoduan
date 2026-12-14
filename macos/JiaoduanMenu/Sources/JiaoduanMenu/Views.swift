import AppKit
import SwiftUI

struct MenuPopoverView: View {
    @ObservedObject var state: AppState
    @Environment(\.openWindow) private var openWindow
    @State private var confirmingStop = false

    private var agentsAtWork: Bool {
        !(state.snapshot?.agents.isEmpty ?? true) || !(state.snapshot?.surfaces.isEmpty ?? true)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            headerSection
            if let err = state.lastError {
                Text(err)
                    .font(.caption)
                    .foregroundStyle(.red)
                    .padding(8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.red.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
            }
            gatesSection
            surfacesSection
            Divider()
            actionsFooter
        }
        .padding(14)
        .frame(width: 360)
    }

    private var headerSection: some View {
        HStack(spacing: 10) {
            Image(systemName: state.daemonOnline ? "shield.lefthalf.filled" : "shield.slash")
                .font(.title3)
                .foregroundStyle(state.daemonOnline ? Color.green : Color.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text("jiaoduan · 角端")
                    .font(.headline)
                Text(state.statusNote)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            Button(state.daemonOnline ? "Stop" : "Start") {
                if state.daemonOnline && agentsAtWork {
                    confirmingStop = true
                } else {
                    Task {
                        if state.daemonOnline {
                            await state.stopDaemon()
                        } else {
                            await state.startDaemon()
                        }
                    }
                }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(state.isBusy)
            .confirmationDialog(
                "Stop jiaoduand while agents are working?",
                isPresented: $confirmingStop
            ) {
                Button("Stop and close all tabs", role: .destructive) {
                    Task { await state.stopDaemon() }
                }
            } message: {
                Text("Open tabs close and connected agents lose their surfaces.")
            }
        }
    }

    @ViewBuilder
    private var gatesSection: some View {
        let gates = state.snapshot?.gates ?? []
        if !gates.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Label("Pending Commit Gates (\(gates.count))", systemImage: "exclamationmark.triangle.fill")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.orange)
                    Spacer()
                    Button("Review") {
                        state.activeGateForDialog = gates.first
                        openWindow(id: "gate-approval")
                        NSApp.activate(ignoringOtherApps: true)
                    }
                    .buttonStyle(.link)
                    .controlSize(.small)
                }

                if let err = state.gateError {
                    Text(err).font(.caption).foregroundStyle(.red)
                }

                ForEach(gates) { gate in
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text(gate.id)
                                .font(.caption.monospaced().bold())
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(Color.orange.opacity(0.18), in: Capsule())
                            Text("\(gate.agent) · \(gate.surface)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Text(gate.what)
                            .font(.callout.weight(.medium))
                            .lineLimit(2)
                        HStack(spacing: 8) {
                            Button {
                                Task { await state.approveWithTouchID(gate) }
                            } label: {
                                Label("Approve (Touch ID)", systemImage: "touchid")
                            }
                            .buttonStyle(.borderedProminent)
                            .tint(.green)
                            .controlSize(.small)
                            .disabled(state.isBusy)

                            Button("Reject", role: .destructive) {
                                Task { await state.rejectGate(gate) }
                            }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                            .disabled(state.isBusy)
                        }
                    }
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.orange.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
                    .overlay(
                        RoundedRectangle(cornerRadius: 8)
                            .stroke(Color.orange.opacity(0.35), lineWidth: 1)
                    )
                }
            }
        }
    }

    private var surfacesSection: some View {
        let surfaces = state.snapshot?.surfaces ?? []
        return VStack(alignment: .leading, spacing: 6) {
            Text("Active Tabs & Apps (\(surfaces.count))")
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)

            if surfaces.isEmpty {
                Text(state.daemonOnline ? "No browser tabs or apps claimed yet." : "Start the daemon or invoke an MCP tool to open surfaces.")
                    .font(.caption)
                    .foregroundStyle(.tertiary)
                    .padding(.vertical, 4)
            } else {
                ForEach(surfaces) { surface in
                    HStack(spacing: 8) {
                        Image(systemName: surface.kind == "mac" ? "macwindow" : "globe")
                            .foregroundStyle(surface.kind == "mac" ? .purple : .blue)
                        VStack(alignment: .leading, spacing: 1) {
                            HStack(spacing: 4) {
                                Text(surface.title.isEmpty ? surface.id : surface.title)
                                    .font(.caption.weight(.medium))
                                    .lineLimit(1)
                                if let owner = surface.owner {
                                    Text(owner)
                                        .font(.caption2.monospaced())
                                        .padding(.horizontal, 4)
                                        .background(Color.blue.opacity(0.12), in: Capsule())
                                }
                            }
                            Text(surface.location)
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                                .lineLimit(1)
                        }
                        Spacer()
                    }
                    .padding(.vertical, 2)
                }
            }
        }
    }

    private var actionsFooter: some View {
        HStack(spacing: 8) {
            Button("Sign In…") {
                openWindow(id: "login-window")
                NSApp.activate(ignoringOtherApps: true)
            }
            .controlSize(.small)

            Button("Secrets") {
                openWindow(id: "secrets-window")
                NSApp.activate(ignoringOtherApps: true)
            }
            .controlSize(.small)

            Button("Doctor") {
                Task { await state.loadDoctor() }
                openWindow(id: "doctor-window")
                NSApp.activate(ignoringOtherApps: true)
            }
            .controlSize(.small)

            Spacer()

            Button("Quit") {
                NSApplication.shared.terminate(nil)
            }
            .controlSize(.small)
        }
    }
}

struct GateApprovalWindow: View {
    @ObservedObject var state: AppState
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            let pending = state.snapshot?.gates ?? []
            if let gate = state.activeGateForDialog ?? pending.first {
                HStack(spacing: 10) {
                    Image(systemName: "hand.raised.fill")
                        .font(.title2)
                        .foregroundStyle(.orange)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Commit Gate Approval Required")
                            .font(.headline)
                        Text("An AI agent paused before an irreversible action.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }

                Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
                    GridRow {
                        Text("Gate ID").foregroundStyle(.secondary)
                        Text(gate.id).font(.body.monospaced().bold())
                    }
                    GridRow {
                        Text("Agent").foregroundStyle(.secondary)
                        Text(gate.agent).font(.body.monospaced())
                    }
                    GridRow {
                        Text("Surface").foregroundStyle(.secondary)
                        Text(gate.surface).font(.body.monospaced())
                    }
                    GridRow {
                        Text("Target").foregroundStyle(.secondary)
                        Text(gate.what).font(.body.weight(.semibold))
                    }
                }
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(Color.secondary.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))

                if let err = state.gateError {
                    Text(err).font(.caption).foregroundStyle(.red)
                }

                HStack {
                    Button("Reject", role: .destructive) {
                        Task { await state.rejectGate(gate) }
                    }
                    .disabled(state.isBusy)

                    Spacer()

                    Button {
                        Task { await state.approveWithTouchID(gate) }
                    } label: {
                        Label("Approve with Touch ID", systemImage: "touchid")
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(.green)
                    .keyboardShortcut(.defaultAction)
                    .disabled(state.isBusy)
                }
            } else {
                Text("No pending commit gates.")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                HStack {
                    Spacer()
                    Button("Close") { dismiss() }
                }
            }
        }
        .padding(18)
        .frame(width: 420)
    }
}

struct LoginWindow: View {
    @ObservedObject var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var url = "https://"

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Sign In to Dedicated Chrome Profile")
                .font(.headline)
            Text("Opens a visible Chrome window sharing the agent profile so you can log in manually (including 2FA or CAPTCHA) and close the window when done.")
                .font(.caption)
                .foregroundStyle(.secondary)
            TextField("https://example.com/login", text: $url)
                .textFieldStyle(.roundedBorder)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }
                Button("Open Browser Window") {
                    let target = url
                    dismiss()
                    Task { await state.openLogin(url: target) }
                }
                .buttonStyle(.borderedProminent)
            }
        }
        .padding(18)
        .frame(width: 420)
    }
}

struct SecretsWindow: View {
    @ObservedObject var state: AppState
    @State private var name = ""
    @State private var origin = "https://"
    @State private var kind = "text"
    @State private var secretValue = ""
    @State private var pendingRemoval: SecretItem?
    private let minimumLength = 4

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Origin-Bound Secrets Vault ({{secret:NAME}})")
                .font(.headline)
            Text("Passwords & TOTP seeds stay in macOS Keychain, resolve only on matching origins, and are masked from AI output.")
                .font(.caption)
                .foregroundStyle(.secondary)

            let secrets = state.secrets
            if secrets.isEmpty {
                Text("No secrets stored yet.")
                    .font(.caption)
                    .foregroundStyle(.tertiary)
            } else {
                List(secrets) { item in
                    HStack {
                        VStack(alignment: .leading) {
                            Text(item.name).font(.body.monospaced().bold())
                            Text("\(item.kind) · \(item.origins.joined(separator: ", "))")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        Button("Remove", role: .destructive) {
                            pendingRemoval = item
                        }
                        .controlSize(.small)
                    }
                }
                .frame(height: 150)
            }

            Divider()
            Text("Add Secret or TOTP Seed").font(.subheadline.weight(.semibold))
            HStack {
                TextField("name (e.g. github_pass)", text: $name)
                Picker("", selection: $kind) {
                    Text("Password").tag("text")
                    Text("TOTP 2FA").tag("totp")
                }
                .frame(width: 110)
            }
            TextField("origin (e.g. https://github.com)", text: $origin)
            SecureField(kind == "totp" ? "Base32 TOTP seed" : "Secret value", text: $secretValue)
            if !secretValue.isEmpty && secretValue.count < minimumLength {
                Text("A secret needs at least \(minimumLength) characters.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            HStack {
                if let err = state.secretsError {
                    Text(err).font(.caption).foregroundStyle(.red)
                }
                Spacer()
                Button("Save Secret") {
                    Task {
                        let ok = await state.addSecret(
                            name: name,
                            origin: origin,
                            kind: kind,
                            value: secretValue
                        )
                        if ok {
                            name = ""
                            secretValue = ""
                        }
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(name.isEmpty || origin.isEmpty || secretValue.count < minimumLength || state.isBusy)
            }
        }
        .padding(18)
        .frame(width: 460)
        .task { await state.loadSecrets() }
        .confirmationDialog(
            "Remove \(pendingRemoval?.name ?? "this secret")?",
            isPresented: Binding(
                get: { pendingRemoval != nil },
                set: { if !$0 { pendingRemoval = nil } }
            ),
            presenting: pendingRemoval
        ) { item in
            Button("Remove from Keychain", role: .destructive) {
                Task { await state.removeSecret(name: item.name) }
            }
        } message: { item in
            Text("Agents can no longer use {{secret:\(item.name)}} on \(item.origins.joined(separator: ", ")).")
        }
    }
}

struct DoctorWindow: View {
    @ObservedObject var state: AppState

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("jiaoduan Environment Check")
                    .font(.headline)
                Spacer()
                Button("Re-run") {
                    Task { await state.loadDoctor() }
                }
            }
            if let err = state.doctorRawError {
                Text(err).foregroundStyle(.red).font(.caption)
            }
            if let report = state.doctorReport {
                List(report.checks) { check in
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: iconName(for: check.status))
                            .foregroundStyle(color(for: check.status))
                        VStack(alignment: .leading, spacing: 2) {
                            Text(check.name).font(.callout.monospaced().bold())
                            Text(check.detail).font(.caption)
                            if !check.hint.isEmpty {
                                Text("→ \(check.hint)")
                                    .font(.caption)
                                    .foregroundStyle(.orange)
                            }
                        }
                    }
                }
                .frame(height: 260)
            } else {
                ProgressView("Running checks...")
                    .task { await state.loadDoctor() }
            }
        }
        .padding(18)
        .frame(width: 480)
    }

    private func iconName(for status: String) -> String {
        switch status {
        case "ok": return "checkmark.circle.fill"
        case "warn": return "exclamationmark.triangle.fill"
        default: return "xmark.circle.fill"
        }
    }

    private func color(for status: String) -> Color {
        switch status {
        case "ok": return .green
        case "warn": return .orange
        default: return .red
        }
    }
}
