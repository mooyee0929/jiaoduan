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
        VStack(alignment: .leading, spacing: 14) {
            headerSection
            if !state.setupDone || state.cliPath == nil {
                setupBanner
            }
            if let err = state.lastError {
                ErrorBanner(message: err)
            }
            gatesSection
            surfacesSection
            activitySection
            actionsFooter
        }
        .padding(12)
        .frame(width: 360)
        .onAppear { state.beginPreviews() }
        .onDisappear { state.endPreviews() }
    }

    private func open(_ id: String) {
        openWindow(id: id)
        NSApp.activate(ignoringOtherApps: true)
    }

    private var setupBanner: some View {
        Button {
            open("setup")
        } label: {
            HStack(spacing: 10) {
                Image(systemName: "sparkles")
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(Theme.gold)
                VStack(alignment: .leading, spacing: 1) {
                    Text(state.cliPath == nil ? "Install jiaoduan to begin" : "Finish setting up")
                        .font(.callout.weight(.semibold))
                    Text("A few steps, once: connect your AI apps and try it.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Image(systemName: "chevron.right")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(Theme.gold)
            }
            .padding(10)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .card(fill: Theme.goldSoft, line: Theme.goldLine)
    }

    @ViewBuilder
    private var activitySection: some View {
        let recent = Array(state.activity.suffix(4).reversed())
        if !recent.isEmpty {
            VStack(alignment: .leading, spacing: 7) {
                HStack {
                    SectionTitle(text: "Latest steps")
                    Spacer()
                    Button("All") {
                        state.liveSurface = nil
                        open("live")
                    }
                    .buttonStyle(.link)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(Theme.jade)
                }
                VStack(spacing: 0) {
                    ForEach(Array(recent.enumerated()), id: \.element.id) { index, entry in
                        if index > 0 { Divider().padding(.leading, 34) }
                        ActivityRow(entry: entry)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 6)
                    }
                }
                .card()
            }
        }
    }

    private var headerSection: some View {
        HStack(spacing: 11) {
            BrandSeal(size: 38)
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text("角端")
                        .font(.system(size: 16, weight: .bold, design: .serif))
                    Text("jiaoduan")
                        .font(.caption.weight(.medium))
                        .foregroundStyle(Theme.cream.opacity(0.7))
                }
                .foregroundStyle(Theme.cream)
                HStack(spacing: 5) {
                    Circle()
                        .fill(state.daemonOnline ? Theme.goldBright : Theme.cream.opacity(0.35))
                        .frame(width: 6, height: 6)
                    Text(state.statusNote)
                        .font(.caption2)
                        .foregroundStyle(Theme.cream.opacity(0.85))
                        .lineLimit(1)
                }
            }
            Spacer(minLength: 6)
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
            .buttonStyle(QuietButtonStyle(tint: Theme.goldBright, compact: true))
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
        .padding(12)
        .background(
            LinearGradient(
                colors: [Theme.headerTop, Theme.headerBottom],
                startPoint: .topLeading, endPoint: .bottomTrailing
            ),
            in: RoundedRectangle(cornerRadius: 12, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(Theme.goldBright.opacity(0.35), lineWidth: 1)
        )
    }

    @ViewBuilder
    private var gatesSection: some View {
        let gates = state.snapshot?.gates ?? []
        if !gates.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    SectionTitle(text: "Waiting for you", count: gates.count, tint: Theme.gold)
                    Spacer()
                    Button("Review") {
                        state.activeGateForDialog = gates.first
                        openWindow(id: "gate-approval")
                        NSApp.activate(ignoringOtherApps: true)
                    }
                    .buttonStyle(.link)
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(Theme.gold)
                }

                if let err = state.gateError {
                    ErrorBanner(message: err)
                }

                ForEach(gates) { gate in
                    HStack(spacing: 0) {
                        Rectangle()
                            .fill(Theme.gold)
                            .frame(width: 3)
                        VStack(alignment: .leading, spacing: 7) {
                            HStack(spacing: 6) {
                                Image(systemName: "hand.raised.fill")
                                    .font(.caption)
                                    .foregroundStyle(Theme.gold)
                                Text(gate.id)
                                    .font(.caption.monospaced().bold())
                                    .foregroundStyle(Theme.gold)
                                Text("\(gate.agent) · \(gate.surface)")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                            }
                            Text(gate.what)
                                .font(.callout.weight(.semibold))
                                .lineLimit(2)
                            HStack(spacing: 8) {
                                Button {
                                    Task { await state.approveWithTouchID(gate) }
                                } label: {
                                    Label("Approve", systemImage: "touchid")
                                }
                                .buttonStyle(PrimaryButtonStyle(compact: true))
                                .disabled(state.isBusy)

                                Button("Reject") {
                                    Task { await state.rejectGate(gate) }
                                }
                                .buttonStyle(QuietButtonStyle(tint: Theme.danger, compact: true))
                                .disabled(state.isBusy)
                            }
                        }
                        .padding(10)
                        Spacer(minLength: 0)
                    }
                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                    .card(fill: Theme.goldSoft, line: Theme.goldLine)
                }
            }
        }
    }

    private var surfacesSection: some View {
        let surfaces = state.snapshot?.surfaces ?? []
        return VStack(alignment: .leading, spacing: 7) {
            SectionTitle(text: "Tabs & apps", count: surfaces.count)

            if surfaces.isEmpty {
                HStack(spacing: 8) {
                    Image(systemName: state.daemonOnline ? "leaf" : "moon.zzz")
                        .foregroundStyle(Theme.jade.opacity(0.7))
                    Text(state.daemonOnline
                         ? "No tabs or apps in use yet."
                         : "Resting. It wakes on the first tool call, or press Start.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .padding(10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .card(fill: Theme.jadeSoft.opacity(0.5), line: Theme.jadeLine.opacity(0.6))
            } else {
                VStack(spacing: 0) {
                    ForEach(Array(surfaces.enumerated()), id: \.element.id) { index, surface in
                        if index > 0 { Divider().padding(.leading, 82) }
                        Button {
                            state.liveSurface = surface.id
                            open("live")
                        } label: {
                            HStack(spacing: 10) {
                                if surface.kind == "web" {
                                    TabPreview(
                                        image: state.previews[surface.id], note: nil, corner: 5
                                    )
                                    .frame(width: 64, height: 40)
                                } else {
                                    ZStack {
                                        RoundedRectangle(cornerRadius: 5, style: .continuous)
                                            .fill(Theme.jadeSoft)
                                        Image(systemName: "macwindow")
                                            .font(.system(size: 13, weight: .semibold))
                                            .foregroundStyle(Theme.jade)
                                    }
                                    .frame(width: 64, height: 40)
                                }
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(surface.title.isEmpty ? surface.id : surface.title)
                                        .font(.caption.weight(.medium))
                                        .lineLimit(1)
                                    Text(surface.location)
                                        .font(.caption2)
                                        .foregroundStyle(.secondary)
                                        .lineLimit(1)
                                }
                                Spacer(minLength: 4)
                                if let owner = surface.owner {
                                    Text(owner)
                                        .font(.caption2.monospaced().weight(.medium))
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 1)
                                        .foregroundStyle(Theme.jade)
                                        .background(Theme.jadeSoft, in: Capsule())
                                }
                            }
                            .padding(.horizontal, 8)
                            .padding(.vertical, 6)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                    }
                }
                .card()
            }
        }
    }

    private var actionsFooter: some View {
        VStack(spacing: 10) {
            HStack(spacing: 8) {
                Button {
                    state.liveSurface = nil
                    open("live")
                } label: {
                    Tile(symbol: "eye", title: "Watch")
                }
                Button {
                    open("login-window")
                } label: {
                    Tile(symbol: "person.badge.key", title: "Sign In")
                }
                Button {
                    open("secrets-window")
                } label: {
                    Tile(symbol: "key.horizontal", title: "Secrets")
                }
                Button {
                    Task { await state.loadDoctor() }
                    open("doctor-window")
                } label: {
                    Tile(symbol: "stethoscope", title: "Check")
                }
            }
            .buttonStyle(TileButtonStyle())

            HStack {
                Text(state.snapshot.map { "v\($0.version)" } ?? "")
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(.tertiary)
                Button("Setup guide") { open("setup") }
                    .buttonStyle(.link)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Spacer()
                Button("Quit JiaoduanMenu") {
                    NSApplication.shared.terminate(nil)
                }
                .buttonStyle(.link)
                .font(.caption)
                .foregroundStyle(.secondary)
            }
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
                WindowHeader(
                    symbol: "hand.raised.fill",
                    title: "An agent is waiting for you",
                    subtitle: "It paused before an action that cannot be undone.",
                    accent: Theme.gold
                )

                VStack(alignment: .leading, spacing: 10) {
                    Text(gate.what)
                        .font(.title3.weight(.semibold))
                        .fixedSize(horizontal: false, vertical: true)
                    Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 5) {
                        GridRow {
                            Text("Agent").foregroundStyle(.secondary)
                            Text(gate.agent).font(.callout.monospaced())
                        }
                        GridRow {
                            Text("Where").foregroundStyle(.secondary)
                            Text(gate.surface).font(.callout.monospaced())
                        }
                        GridRow {
                            Text("Gate").foregroundStyle(.secondary)
                            Text(gate.id).font(.callout.monospaced().bold()).foregroundStyle(Theme.gold)
                        }
                    }
                    .font(.callout)
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .card(fill: Theme.goldSoft, line: Theme.goldLine)

                if let err = state.gateError {
                    ErrorBanner(message: err)
                }

                HStack(spacing: 10) {
                    Button("Reject") {
                        Task { await state.rejectGate(gate) }
                    }
                    .buttonStyle(QuietButtonStyle(tint: Theme.danger))
                    .disabled(state.isBusy)

                    Spacer()

                    Text("Touch ID or your password")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Button {
                        Task { await state.approveWithTouchID(gate) }
                    } label: {
                        Label("Approve", systemImage: "touchid")
                    }
                    .buttonStyle(PrimaryButtonStyle())
                    .keyboardShortcut(.defaultAction)
                    .disabled(state.isBusy)
                }
            } else {
                WindowHeader(
                    symbol: "checkmark.seal.fill",
                    title: "Nothing is waiting",
                    subtitle: "Agents will appear here when they need your approval."
                )
                HStack {
                    Spacer()
                    Button("Close") { dismiss() }
                        .buttonStyle(QuietButtonStyle())
                }
            }
        }
        .padding(20)
        .frame(width: 440)
    }
}

struct LoginWindow: View {
    @ObservedObject var state: AppState
    @Environment(\.dismiss) private var dismiss
    @State private var url = "https://"

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            WindowHeader(
                symbol: "person.badge.key.fill",
                title: "Sign in to a website",
                subtitle: "Log in yourself, 2FA and CAPTCHA included, in the Chrome profile agents use. Close the window when you are done."
            )
            TextField("https://example.com/login", text: $url)
                .textFieldStyle(.roundedBorder)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }
                    .buttonStyle(QuietButtonStyle())
                Button("Open Chrome") {
                    let target = url
                    dismiss()
                    Task { await state.openLogin(url: target) }
                }
                .buttonStyle(PrimaryButtonStyle())
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding(20)
        .frame(width: 440)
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
        VStack(alignment: .leading, spacing: 14) {
            WindowHeader(
                symbol: "key.horizontal.fill",
                title: "Secrets",
                subtitle: "Kept in your Keychain, filled in only on their own site, never shown to the agent. Agents write {{secret:NAME}}.",
                accent: Theme.gold
            )

            let secrets = state.secrets
            if secrets.isEmpty {
                HStack(spacing: 8) {
                    Image(systemName: "lock.shield")
                        .foregroundStyle(Theme.jade.opacity(0.7))
                    Text("No secrets yet. Add a password or a 2FA seed below.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .card(fill: Theme.jadeSoft.opacity(0.5), line: Theme.jadeLine.opacity(0.6))
            } else {
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(Array(secrets.enumerated()), id: \.element.id) { index, item in
                            if index > 0 { Divider().padding(.leading, 44) }
                            HStack(spacing: 10) {
                                ZStack {
                                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                                        .fill(item.kind == "totp" ? Theme.goldSoft : Theme.jadeSoft)
                                    Image(systemName: item.kind == "totp" ? "clock.badge.checkmark" : "key.fill")
                                        .font(.system(size: 12, weight: .semibold))
                                        .foregroundStyle(item.kind == "totp" ? Theme.gold : Theme.jade)
                                }
                                .frame(width: 26, height: 26)
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(item.name).font(.callout.monospaced().weight(.semibold))
                                    Text(item.origins.joined(separator: ", "))
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                        .lineLimit(1)
                                }
                                Spacer()
                                Text(item.kind == "totp" ? "2FA" : "password")
                                    .font(.caption2.weight(.medium))
                                    .foregroundStyle(.secondary)
                                Button {
                                    pendingRemoval = item
                                } label: {
                                    Image(systemName: "trash")
                                }
                                .buttonStyle(.borderless)
                                .foregroundStyle(Theme.danger)
                                .help("Remove \(item.name)")
                            }
                            .padding(.horizontal, 10)
                            .padding(.vertical, 7)
                        }
                    }
                }
                .frame(maxHeight: 170)
                .card()
            }

            SectionTitle(text: "Add a secret", tint: Theme.jade)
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

            if let err = state.secretsError {
                ErrorBanner(message: err)
            }
            HStack {
                Spacer()
                Button("Save to Keychain") {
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
                .buttonStyle(PrimaryButtonStyle())
                .disabled(name.isEmpty || origin.isEmpty || secretValue.count < minimumLength || state.isBusy)
            }
        }
        .textFieldStyle(.roundedBorder)
        .padding(20)
        .frame(width: 480)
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
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top) {
                WindowHeader(
                    symbol: "stethoscope",
                    title: "Environment check",
                    subtitle: summary
                )
                Spacer()
                Button("Run again") {
                    Task { await state.loadDoctor() }
                }
                .buttonStyle(QuietButtonStyle(tint: Theme.jade, compact: true))
            }
            if let err = state.doctorRawError {
                ErrorBanner(message: err)
            }
            if let report = state.doctorReport {
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(Array(report.checks.enumerated()), id: \.element.id) { index, check in
                            if index > 0 { Divider().padding(.leading, 36) }
                            HStack(alignment: .top, spacing: 10) {
                                Image(systemName: iconName(for: check.status))
                                    .font(.system(size: 15))
                                    .foregroundStyle(color(for: check.status))
                                    .frame(width: 18)
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(check.name).font(.callout.weight(.semibold))
                                    Text(check.detail)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                        .fixedSize(horizontal: false, vertical: true)
                                    if !check.hint.isEmpty {
                                        Label(check.hint, systemImage: "arrow.turn.down.right")
                                            .font(.caption)
                                            .foregroundStyle(Theme.gold)
                                            .fixedSize(horizontal: false, vertical: true)
                                    }
                                }
                                Spacer(minLength: 0)
                            }
                            .padding(.horizontal, 10)
                            .padding(.vertical, 8)
                        }
                    }
                }
                .frame(height: 300)
                .card()
            } else {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Running checks…").font(.callout).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, minHeight: 120)
                .task { await state.loadDoctor() }
            }
        }
        .padding(20)
        .frame(width: 500)
    }

    private var summary: String {
        guard let checks = state.doctorReport?.checks else { return "Chrome, permissions, Keychain and the daemon." }
        let failed = checks.filter { $0.status == "fail" }.count
        let warned = checks.filter { $0.status == "warn" }.count
        if failed > 0 { return "\(failed) to fix, \(warned) to look at." }
        if warned > 0 { return "Ready, with \(warned) to look at." }
        return "Everything is ready."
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
        case "ok": return Theme.jade
        case "warn": return Theme.gold
        default: return Theme.danger
        }
    }
}
