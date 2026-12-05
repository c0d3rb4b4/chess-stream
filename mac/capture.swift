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
        guard sample.isValid, sample.numSamples > 0 else { return }
        if type == .screen {
            guard sample.imageBuffer != nil,
                  let info = (CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                    as? [[SCStreamFrameInfo: Any]])?.first,
                  let status = info[.status] as? Int, status == SCFrameStatus.complete.rawValue else { return }
        }
        let pts = sample.presentationTimeStamp
        if start == nil {
            guard type == .screen else { return }
            writer.initialSegmentStartTime = pts
            guard writer.startWriting() else { fail(writer.error?.localizedDescription ?? "Encoder failed") }
            writer.startSession(atSourceTime: pts)
            start = pts
        }
        guard let start, CMTimeCompare(pts, start) >= 0 else { return }
        let input = type == .audio ? audio : video
        if input.isReadyForMoreMediaData && !input.append(sample) {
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
        config.capturesAudio = true
        config.excludesCurrentProcessAudio = false
        config.sampleRate = 48000
        config.channelCount = 2
        let source = SCStream(filter: SCContentFilter(desktopIndependentWindow: target),
                              configuration: config, delegate: self)
        stream = source
        try source.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        try source.addStreamOutput(self, type: .audio, sampleHandlerQueue: queue)
        try await source.startCapture()
    }
}

guard CommandLine.arguments.count == 3, let url = URL(string: CommandLine.arguments[1]),
      ["wide", "vertical"].contains(CommandLine.arguments[2]) else { fail("Usage: capture URL wide|vertical") }
let wide = CommandLine.arguments[2] == "wide"
let width = wide ? 1920 : 1080, height = wide ? 1080 : 1920
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let rect = NSRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height))
let window = NSWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
let settings = WKWebViewConfiguration()
settings.mediaTypesRequiringUserActionForPlayback = []
let page = WKWebView(frame: rect, configuration: settings)
window.contentView = page
window.hasShadow = false
window.orderFrontRegardless()
page.load(URLRequest(url: url))
let worker = try Capture(width: width, height: height)
let reloadSignal = DispatchSource.makeSignalSource(signal: SIGUSR1, queue: .main)
signal(SIGUSR1, SIG_IGN)
reloadSignal.setEventHandler { page.reloadFromOrigin() }
reloadSignal.resume()
Task { @MainActor in
    do { try await worker.capture(window: window, width: width, height: height) }
    catch { fail(error.localizedDescription) }
}
app.run()
