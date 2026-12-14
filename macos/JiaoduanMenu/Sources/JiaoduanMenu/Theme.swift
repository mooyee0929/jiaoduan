import AppKit
import SwiftUI

/// Jade marks what is safe and running; gold marks what waits for a person.
enum Theme {
    static let jade = Color(light: 0x1F6B4F, dark: 0x5CC79A)
    /// Text on a filled jade button: light jade in dark mode needs dark text to stay readable.
    static let onJade = Color(light: 0xFFFFFF, dark: 0x0B2A20)
    static let jadeSoft = Color(light: 0xE6F2EC, dark: 0x173129)
    static let jadeLine = Color(light: 0xB9D9CA, dark: 0x2C5446)
    static let headerTop = Color(light: 0x0F4332, dark: 0x0C3628)
    static let headerBottom = Color(light: 0x1C6449, dark: 0x16523D)
    static let gold = Color(light: 0xA97B12, dark: 0xE2BC55)
    static let goldBright = Color(light: 0xE9C866, dark: 0xF0D27A)
    static let goldSoft = Color(light: 0xFBF4DF, dark: 0x352C14)
    static let goldLine = Color(light: 0xE6CC85, dark: 0x6A5622)
    static let cream = Color(light: 0xFBF6E8, dark: 0xF4EBD2)
    static let danger = Color(light: 0xB3261E, dark: 0xF2867D)
    static let dangerSoft = Color(light: 0xFBEAE8, dark: 0x3A1D1B)
    static let card = Color(light: 0xFFFFFF, dark: 0x1D2421)
    static let cardLine = Color(light: 0xE3E8E5, dark: 0x2F3A35)
}

extension Color {
    init(light: UInt32, dark: UInt32) {
        self.init(nsColor: NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            return NSColor(hex: isDark ? dark : light)
        })
    }
}

extension NSColor {
    convenience init(hex: UInt32) {
        self.init(
            srgbRed: CGFloat((hex >> 16) & 0xFF) / 255,
            green: CGFloat((hex >> 8) & 0xFF) / 255,
            blue: CGFloat(hex & 0xFF) / 255,
            alpha: 1
        )
    }
}

/// The gold seal with 角, the app's mark.
struct BrandSeal: View {
    var size: CGFloat = 34

    var body: some View {
        ZStack {
            Circle()
                .fill(LinearGradient(
                    colors: [Theme.goldBright, Theme.gold],
                    startPoint: .topLeading, endPoint: .bottomTrailing
                ))
            Circle()
                .strokeBorder(Theme.cream.opacity(0.55), lineWidth: 1)
                .padding(2.5)
            Text("角")
                .font(.system(size: size * 0.5, weight: .bold, design: .serif))
                .foregroundStyle(Theme.headerTop)
        }
        .frame(width: size, height: size)
        .shadow(color: .black.opacity(0.18), radius: 2, y: 1)
    }
}

/// The title block every window starts with.
struct WindowHeader: View {
    let symbol: String
    let title: String
    let subtitle: String
    var accent: Color = Theme.jade

    var body: some View {
        HStack(alignment: .center, spacing: 12) {
            ZStack {
                RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .fill(accent.opacity(0.14))
                Image(systemName: symbol)
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(accent)
            }
            .frame(width: 38, height: 38)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.headline)
                Text(subtitle)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

struct SectionTitle: View {
    let text: String
    var count: Int?
    var tint: Color = .secondary

    var body: some View {
        HStack(spacing: 6) {
            Text(text.uppercased())
                .font(.caption2.weight(.semibold))
                .tracking(0.8)
                .foregroundStyle(tint)
            if let count {
                Text("\(count)")
                    .font(.caption2.weight(.bold).monospacedDigit())
                    .padding(.horizontal, 6)
                    .padding(.vertical, 1)
                    .background(tint.opacity(0.14), in: Capsule())
                    .foregroundStyle(tint)
            }
        }
    }
}

struct ErrorBanner: View {
    let message: String

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "exclamationmark.octagon.fill")
                .foregroundStyle(Theme.danger)
            Text(message)
                .font(.caption)
                .foregroundStyle(Theme.danger)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(9)
        .background(Theme.dangerSoft, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
    }
}

struct CardBackground: ViewModifier {
    var fill: Color = Theme.card
    var line: Color = Theme.cardLine

    func body(content: Content) -> some View {
        content
            .background(fill, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 10, style: .continuous)
                    .strokeBorder(line, lineWidth: 1)
            )
    }
}

extension View {
    func card(fill: Color = Theme.card, line: Color = Theme.cardLine) -> some View {
        modifier(CardBackground(fill: fill, line: line))
    }
}

/// Filled jade (or gold) button for the one action a window is for.
struct PrimaryButtonStyle: ButtonStyle {
    var tint: Color = Theme.jade
    var compact = false
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font((compact ? Font.caption : Font.callout).weight(.semibold))
            .foregroundStyle(Theme.onJade)
            .padding(.horizontal, compact ? 10 : 14)
            .padding(.vertical, compact ? 5 : 7)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(tint.opacity(configuration.isPressed ? 0.8 : 1))
            )
            .opacity(isEnabled ? 1 : 0.45)
            .contentShape(Rectangle())
    }
}

/// Outlined button for secondary and cancelling actions.
struct QuietButtonStyle: ButtonStyle {
    var tint: Color = .primary
    var compact = false
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font((compact ? Font.caption : Font.callout).weight(.medium))
            .foregroundStyle(tint)
            .padding(.horizontal, compact ? 10 : 14)
            .padding(.vertical, compact ? 5 : 7)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(Color.primary.opacity(configuration.isPressed ? 0.08 : 0.001))
            )
            .overlay(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .strokeBorder(tint.opacity(0.35), lineWidth: 1)
            )
            .opacity(isEnabled ? 1 : 0.45)
            .contentShape(Rectangle())
    }
}

/// Icon-over-label button used along the bottom of the menu.
struct TileButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.caption.weight(.medium))
            .foregroundStyle(Theme.jade)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 8)
            .background(
                RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .fill(Theme.jadeSoft.opacity(configuration.isPressed ? 0.6 : 1))
            )
            .contentShape(Rectangle())
    }
}

struct Tile: View {
    let symbol: String
    let title: String

    var body: some View {
        VStack(spacing: 4) {
            Image(systemName: symbol).font(.system(size: 15, weight: .semibold))
            Text(title)
        }
    }
}
