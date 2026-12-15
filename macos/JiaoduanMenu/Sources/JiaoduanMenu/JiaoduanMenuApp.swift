import AppKit
import SwiftUI

@main
struct JiaoduanMenuApp: App {
    @StateObject private var state = AppState()
    @Environment(\.openWindow) private var openWindow

    init() {
        #if DEBUG
        Snapshots.runIfAsked()
        #endif
    }

    var body: some Scene {
        MenuBarExtra {
            MenuPopoverView(state: state)
        } label: {
            let pendingCount = state.snapshot?.gates.count ?? 0
            HStack(spacing: 4) {
                Image(systemName: pendingCount > 0 ? "exclamationmark.shield.fill" : "shield.lefthalf.filled")
                if pendingCount > 0 {
                    Text("\(pendingCount)")
                }
            }
            // The menu bar icon exists from launch, unlike the menu, so polling starts here:
            // a gate can then bring up its window before anyone opens the menu.
            .task {
                state.onNewPendingGate = {
                    openWindow(id: "gate-approval")
                    NSApp.activate(ignoringOtherApps: true)
                }
                state.startPolling()
                if !state.setupDone {
                    openWindow(id: "setup")
                    NSApp.activate(ignoringOtherApps: true)
                }
            }
        }
        .menuBarExtraStyle(.window)

        Window("Set Up jiaoduan", id: "setup") {
            SetupWindow(state: state)
        }
        .windowResizability(.contentSize)

        Window("Watch Agents", id: "live") {
            LiveWindow(state: state)
        }
        .windowResizability(.contentSize)

        Window("Commit Gate Approval", id: "gate-approval") {
            GateApprovalWindow(state: state)
        }
        .windowResizability(.contentSize)

        Window("Sign In to Website", id: "login-window") {
            LoginWindow(state: state)
        }
        .windowResizability(.contentSize)

        Window("Secrets Vault", id: "secrets-window") {
            SecretsWindow(state: state)
        }
        .windowResizability(.contentSize)

        Window("Environment Check", id: "doctor-window") {
            DoctorWindow(state: state)
        }
        .windowResizability(.contentSize)
    }
}
