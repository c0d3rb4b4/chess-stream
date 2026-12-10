import AppKit
import UniformTypeIdentifiers
import AVFoundation
import ScreenCaptureKit
import VideoToolbox
import WebKit

// Each layout writes fragmented MP4 to its own publisher pipe.
func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

let captureFPS: Int32 = ProcessInfo.processInfo.environment["CHESS_FPS"] == "60" ? 60 : 30
let diagnosePacing = ProcessInfo.processInfo.environment["CHESS_PACING"] == "1"

// The counter runs in an isolated script world and survives page script changes.
let pacingScript = """
globalThis.frameCount = 0;
requestAnimationFrame(function tick() {
    ++globalThis.frameCount;
    requestAnimationFrame(tick);
});
"""

final class Capture: NSObject, SCStreamOutput, SCStreamDelegate, AVAssetWriterDelegate {
    let writer: AVAssetWriter
    let video: AVAssetWriterInput
    let audio: AVAssetWriterInput
    let queue = DispatchQueue(label: "chess.capture")
    let programmeAudio: ProgrammeAudio
    let telemetry: CaptureTelemetry
    private var completeFrames = 0
    private var encodedFrames = 0
    private var idleFrames = 0
    private var lastReport = ProcessInfo.processInfo.systemUptime
    private let adaptor: AVAssetWriterInputPixelBufferAdaptor?
    private var latestImage: CVPixelBuffer?
    private var frameTimer: DispatchSourceTimer?
    private var nextFrame: Int64 = 0
    var start: CMTime?
    var stream: SCStream?

    let layout: String
    let output: FileHandle
    let preview: Bool
    private var disconnected = false

    init(width: Int, height: Int, layout: String, output: FileHandle, preview: Bool) throws {
        self.layout = layout
        let metrics = CaptureTelemetry(layout: layout)
        telemetry = metrics
        programmeAudio = ProgrammeAudio(telemetry: metrics)
        self.output = output
        self.preview = preview
        writer = AVAssetWriter(contentType: .mpeg4Movie)
        writer.outputFileTypeProfile = .mpeg4AppleHLS
        writer.preferredOutputSegmentInterval = CMTime(seconds: 1, preferredTimescale: 600)
        let env = ProcessInfo.processInfo.environment
        let kbps = Int(env[layout == "wide" ? "CHESS_WIDE_KBPS" : "CHESS_VERTICAL_KBPS"] ?? "") ?? 6000
        let rateKey = env["CHESS_CBR"] == "1" ? kVTCompressionPropertyKey_ConstantBitRate as String : AVVideoAverageBitRateKey
        video = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: width, AVVideoHeightKey: height,
            AVVideoEncoderSpecificationKey: [kVTVideoEncoderSpecification_RequireHardwareAcceleratedVideoEncoder as String: true],
            AVVideoCompressionPropertiesKey: [rateKey: kbps * 1000,
                AVVideoMaxKeyFrameIntervalDurationKey: 2, AVVideoAllowFrameReorderingKey: false,
                AVVideoExpectedSourceFrameRateKey: Int(captureFPS)]
        ])
        adaptor = captureFPS == 60 ? AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: video, sourcePixelBufferAttributes: nil) : nil
        audio = AVAssetWriterInput(mediaType: .audio, outputSettings: [
            AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48000,
            AVNumberOfChannelsKey: 2, AVEncoderBitRateKey: 160000
        ])
        super.init()
        writer.delegate = self
        for input in [video, audio] {
            input.expectsMediaDataInRealTime = true
            guard writer.canAdd(input) else { fail("Encoder configuration unavailable") }
            writer.add(input)
        }
    }

    func assetWriter(_ writer: AVAssetWriter, didOutputSegmentData data: Data,
                     segmentType: AVAssetSegmentType) {
        guard !disconnected else { return }
        telemetry.writing()
        do {
            try output.write(contentsOf: data)
            telemetry.count("segments")
        }
        catch {
            // A preview reader exits once it has recorded its requested duration.
            telemetry.count("pipeFailures")
            guard preview else { telemetry.publish(); fail("\(layout): publisher disconnected") }
            disconnected = true
        }
        telemetry.written()
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) { fail("\(layout): \(error.localizedDescription)") }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer,
                of type: SCStreamOutputType) {
        guard type == .screen, sample.isValid, sample.numSamples > 0 else { return }
        guard let info = (CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                as? [[SCStreamFrameInfo: Any]])?.first,
              let status = info[.status] as? Int else { return }
        if status == SCFrameStatus.idle.rawValue {
            if diagnosePacing { idleFrames += 1 }
            telemetry.count("idleFrames")
        }
        guard status == SCFrameStatus.complete.rawValue, sample.imageBuffer != nil else { return }
        if diagnosePacing { completeFrames += 1 }
        telemetry.count("captureFrames")
        let pts = sample.presentationTimeStamp
        if adaptor != nil { latestImage = sample.imageBuffer }
        if start == nil {
            writer.initialSegmentStartTime = pts
            guard writer.startWriting() else { encodeFailure("Encoder failed") }
            writer.startSession(atSourceTime: pts)
            start = pts
            programmeAudio.start(at: pts, queue: queue, input: audio)
            if adaptor != nil { startFixedFrames(origin: pts) }
        }
        guard adaptor == nil, let start, CMTimeCompare(pts, start) >= 0 else { return }
        if video.isReadyForMoreMediaData {
            guard video.append(sample) else { encodeFailure("Could not encode sample") }
            if diagnosePacing { encodedFrames += 1 }
            telemetry.count("videoFrames")
        } else { telemetry.count("videoBackpressureFrames") }
    }

    // ScreenCaptureKit supplies changed images. The output clock repeats the latest
    // image during idle intervals and advances timestamps in exact 1/60 s steps.
    private func startFixedFrames(origin: CMTime) {
        let clock = DispatchTime.now()
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: clock, repeating: .nanoseconds(1_000_000_000 / Int(captureFPS)))
        timer.setEventHandler { [weak self] in
            guard let self, let image = self.latestImage, let adaptor = self.adaptor else { return }
            let elapsed = DispatchTime.now().uptimeNanoseconds - clock.uptimeNanoseconds
            let due = Int64(Double(elapsed) * Double(captureFPS) / 1e9)
            self.telemetry.setClockLag((due - self.nextFrame) * 1000 / Int64(captureFPS))
            guard due - self.nextFrame < Int64(captureFPS) * 2 else {
                self.encodeFailure("\(self.layout): encoder fell two seconds behind fixed 60 fps; try 30 fps")
            }
            while self.nextFrame <= due && self.video.isReadyForMoreMediaData {
                let offset = CMTime(value: self.nextFrame, timescale: captureFPS)
                guard adaptor.append(image, withPresentationTime: CMTimeAdd(origin, offset)) else {
                    self.encodeFailure("Fixed-rate encode failed")
                }
                self.nextFrame += 1
                if diagnosePacing { self.encodedFrames += 1 }
                self.telemetry.count("videoFrames")
            }
            if self.nextFrame <= due { self.telemetry.count("videoBackpressureFrames") }
        }
        frameTimer = timer
        timer.resume()
    }

    private func encodeFailure(_ message: String) -> Never {
        telemetry.count("videoEncodeFailures")
        telemetry.publish()
        fail(writer.error?.localizedDescription ?? message)
    }

    func reportPacing(browser: String) {
        queue.async { [self] in
            let now = ProcessInfo.processInfo.systemUptime
            let elapsed = now - lastReport
            let report = String(format: "capture %.1f fps, writer %.1f fps, idle %d",
                                Double(completeFrames) / elapsed, Double(encodedFrames) / elapsed, idleFrames)
            FileHandle.standardError.write(Data(("\(layout): \(browser), \(report)\n").utf8))
            completeFrames = 0
            encodedFrames = 0
            idleFrames = 0
            lastReport = now
        }
    }

    @MainActor
    func capture(window: NSWindow, width: Int, height: Int) async throws {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
        guard let target = content.windows.first(where: { Int($0.windowID) == window.windowNumber }) else {
            fail("Programme window unavailable. Check Screen Recording permission and the logged-in display session.")
        }
        let config = SCStreamConfiguration()
        config.width = width
        config.height = height
        config.minimumFrameInterval = CMTime(value: 1, timescale: captureFPS)
        config.pixelFormat = kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
        config.showsCursor = false
        config.capturesAudio = false
        let source = SCStream(filter: SCContentFilter(desktopIndependentWindow: target),
                              configuration: config, delegate: self)
        stream = source
        try source.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        try await source.startCapture()
    }
}

// Accept PCM only from the top-level programme loaded by this helper.
final class ProgrammeAudioBridge: NSObject, WKScriptMessageHandler {
    let capture: Capture
    let programme: URL

    init(capture: Capture, programme: URL) {
        self.capture = capture
        self.programme = programme
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame,
              let source = message.frameInfo.request.url,
              source.scheme == programme.scheme, source.host == programme.host,
              source.port == programme.port, source.path == programme.path,
              let text = message.body as? String, text.utf8.count <= 64 * 1024,
              let pcm = Data(base64Encoded: text), !pcm.isEmpty, pcm.count.isMultiple(of: 4) else { return }
        capture.queue.async { [capture] in capture.programmeAudio.enqueue(pcm) }
    }
}

// A desktop-independent stream still displays this window to viewers when the
// local desktop covers it. WebKit consults the hosting window's occlusion
// state when deciding whether to pause requestAnimationFrame.
final class ProgrammeWindow: NSWindow {
    var desktopVisible: Bool { super.occlusionState.contains(.visible) }

    override var occlusionState: NSWindow.OcclusionState {
        let state = super.occlusionState
        return isVisible ? state.union(.visible) : state
    }
}

let args = CommandLine.arguments
guard args.count >= 6, (args.count - 3).isMultiple(of: 3) else { fail("Expected mode, script and layout/URL/fd triples") }
signal(SIGPIPE, SIG_IGN)
let preview = args[1] == "preview"
let script = try String(contentsOfFile: args[2], encoding: .utf8)
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
var pages: [WKWebView] = []
var sessions: [(Capture, ProgrammeWindow, Int, Int)] = []
let reloadSignal = DispatchSource.makeSignalSource(signal: SIGUSR1, queue: .main)
signal(SIGUSR1, SIG_IGN)
reloadSignal.setEventHandler { for page in pages { page.reloadFromOrigin() } }
reloadSignal.resume()
for index in stride(from: 3, to: args.count, by: 3) {
    let layout = args[index]
    guard let url = URL(string: args[index + 1]), let fd = Int32(args[index + 2]) else { fail("Invalid capture arguments") }
    let output = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    let width = layout == "wide" ? 1920 : 1080, height = layout == "wide" ? 1080 : 1920
    let rect = NSRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height))
    let window = ProgrammeWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
    let settings = WKWebViewConfiguration()
    settings.mediaTypesRequiringUserActionForPlayback = []
    let worker = try Capture(width: width, height: height, layout: layout, output: output, preview: preview)
    let bridge = ProgrammeAudioBridge(capture: worker, programme: url)
    settings.userContentController.add(bridge, name: "programmePCM")
    settings.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart,
                                                             forMainFrameOnly: true))
    if diagnosePacing {
        settings.userContentController.addUserScript(WKUserScript(source: pacingScript,
            injectionTime: .atDocumentStart, forMainFrameOnly: true, in: .defaultClient))
    }
    let page = WKWebView(frame: rect, configuration: settings)
    window.contentView = page
    window.hasShadow = false
    window.orderFrontRegardless()
    page.load(URLRequest(url: url))
    pages.append(page)
    sessions.append((worker, window, width, height))
}
let pacingTimer = DispatchSource.makeTimerSource(queue: .main)
if diagnosePacing {
    pacingTimer.schedule(deadline: .now() + 5, repeating: 5)
    pacingTimer.setEventHandler {
        for (page, session) in zip(pages, sessions) {
            let (worker, window, _, _) = session
            let visible = window.desktopVisible
            let probe = """
            (() => {
                const now = performance.now(), count = globalThis.frameCount;
                const fps = (count - globalThis.prevCount) * 1000 / (now - globalThis.prevTime);
                globalThis.prevCount = count; globalThis.prevTime = now;
                return 'WebKit ' + (Number.isFinite(fps) ? fps.toFixed(1) + ' fps' : 'warming up')
                    + ', document ' + document.visibilityState;
            })()
            """
            page.evaluateJavaScript(probe, in: nil, in: .defaultClient) { result in
                let browser = (try? result.get()) as? String ?? "WebKit probe unavailable"
                worker.reportPacing(browser: "\(browser), desktop visible \(visible)")
            }
        }
    }
    pacingTimer.resume()
}
Task { @MainActor in
    for (worker, window, width, height) in sessions {
        do { try await worker.capture(window: window, width: width, height: height) }
        catch { fail("\(worker.layout): \(error.localizedDescription)") }
    }
}
app.run()
