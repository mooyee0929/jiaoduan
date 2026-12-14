import AppKit
import Foundation
import UserNotifications

enum NotificationHelper {
    static var hasBundleIdentifier: Bool {
        Bundle.main.bundleIdentifier != nil
    }

    static func requestPermissionIfBundled() {
        guard hasBundleIdentifier else { return }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    static func notifyNewGate(_ gate: GateItem) {
        guard hasBundleIdentifier else { return }
        let content = UNMutableNotificationContent()
        content.title = "jiaoduan Commit Gate (\(gate.id))"
        content.subtitle = "\(gate.agent) on \(gate.surface)"
        content.body = gate.what
        content.sound = .default
        let req = UNNotificationRequest(identifier: "gate-\(gate.id)", content: content, trigger: nil)
        UNUserNotificationCenter.current().add(req)
    }
}
