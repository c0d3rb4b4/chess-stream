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

final class Capture: NSObject, SCStreamOutput, SCStreamDelegate, AVAssetWriterDelegate {
    let writer: AVAssetWriter
    let video: AVAssetWriterInput
    let audio: AVAssetWriterInput
    let queue = DispatchQueue(label: "chess.capture")
    let programmeAudio = ProgrammeAudio()
    var start: CMTime?
    var stream: SCStream?

    let layout: String
    let output: FileHandle
    let preview: Bool
    private var disconnected = false

    init(width: Int, height: Int, layout: String, output: FileHandle, preview: Bool) throws {
        self.layout = layout
        self.output = output
        self.preview = preview
        writer = AVAssetWriter(contentType: .mpeg4Movie)
        writer.outputFileTypeProfile = .mpeg4AppleHLS
        writer.preferredOutputSegmentInterval = CMTime(seconds: 1, preferredTimescale: 600)
        video = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: width, AVVideoHeightKey: height,
            AVVideoEncoderSpecificationKey: [kVTVideoEncoderSpecification_RequireHardwareAcceleratedVideoEncoder as String: true],
            AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 6_000_000,
                AVVideoMaxKeyFrameIntervalDurationKey: 2, AVVideoAllowFrameReorderingKey: false,
                AVVideoExpectedSourceFrameRateKey: 30]
        ])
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
        do { try output.write(contentsOf: data) }
        catch {
            // A preview reader exits once it has recorded its requested duration.
            guard preview else { fail("\(layout): publisher disconnected") }
            disconnected = true
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) { fail("\(layout): \(error.localizedDescription)") }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer,
                of type: SCStreamOutputType) {
        guard type == .screen, sample.isValid, sample.numSamples > 0 else { return }
        guard sample.imageBuffer != nil,
              let info = (CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                as? [[SCStreamFrameInfo: Any]])?.first,
              let status = info[.status] as? Int, status == SCFrameStatus.complete.rawValue else { return }
        let pts = sample.presentationTimeStamp
        if start == nil {
            writer.initialSegmentStartTime = pts
            guard writer.startWriting() else { fail(writer.error?.localizedDescription ?? "Encoder failed") }
            writer.startSession(atSourceTime: pts)
            start = pts
            programmeAudio.start(at: pts, queue: queue, input: audio)
        }
        guard let start, CMTimeCompare(pts, start) >= 0 else { return }
        if video.isReadyForMoreMediaData && !video.append(sample) {
            fail(writer.error?.localizedDescription ?? "Could not encode sample")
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
        config.minimumFrameInterval = CMTime(value: 1, timescale: 30)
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

let args = CommandLine.arguments
guard args.count >= 6, (args.count - 3).isMultiple(of: 3) else { fail("Expected mode, script and layout/URL/fd triples") }
signal(SIGPIPE, SIG_IGN)
let preview = args[1] == "preview"
let script = try String(contentsOfFile: args[2], encoding: .utf8)
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
var pages: [WKWebView] = []
var sessions: [(Capture, NSWindow, Int, Int)] = []
for index in stride(from: 3, to: args.count, by: 3) {
    let layout = args[index]
    guard let url = URL(string: args[index + 1]), let fd = Int32(args[index + 2]) else { fail("Invalid capture arguments") }
    let output = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    let width = layout == "wide" ? 1920 : 1080, height = layout == "wide" ? 1080 : 1920
    let rect = NSRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height))
    let window = NSWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
    let settings = WKWebViewConfiguration()
    settings.mediaTypesRequiringUserActionForPlayback = []
    let worker = try Capture(width: width, height: height, layout: layout, output: output, preview: preview)
    let bridge = ProgrammeAudioBridge(capture: worker, programme: url)
    settings.userContentController.add(bridge, name: "programmePCM")
    settings.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart,
                                                             forMainFrameOnly: true))
    let page = WKWebView(frame: rect, configuration: settings)
    window.contentView = page
    window.hasShadow = false
    window.orderFrontRegardless()
    page.load(URLRequest(url: url))
    pages.append(page)
    sessions.append((worker, window, width, height))
}
let reloadSignal = DispatchSource.makeSignalSource(signal: SIGUSR1, queue: .main)
signal(SIGUSR1, SIG_IGN)
reloadSignal.setEventHandler { for page in pages { page.reloadFromOrigin() } }
reloadSignal.resume()
Task { @MainActor in
    for (worker, window, width, height) in sessions {
        do { try await worker.capture(window: window, width: width, height: height) }
        catch { fail("\(worker.layout): \(error.localizedDescription)") }
    }
}
app.run()
