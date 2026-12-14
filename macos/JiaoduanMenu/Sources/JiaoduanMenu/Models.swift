import Foundation

struct OperatorSnapshot: Codable, Equatable, Sendable {
    let version: String
    let pid: Int
    let policy: String
    let agents: [String]
    let surfaces: [SurfaceItem]
    let gates: [GateItem]
    let secrets: [SecretItem]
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
