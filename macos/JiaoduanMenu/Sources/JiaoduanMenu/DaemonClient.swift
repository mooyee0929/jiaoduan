import Darwin
import Foundation

enum DaemonClientError: LocalizedError {
    case socketNotFound(String)
    case connectionFailed(String)
    case protocolError(String)
    case daemonError(code: String, message: String)
    case cliNotFound
    case commandFailed(String)

    var errorDescription: String? {
        switch self {
        case .socketNotFound(let path):
            return "Daemon offline (socket missing at \(path))"
        case .connectionFailed(let msg):
            return "Could not connect to jiaoduand: \(msg)"
        case .protocolError(let msg):
            return "Protocol error: \(msg)"
        case .daemonError(let code, let message):
            return "[\(code)] \(message)"
        case .cliNotFound:
            return "Could not find the `jiaoduan` command. Install it with `pipx install jiaoduan`, then try again."
        case .commandFailed(let msg):
            return msg
        }
    }
}

private struct RPCRequest<Args: Encodable>: Encodable {
    let id: Int
    let op: String
    let args: Args
}

private struct EmptyArgs: Encodable {}

private struct GateIdArgs: Encodable {
    let id: String
}

private struct SinceArgs: Encodable {
    let since: Int
}

private struct PreviewArgs: Encodable {
    let surface: String
    let width: Int
}

private struct RPCResponse: Decodable {
    let id: Int?
    let ok: Bool
    let text: String?
    let error: RPCErrorPayload?
}

private struct RPCErrorPayload: Decodable {
    let code: String
    let message: String
}

struct DaemonClient: Sendable {
    static func jiaoduanHome() -> URL {
        if let custom = ProcessInfo.processInfo.environment["JIAODUAN_HOME"], !custom.isEmpty {
            return URL(fileURLWithPath: custom, isDirectory: true)
        }
        let appSupport = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        return appSupport.appendingPathComponent("jiaoduan", isDirectory: true)
    }

    static func socketURL() -> URL {
        jiaoduanHome().appendingPathComponent("d.sock")
    }

    static func findCLI(named binary: String = "jiaoduan") -> String? {
        let envKey = binary == "jiaoduand" ? "JIAODUAND_BIN" : "JIAODUAN_BIN"
        if let override = ProcessInfo.processInfo.environment[envKey],
           FileManager.default.isExecutableFile(atPath: override) {
            return override
        }
        var candidates: [String] = [
            "/opt/homebrew/bin/\(binary)",
            "/usr/local/bin/\(binary)",
            "\(NSHomeDirectory())/.local/bin/\(binary)",
        ]
        // Support running directly from a local repo checkout (.app under macos/build/)
        let bundleDir = Bundle.main.bundleURL.deletingLastPathComponent()
        candidates.append(bundleDir.appendingPathComponent("../../.venv/bin/\(binary)").standardizedFileURL.path)
        if let pathEnv = ProcessInfo.processInfo.environment["PATH"] {
            for dir in pathEnv.split(separator: ":") {
                candidates.append("\(dir)/\(binary)")
            }
        }
        return candidates.first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    func fetchSnapshot() throws -> OperatorSnapshot {
        let raw = try callOperator(op: "operator_snapshot", args: EmptyArgs())
        guard let data = raw.data(using: .utf8) else {
            throw DaemonClientError.protocolError("invalid UTF-8 snapshot")
        }
        return try Self.decoder.decode(OperatorSnapshot.self, from: data)
    }

    static let decoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }()

    func fetchActivity(since: Int) throws -> ActivityPage {
        let raw = try callOperator(op: "activity", args: SinceArgs(since: since))
        return try Self.decoder.decode(ActivityPage.self, from: Data(raw.utf8))
    }

    /// A JPEG of what the tab shows now; the daemon sends it base64-encoded.
    func fetchPreview(surface: String, width: Int) throws -> Data {
        let raw = try callOperator(op: "preview", args: PreviewArgs(surface: surface, width: width))
        guard let data = Data(base64Encoded: raw) else {
            throw DaemonClientError.protocolError("preview was not base64")
        }
        return data
    }

    /// Waits while jiaoduand shows the Touch ID / password sheet to the person.
    func approveGate(id: String) throws -> String {
        try callOperator(op: "gate_approve", args: GateIdArgs(id: id), timeoutSeconds: 310)
    }

    func rejectGate(id: String) throws -> String {
        try callOperator(op: "gate_reject", args: GateIdArgs(id: id))
    }

    func shutdown() throws -> String {
        try callOperator(op: "shutdown", args: EmptyArgs())
    }

    private func callOperator<Args: Encodable>(
        op: String,
        args: Args,
        timeoutSeconds: Int = 4
    ) throws -> String {
        let sockPath = Self.socketURL().path
        guard FileManager.default.fileExists(atPath: sockPath) else {
            throw DaemonClientError.socketNotFound(sockPath)
        }

        let fd = Darwin.socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else {
            throw DaemonClientError.connectionFailed(String(cString: strerror(errno)))
        }
        defer { Darwin.close(fd) }

        var tv = timeval(tv_sec: timeoutSeconds, tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))

        var addr = sockaddr_un()
        addr.sun_family = sa_family_t(AF_UNIX)
        let maxLen = MemoryLayout.size(ofValue: addr.sun_path)
        guard sockPath.utf8.count < maxLen else {
            throw DaemonClientError.connectionFailed("socket path exceeds sun_path limit")
        }
        _ = sockPath.withCString { cstr in
            withUnsafeMutableBytes(of: &addr.sun_path) { buf in
                strncpy(buf.baseAddress!.assumingMemoryBound(to: CChar.self), cstr, maxLen - 1)
            }
        }

        let connectRes = withUnsafePointer(to: &addr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                Darwin.connect(fd, sa, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        guard connectRes == 0 else {
            throw DaemonClientError.connectionFailed(String(cString: strerror(errno)))
        }

        let hello = #"{"agent":"menu-app","role":"operator"}"# + "\n"
        try writeAll(fd: fd, data: Data(hello.utf8))

        let reqData = try JSONEncoder().encode(RPCRequest(id: 1, op: op, args: args))
        var lineData = reqData
        lineData.append(0x0A)
        try writeAll(fd: fd, data: lineData)

        let respLine = try readLine(fd: fd)
        let decoded = try JSONDecoder().decode(RPCResponse.self, from: respLine)
        if decoded.ok, let text = decoded.text {
            return text
        }
        if let err = decoded.error {
            throw DaemonClientError.daemonError(code: err.code, message: err.message)
        }
        throw DaemonClientError.protocolError("malformed daemon response")
    }

    private func writeAll(fd: Int32, data: Data) throws {
        try data.withUnsafeBytes { rawBuf in
            guard let base = rawBuf.baseAddress else { return }
            var sent = 0
            while sent < data.count {
                let n = Darwin.write(fd, base.advanced(by: sent), data.count - sent)
                if n <= 0 {
                    throw DaemonClientError.connectionFailed(String(cString: strerror(errno)))
                }
                sent += n
            }
        }
    }

    private func readLine(fd: Int32) throws -> Data {
        var buffer = Data()
        var chunk = [UInt8](repeating: 0, count: 4096)
        while true {
            let n = Darwin.read(fd, &chunk, chunk.count)
            if n < 0 {
                throw DaemonClientError.connectionFailed(String(cString: strerror(errno)))
            }
            if n == 0 {
                break
            }
            buffer.append(chunk, count: n)
            if let nl = buffer.firstIndex(of: 0x0A) {
                return buffer.subdata(in: 0..<nl)
            }
        }
        if buffer.isEmpty {
            throw DaemonClientError.protocolError("daemon closed connection")
        }
        return buffer
    }
}
