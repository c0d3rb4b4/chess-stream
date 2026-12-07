import AppKit
import UniformTypeIdentifiers
import AVFoundation
import ScreenCaptureKit
import VideoToolbox
import WebKit

// One process per layout. Stdout carries fragmented MP4, stderr carries diagnostics.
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

    init(width: Int, height: Int) throws {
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
        do { try FileHandle.standardOutput.write(contentsOf: data) }
        catch { fail("Output disconnected") }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) { fail(error.localizedDescription) }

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

guard CommandLine.arguments.count == 4, let url = URL(string: CommandLine.arguments[1]),
      ["wide", "vertical"].contains(CommandLine.arguments[2]) else { fail("Usage: capture URL wide|vertical AUDIO_SCRIPT") }
let wide = CommandLine.arguments[2] == "wide"
let width = wide ? 1920 : 1080, height = wide ? 1080 : 1920
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let rect = NSRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height))
let window = NSWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
let settings = WKWebViewConfiguration()
settings.mediaTypesRequiringUserActionForPlayback = []
let worker = try Capture(width: width, height: height)
let bridge = ProgrammeAudioBridge(capture: worker, programme: url)
let script = try String(contentsOfFile: CommandLine.arguments[3], encoding: .utf8)
settings.userContentController.add(bridge, name: "programmePCM")
settings.userContentController.addUserScript(WKUserScript(source: script, injectionTime: .atDocumentStart,
                                                         forMainFrameOnly: true))
let page = WKWebView(frame: rect, configuration: settings)
window.contentView = page
window.hasShadow = false
window.orderFrontRegardless()
page.load(URLRequest(url: url))
let reloadSignal = DispatchSource.makeSignalSource(signal: SIGUSR1, queue: .main)
signal(SIGUSR1, SIG_IGN)
reloadSignal.setEventHandler { page.reloadFromOrigin() }
reloadSignal.resume()
Task { @MainActor in
    do { try await worker.capture(window: window, width: width, height: height) }
    catch { fail(error.localizedDescription) }
}
app.run()
