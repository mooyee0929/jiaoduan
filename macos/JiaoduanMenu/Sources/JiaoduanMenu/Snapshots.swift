#if DEBUG
import AppKit
import SwiftUI

/// `JiaoduanMenu --snapshot DIR` draws every screen with sample data, light and dark, to PNGs.
/// Debug builds only: it is for checking the design and for README screenshots.
@MainActor
enum Snapshots {
    static func runIfAsked() {
        let args = CommandLine.arguments
        guard let flag = args.firstIndex(of: "--snapshot"), flag + 1 < args.count else { return }
        let dir = URL(fileURLWithPath: args[flag + 1], isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            _ = NSApplication.shared
            for (name, appearance) in [("light", NSAppearance.Name.aqua), ("dark", .darkAqua)] {
                for (screen, view) in screens() {
                    try render(view, appearance: appearance)
                        .write(to: dir.appendingPathComponent("\(screen)-\(name).png"))
                }
            }
            exit(0)
        } catch {
            FileHandle.standardError.write(Data("snapshot failed: \(error)\n".utf8))
            exit(1)
        }
    }

    private static func screens() -> [(String, AnyView)] {
        let busy = sampleState(online: true, gates: true)
        let idle = sampleState(online: false, gates: false)
        idle.setupDone = false
        let fresh = sampleState(online: false, gates: false)
        fresh.setupDone = false
        fresh.clients = [
            ClientSetup(client: "claude-code", label: "Claude Code", path: "~/.claude.json",
                        status: "would-configure"),
            ClientSetup(client: "cursor", label: "Cursor", path: "~/.cursor/mcp.json",
                        status: "would-configure"),
        ]
        let live = sampleState(online: true, gates: true)
        live.liveSurface = "w2"
        return [
            ("menu", AnyView(MenuPopoverView(state: busy))),
            ("menu-idle", AnyView(MenuPopoverView(state: idle))),
            ("live", AnyView(LiveWindow(state: live))),
            ("setup", AnyView(SetupWindow(state: fresh))),
            ("setup-done", AnyView(SetupWindow(state: busy))),
            ("gate", AnyView(GateApprovalWindow(state: busy))),
            ("signin", AnyView(LoginWindow(state: busy))),
            ("secrets", AnyView(SecretsWindow(state: busy))),
            ("doctor", AnyView(DoctorWindow(state: busy))),
        ]
    }

    private static func sampleState(online: Bool, gates: Bool) -> AppState {
        let state = AppState()
        state.daemonOnline = online
        state.statusNote = online ? "Running · PID 4821 · policy: gate" : "Offline (starts on demand)"
        let gate = GateItem(
            id: "g7", agent: "claude-code", surface: "w2", ref: "e41", action: "press",
            what: "button \"Submit application\" on jobs.example.com", created: 0
        )
        state.snapshot = online ? OperatorSnapshot(
            version: "0.1.0", pid: 4821, policy: "gate",
            agents: ["claude-code", "codex"],
            surfaces: [
                SurfaceItem(id: "w2", kind: "web", title: "Apply · Platform Engineer",
                            location: "https://jobs.example.com/apply/4471", owner: "claude-code"),
                SurfaceItem(id: "w3", kind: "web", title: "Orders",
                            location: "https://shop.example.com/orders", owner: "codex"),
                SurfaceItem(id: "m1", kind: "mac", title: "Notes",
                            location: "com.apple.Notes", owner: nil),
            ],
            gates: gates ? [gate] : [],
            secrets: []
        ) : nil
        state.activeGateForDialog = gates ? gate : nil
        state.setupDone = true
        state.cliPath = "/Users/you/.local/bin/jiaoduan"
        state.showBrowserSetting = false
        state.clients = [
            ClientSetup(client: "claude-code", label: "Claude Code", path: "~/.claude.json",
                        status: "configured"),
            ClientSetup(client: "codex", label: "Codex CLI", path: "~/.codex/config.toml",
                        status: "configured"),
        ]
        if online {
            state.previews = ["w2": samplePage(accent: NSColor(hex: 0x2F5F9E)),
                              "w3": samplePage(accent: NSColor(hex: 0xB5650D))]
            let now = Date().timeIntervalSince1970
            func step(_ seq: Int, _ ago: Double, _ op: String, _ summary: String,
                      _ outcome: String, ok: Bool = true, code: String? = nil,
                      gate: String? = nil, surface: String = "w2") -> ActivityEntry {
                ActivityEntry(seq: seq, time: now - ago, agent: "claude-code", surface: surface,
                              op: op, summary: summary, outcome: outcome, ok: ok, code: code,
                              gate: gate)
            }
            state.activity = [
                step(1, 95, "open", "open https://jobs.example.com/apply/4471",
                     "w2 Apply · Platform Engineer"),
                step(2, 70, "fill", "fill 9 fields", "fill: 9/9 ok"),
                step(3, 52, "act", "select e18 Taiwan", "select combobox \"Country\": evidence driver"),
                step(4, 40, "act", "upload e31 resume.pdf", "upload: evidence driver"),
                step(5, 21, "act", "press e41", "gate=g7 waits for a person", ok: false,
                     code: "COMMIT_GATED", gate: "g7"),
                step(6, 8, "request_approval", "asked you to approve g7", "waiting for Touch ID"),
            ]
        }
        state.secrets = [
            SecretItem(name: "github_pass", kind: "text", origins: ["https://github.com"]),
            SecretItem(name: "github_2fa", kind: "totp", origins: ["https://github.com"]),
            SecretItem(name: "bank_login", kind: "text", origins: ["https://bank.example.com"]),
        ]
        state.doctorReport = DoctorReport(version: "0.1.0", checks: [
            DoctorCheck(name: "python", status: "ok", detail: "Python 3.13.1", hint: ""),
            DoctorCheck(name: "chrome", status: "ok",
                        detail: "Google Chrome 158.0.8127.88", hint: ""),
            DoctorCheck(name: "daemon", status: "ok", detail: "running, pid 4821", hint: ""),
            DoctorCheck(name: "approval", status: "ok",
                        detail: "Touch ID or the login password approves gates", hint: ""),
            DoctorCheck(name: "accessibility", status: "warn",
                        detail: "this terminal cannot read other apps yet",
                        hint: "System Settings > Privacy & Security > Accessibility"),
            DoctorCheck(name: "mcp-clients", status: "ok",
                        detail: "configured: claude-code, codex, vscode", hint: ""),
        ])
        return state
    }

    /// A made-up web page, so previews look like something without a browser.
    private static func samplePage(accent: NSColor) -> NSImage {
        let size = NSSize(width: 640, height: 400)
        let image = NSImage(size: size)
        image.lockFocus()
        NSColor.white.setFill()
        NSRect(origin: .zero, size: size).fill()
        accent.setFill()
        NSRect(x: 0, y: 352, width: 640, height: 48).fill()
        NSColor(white: 0.86, alpha: 1).setFill()
        for row in 0..<6 {
            let width: CGFloat = row % 3 == 2 ? 280 : 460
            NSBezierPath(roundedRect: NSRect(x: 40, y: 300 - CGFloat(row) * 34, width: width, height: 14),
                         xRadius: 4, yRadius: 4).fill()
        }
        accent.setFill()
        NSBezierPath(roundedRect: NSRect(x: 40, y: 48, width: 150, height: 40),
                     xRadius: 8, yRadius: 8).fill()
        image.unlockFocus()
        return image
    }

    private static func render(_ view: AnyView, appearance: NSAppearance.Name) throws -> Data {
        let scheme: ColorScheme = appearance == .darkAqua ? .dark : .light
        // cacheDisplay leaves the window's own background out, so the view carries it.
        let canvas = Color(nsColor: appearance == .darkAqua
            ? NSColor(hex: 0x232826) : NSColor(hex: 0xF6F7F5))
        let host = NSHostingView(rootView: view.background(canvas).environment(\.colorScheme, scheme))
        host.appearance = NSAppearance(named: appearance)
        let size = host.fittingSize
        let window = NSWindow(
            contentRect: NSRect(origin: .zero, size: size),
            styleMask: [.borderless], backing: .buffered, defer: false
        )
        window.appearance = host.appearance
        window.contentView = host
        host.frame = NSRect(origin: .zero, size: size)
        host.layoutSubtreeIfNeeded()
        guard let frame = window.contentView,
              let rep = frame.bitmapImageRepForCachingDisplay(in: frame.bounds) else {
            throw CocoaError(.fileWriteUnknown)
        }
        frame.cacheDisplay(in: frame.bounds, to: rep)
        guard let png = rep.representation(using: .png, properties: [:]) else {
            throw CocoaError(.fileWriteUnknown)
        }
        return png
    }
}
#endif
