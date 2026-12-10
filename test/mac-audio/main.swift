import AppKit
import AVFoundation
import WebKit

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

// Exercise the same browser bridge and encoder input without recording a screen.
final class AudioFixture: NSObject, WKScriptMessageHandler {
    let writer: AVAssetWriter
    let input = AVAssetWriterInput(mediaType: .audio, outputSettings: [
        AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 48000,
        AVNumberOfChannelsKey: 2, AVEncoderBitRateKey: 160000
    ])
    let queue = DispatchQueue(label: "fixture.audio")
    let telemetry: CaptureTelemetry
    let audio: ProgrammeAudio
    var receivedPCM = false

    init(_ path: String) throws {
        let metrics = CaptureTelemetry(layout: "fixture")
        telemetry = metrics
        audio = ProgrammeAudio(telemetry: metrics)
        writer = try AVAssetWriter(outputURL: URL(fileURLWithPath: path), fileType: .m4a)
        super.init()
        input.expectsMediaDataInRealTime = true
        guard writer.canAdd(input) else { fail("AAC input unavailable") }
        writer.add(input)
        guard writer.startWriting() else { fail("Could not start writing: \(String(describing: writer.error))") }
        let start = CMClockGetTime(CMClockGetHostTimeClock())
        writer.startSession(atSourceTime: start)
        queue.sync { audio.start(at: start, queue: queue, input: input) }
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let base64 = message.body as? String, let pcm = Data(base64Encoded: base64) else {
            fail("Invalid PCM bridge message")
        }
        queue.async {
            self.audio.enqueue(pcm)
            if !self.receivedPCM {
                self.receivedPCM = true
                self.queue.asyncAfter(deadline: .now() + 4) {
                    self.audio.stop()
                    self.input.markAsFinished()
                    self.writer.finishWriting {
                        guard self.writer.status == .completed else {
                            fail("AAC writer failed: \(String(describing: self.writer.error))")
                        }
                        self.telemetry.publish()
                        exit(0)
                    }
                }
            }
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let fixture = try AudioFixture(CommandLine.arguments[2])
let configuration = WKWebViewConfiguration()
configuration.mediaTypesRequiringUserActionForPlayback = []
configuration.userContentController.add(fixture, name: "programmePCM")
let bridge = try String(contentsOfFile: CommandLine.arguments[1], encoding: .utf8)
configuration.userContentController.addUserScript(WKUserScript(
    source: bridge, injectionTime: .atDocumentStart, forMainFrameOnly: true
))
let rect = NSRect(x: 0, y: 0, width: 240, height: 140)
let window = NSWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
let page = WKWebView(frame: rect, configuration: configuration)
window.contentView = page
window.orderFrontRegardless()
page.loadHTMLString("""
<!doctype html><script>
  window.context = new AudioContext();
  const analyser = context.createAnalyser();
  const oscillator = context.createOscillator();
  const gate = context.createGain();
  oscillator.frequency.value = 997;
  oscillator.connect(gate).connect(analyser).connect(context.destination);
  gate.gain.value = 0;
  context.resume().then(() => {
    const now = context.currentTime;
    gate.gain.setValueAtTime(0.3, now + 0.5);
    gate.gain.setValueAtTime(0, now + 1.5);
    oscillator.start(now);
  });
</script>
""", baseURL: URL(string: "http://127.0.0.1/programme"))
DispatchQueue.main.asyncAfter(deadline: .now() + 25) { fail("Timed out waiting for WebKit audio") }
app.run()
