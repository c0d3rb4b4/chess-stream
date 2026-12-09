import Foundation

// Counters are copied under a short lock. The sampler and filesystem writes
// stay off the video, audio and publisher queues, including when a pipe stalls.
final class CaptureTelemetry {
    private let lock = NSLock()
    private let output: URL?
    private let layout: String
    private let timer: DispatchSourceTimer
    private var counts: [String: Int64] = [:]
    private var pipeStart: Double?
    private var longestWrite: Int64 = 0
    private var clockLag: Int64?
    private var parentPID: Int32

    init(layout: String) {
        self.layout = layout
        let environment = ProcessInfo.processInfo.environment
        parentPID = Int32(environment["CHESS_TELEMETRY_PARENT"] ?? "") ?? 0
        output = environment["CHESS_TELEMETRY_DIRECTORY"].map {
            URL(fileURLWithPath: $0, isDirectory: true).appendingPathComponent(layout + ".json")
        }
        timer = DispatchSource.makeTimerSource(queue: DispatchQueue(label: "chess.telemetry." + layout))
        timer.schedule(deadline: .now() + .seconds(1), repeating: .seconds(1), leeway: .milliseconds(100))
        timer.setEventHandler { [weak self] in self?.publish() }
        timer.resume()
    }

    func count(_ key: String, by increment: Int64 = 1) {
        guard output != nil else { return }
        lock.lock()
        counts[key, default: 0] += increment
        lock.unlock()
    }

    func setClockLag(_ lag: Int64) {
        guard output != nil else { return }
        lock.lock()
        clockLag = max(0, lag)
        lock.unlock()
    }

    func writing() {
        guard output != nil else { return }
        lock.lock()
        pipeStart = ProcessInfo.processInfo.systemUptime
        lock.unlock()
    }

    func written() {
        guard output != nil else { return }
        lock.lock()
        if let pipeStart {
            longestWrite = max(longestWrite, Int64((ProcessInfo.processInfo.systemUptime - pipeStart) * 1000))
        }
        pipeStart = nil
        lock.unlock()
    }

    func publish() {
        guard let output, parentPID > 0 else { return }
        lock.lock()
        let blocking = pipeStart.map { Int64((ProcessInfo.processInfo.systemUptime - $0) * 1000) } ?? 0
        var value: [String: Any] = ["version": 1, "layout": layout, "parentPid": parentPID,
            "capturePid": ProcessInfo.processInfo.processIdentifier,
            "sampledAtMs": Int64(Date().timeIntervalSince1970 * 1000), "counts": counts,
            "pipeWritingMs": blocking, "longestPipeWriteMs": longestWrite]
        if let clockLag { value["outputClockLagMs"] = clockLag }
        lock.unlock()
        // A telemetry failure must never interrupt capture or RTMP publication.
        if let bytes = try? JSONSerialization.data(withJSONObject: value) {
            try? bytes.write(to: output, options: .atomic)
        }
    }
}
