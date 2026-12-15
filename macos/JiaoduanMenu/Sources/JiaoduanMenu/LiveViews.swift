import AppKit
import SwiftUI

// MARK: Activity

/// One line of what an agent did: jade when it went through, gold when it waits for you.
struct ActivityRow: View {
    let entry: ActivityEntry
    var showSurface = true

    private var symbol: String {
        if entry.gate != nil { return "hand.raised.fill" }
        if !entry.ok { return "exclamationmark.circle.fill" }
        switch entry.op {
        case "open", "nav": return "arrow.up.right.square"
        case "fill": return "list.bullet.rectangle"
        case "request_approval": return "touchid"
        case "release": return "xmark.square"
        default: return "cursorarrow.click.2"
        }
    }

    private var tint: Color {
        if entry.gate != nil || entry.op == "request_approval" { return Theme.gold }
        return entry.ok ? Theme.jade : Theme.danger
    }

    private var detail: String {
        if let gate = entry.gate { return "waits for you (\(gate))" }
        if !entry.ok, let code = entry.code { return "\(code): \(entry.outcome)" }
        return entry.outcome
    }

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: symbol)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(tint)
                .frame(width: 16, height: 16)
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 5) {
                    Text(entry.summary)
                        .font(.caption.weight(.medium))
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    Text(Date(timeIntervalSince1970: entry.time), style: .time)
                        .font(.caption2.monospacedDigit())
                        .foregroundStyle(.tertiary)
                }
                Text(showSurface ? "\(entry.agent) · \(entry.surface ?? "-") · \(detail)" : detail)
                    .font(.caption2)
                    .foregroundStyle(entry.gate != nil ? AnyShapeStyle(Theme.gold) : AnyShapeStyle(.secondary))
                    .lineLimit(1)
            }
        }
    }
}

/// A tab's picture, or a calm placeholder until the first one arrives.
struct TabPreview: View {
    let image: NSImage?
    let note: String?
    var corner: CGFloat = 8

    var body: some View {
        RoundedRectangle(cornerRadius: corner, style: .continuous)
            .fill(Theme.jadeSoft)
            .overlay(alignment: .top) {
                if let image {
                    Image(nsImage: image)
                        .resizable()
                        .aspectRatio(contentMode: .fill)
                }
            }
            .overlay {
                if image == nil {
                    placeholder
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: corner, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: corner, style: .continuous)
                    .strokeBorder(Theme.cardLine, lineWidth: 1)
            )
    }

    private var placeholder: some View {
        VStack(spacing: 4) {
            Image(systemName: "globe")
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(Theme.jade.opacity(0.6))
            if let note {
                Text(note).font(.caption2).foregroundStyle(.secondary).lineLimit(2)
            }
        }
        .padding(6)
    }
}

// MARK: Live view

struct LiveWindow: View {
    @ObservedObject var state: AppState

    private var tabs: [SurfaceItem] { state.snapshot?.surfaces ?? [] }

    private var selected: SurfaceItem? {
        tabs.first { $0.id == state.liveSurface } ?? tabs.last
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top) {
                WindowHeader(
                    symbol: "eye",
                    title: "Watch agents work",
                    subtitle: "What each tab shows now, and every step that changed something."
                )
                Spacer()
                showBrowserToggle
            }

            if tabs.isEmpty {
                HStack(spacing: 8) {
                    Image(systemName: "leaf").foregroundStyle(Theme.jade.opacity(0.7))
                    Text(state.daemonOnline
                         ? "No tabs open yet. Ask your AI app to open a page."
                         : "jiaoduan is resting. It wakes on the first tool call.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
                .padding(14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .card(fill: Theme.jadeSoft.opacity(0.5), line: Theme.jadeLine.opacity(0.6))
            } else {
                tabPicker
                if let tab = selected {
                    VStack(alignment: .leading, spacing: 8) {
                        TabPreview(
                            image: state.previews[tab.id],
                            note: tab.kind == "web" ? state.previewErrors[tab.id] : "No picture for apps",
                            corner: 10
                        )
                        .frame(height: 300)
                        HStack(spacing: 6) {
                            Text(tab.title.isEmpty ? tab.id : tab.title)
                                .font(.callout.weight(.semibold))
                                .lineLimit(1)
                            if let owner = tab.owner {
                                Text(owner)
                                    .font(.caption2.monospaced().weight(.medium))
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 1)
                                    .foregroundStyle(Theme.jade)
                                    .background(Theme.jadeSoft, in: Capsule())
                            }
                        }
                        Text(tab.location)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                }
            }

            SectionTitle(text: "Steps", count: steps.count)
            if steps.isEmpty {
                Text("Steps appear here as agents open pages, press buttons and fill forms.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(Array(steps.reversed().enumerated()), id: \.element.id) { index, entry in
                            if index > 0 { Divider().padding(.leading, 34) }
                            ActivityRow(entry: entry, showSurface: selected == nil)
                                .padding(.horizontal, 10)
                                .padding(.vertical, 7)
                        }
                    }
                }
                .frame(maxHeight: 220)
                .card()
            }
            if let err = state.activityError {
                ErrorBanner(message: err)
            }
        }
        .padding(20)
        .frame(width: 600)
        .onAppear { state.beginPreviews() }
        .onDisappear { state.endPreviews() }
        .task { await state.loadSettings() }
    }

    private var steps: [ActivityEntry] {
        guard let tab = selected else { return state.activity }
        return state.activity.filter { $0.surface == tab.id }
    }

    private var tabPicker: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(tabs) { tab in
                    let isOn = tab.id == selected?.id
                    Button {
                        state.liveSurface = tab.id
                    } label: {
                        HStack(spacing: 5) {
                            Image(systemName: tab.kind == "mac" ? "macwindow" : "globe")
                                .font(.system(size: 10, weight: .semibold))
                            Text(tab.title.isEmpty ? tab.id : tab.title)
                                .lineLimit(1)
                        }
                        .font(.caption.weight(.medium))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .foregroundStyle(isOn ? Theme.onJade : Theme.jade)
                        .background(isOn ? Theme.jade : Theme.jadeSoft, in: Capsule())
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    private var showBrowserToggle: some View {
        VStack(alignment: .trailing, spacing: 3) {
            Toggle("Show the browser", isOn: Binding(
                get: { state.showBrowserSetting ?? false },
                set: { on in Task { await state.setShowBrowser(on) } }
            ))
            .toggleStyle(.switch)
            .controlSize(.small)
            .tint(Theme.jade)
            .font(.caption)
            if state.browserSettingPending {
                Text("Applies when jiaoduan next starts")
                    .font(.caption2)
                    .foregroundStyle(Theme.gold)
            }
        }
    }
}

// MARK: Setup

struct SetupWindow: View {
    @ObservedObject var state: AppState
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openWindow) private var openWindow
    @State private var copied: String?

    private static let installCommand = "pipx install jiaoduan"

    private var connected: Bool {
        guard let clients = state.clients else { return false }
        return !clients.isEmpty && clients.allSatisfy { $0.status == "configured" }
    }

    private var checks: (ok: Int, warn: Int, fail: Int)? {
        guard let report = state.doctorReport else { return nil }
        return (
            report.checks.filter { $0.status == "ok" }.count,
            report.checks.filter { $0.status == "warn" }.count,
            report.checks.filter { $0.status == "fail" }.count
        )
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                BrandSeal(size: 42)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Set up jiaoduan").font(.title3.weight(.semibold))
                    Text("Five steps, once. After that your AI app does the work and asks you before anything is sent.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            VStack(alignment: .leading, spacing: 0) {
                step(1, "Install the command line", done: state.cliPath != nil) { installStep }
                step(2, "Connect your AI apps", done: connected) { connectStep }
                step(3, "Check this Mac", done: (checks?.fail ?? 1) == 0) { checkStep }
                step(4, "Choose how you watch", done: state.showBrowserSetting != nil) { watchStep }
                step(5, "Try it", done: state.setupDone, last: true) { tryStep }
            }

            if let err = state.setupError {
                ErrorBanner(message: err)
            }

            HStack {
                Spacer()
                Button(state.setupDone ? "Close" : "Finish setup") {
                    state.setupDone = true
                    dismiss()
                }
                .buttonStyle(PrimaryButtonStyle())
                .keyboardShortcut(.defaultAction)
                .disabled(state.cliPath == nil)
            }
        }
        .padding(22)
        .frame(width: 560)
        .task {
            state.recheckCLI()
            if state.cliPath != nil {
                await state.loadClients()
                await state.loadSettings()
                if state.doctorReport == nil { await state.loadDoctor() }
            }
        }
    }

    @ViewBuilder
    private func step<Content: View>(
        _ number: Int, _ title: String, done: Bool, last: Bool = false,
        @ViewBuilder content: () -> Content
    ) -> some View {
        HStack(alignment: .top, spacing: 12) {
            VStack(spacing: 0) {
                ZStack {
                    Circle().fill(done ? Theme.jade : Theme.goldSoft)
                    Circle().strokeBorder(done ? Theme.jade : Theme.goldLine, lineWidth: 1)
                    if done {
                        Image(systemName: "checkmark")
                            .font(.system(size: 11, weight: .bold))
                            .foregroundStyle(Theme.onJade)
                    } else {
                        Text("\(number)")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(Theme.gold)
                    }
                }
                .frame(width: 24, height: 24)
                if !last {
                    Rectangle()
                        .fill(Theme.cardLine)
                        .frame(width: 1)
                        .frame(maxHeight: .infinity)
                }
            }
            VStack(alignment: .leading, spacing: 7) {
                Text(title).font(.callout.weight(.semibold))
                content()
            }
            .padding(.bottom, last ? 0 : 16)
            Spacer(minLength: 0)
        }
    }

    private func copyButton(_ text: String) -> some View {
        Button(copied == text ? "Copied" : "Copy") {
            state.copy(text)
            copied = text
        }
        .buttonStyle(QuietButtonStyle(tint: Theme.jade, compact: true))
    }

    private func codeLine(_ text: String) -> some View {
        HStack {
            Text(text)
                .font(.callout.monospaced())
                .textSelection(.enabled)
            Spacer()
            copyButton(text)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 7)
        .card(fill: Theme.jadeSoft.opacity(0.5), line: Theme.jadeLine.opacity(0.7))
    }

    @ViewBuilder
    private var installStep: some View {
        if let path = state.cliPath {
            Label("Found at \(path)", systemImage: "checkmark.circle")
                .font(.caption)
                .foregroundStyle(.secondary)
        } else {
            Text("Paste this into Terminal (it needs Python 3.11 and pipx), then come back.")
                .font(.caption)
                .foregroundStyle(.secondary)
            codeLine(Self.installCommand)
            Button("Check again") {
                state.recheckCLI()
                Task {
                    await state.loadClients()
                    await state.loadSettings()
                }
            }
            .buttonStyle(QuietButtonStyle(compact: true))
        }
    }

    @ViewBuilder
    private var connectStep: some View {
        if let clients = state.clients {
            if clients.isEmpty {
                Text("No AI apps found. Install Claude, Cursor, VS Code, Codex or Gemini CLI, then check again.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(clients) { client in
                        HStack(spacing: 6) {
                            Image(systemName: client.status == "configured" ? "checkmark.circle.fill" : "circle")
                                .foregroundStyle(client.status == "configured" ? Theme.jade : Color.secondary)
                            Text(client.label).font(.caption.weight(.medium))
                            Text(client.status == "configured" ? "connected" : "ready to connect")
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
                if !connected {
                    Button("Connect \(clients.count == 1 ? "it" : "all \(clients.count)")") {
                        Task { await state.connectClients() }
                    }
                    .buttonStyle(PrimaryButtonStyle(compact: true))
                    .disabled(state.isBusy)
                } else {
                    Text("Restart these apps once so they load jiaoduan.")
                        .font(.caption)
                        .foregroundStyle(Theme.gold)
                }
            }
        } else if state.cliPath == nil {
            Text("Needs step 1.").font(.caption).foregroundStyle(.tertiary)
        } else {
            ProgressView().controlSize(.small)
        }
    }

    @ViewBuilder
    private var checkStep: some View {
        if let checks {
            HStack(spacing: 10) {
                Label("\(checks.ok) ready", systemImage: "checkmark.circle.fill")
                    .foregroundStyle(Theme.jade)
                if checks.warn > 0 {
                    Label("\(checks.warn) to look at", systemImage: "exclamationmark.triangle.fill")
                        .foregroundStyle(Theme.gold)
                }
                if checks.fail > 0 {
                    Label("\(checks.fail) to fix", systemImage: "xmark.circle.fill")
                        .foregroundStyle(Theme.danger)
                }
            }
            .font(.caption.weight(.medium))
            Button("See details") {
                openWindow(id: "doctor-window")
                NSApp.activate(ignoringOtherApps: true)
            }
            .buttonStyle(.link)
            .font(.caption)
            .foregroundStyle(Theme.jade)
        } else if state.cliPath == nil {
            Text("Needs step 1.").font(.caption).foregroundStyle(.tertiary)
        } else {
            ProgressView().controlSize(.small)
        }
    }

    private var watchStep: some View {
        VStack(alignment: .leading, spacing: 5) {
            Toggle("Show the browser while agents work", isOn: Binding(
                get: { state.showBrowserSetting ?? false },
                set: { on in Task { await state.setShowBrowser(on) } }
            ))
            .toggleStyle(.switch)
            .controlSize(.small)
            .tint(Theme.jade)
            .font(.caption)
            .disabled(state.cliPath == nil)
            Text("Off keeps Chrome out of your way; the menu bar still shows each tab and every step.")
                .font(.caption2)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var tryStep: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Paste this into your AI app. When an agent is about to submit, pay or send, macOS asks for your Touch ID right there.")
                .font(.caption)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            HStack(alignment: .top) {
                Text(AppState.samplePrompt)
                    .font(.callout)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                copyButton(AppState.samplePrompt)
            }
            .padding(10)
            .card(fill: Theme.goldSoft, line: Theme.goldLine)
        }
    }
}
