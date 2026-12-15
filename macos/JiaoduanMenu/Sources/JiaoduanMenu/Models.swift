import Foundation

struct OperatorSnapshot: Codable, Equatable, Sendable {
    let version: String
    let pid: Int
    let policy: String
    let agents: [String]
    let surfaces: [SurfaceItem]
    let gates: [GateItem]
    let secrets: [SecretItem]
    /// Whether agents' Chrome windows are on screen; older daemons do not say.
    var browserVisible: Bool? = nil
    var approvalCheck: String? = nil
}

struct SurfaceItem: Codable, Equatable, Identifiable, Sendable {
    let id: String
    let kind: String
    let title: String
    let location: String
    let owner: String?
}

struct GateItem: Codable, Equatable, Identifiable, Sendable {
    let id: String
    let agent: String
    let surface: String
    let ref: String?
    let action: String
    let what: String
    let created: Double
}

struct SecretItem: Codable, Equatable, Identifiable, Sendable {
    var id: String { name }
    let name: String
    let kind: String
    let origins: [String]
}

struct DoctorReport: Codable, Equatable, Sendable {
    let version: String
    let checks: [DoctorCheck]
}

struct DoctorCheck: Codable, Equatable, Identifiable, Sendable {
    var id: String { name }
    let name: String
    let status: String
    let detail: String
    let hint: String
}

/// One thing an agent did, as `jiaoduan watch` shows it.
struct ActivityEntry: Codable, Equatable, Identifiable, Sendable {
    var id: Int { seq }
    let seq: Int
    let time: Double
    let agent: String
    let surface: String?
    let op: String
    let summary: String
    let outcome: String
    let ok: Bool
    let code: String?
    let gate: String?
}

struct ActivityPage: Codable, Sendable {
    let seq: Int
    let entries: [ActivityEntry]
}

/// One AI app `jiaoduan init --json` found or set up.
struct ClientSetup: Codable, Equatable, Identifiable, Sendable {
    var id: String { client }
    let client: String
    let label: String
    let path: String
    let status: String
}

struct AppSettings: Codable, Equatable, Sendable {
    let showBrowser: Bool
}
