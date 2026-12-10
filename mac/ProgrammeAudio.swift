import AVFoundation
import CoreMedia
import Foundation

// All methods and the timer run on the capture queue, alongside video appends.
final class ProgrammeAudio {
    private let rate: CMTimeScale = 48_000
    private let bytesPerFrame = 4 // Interleaved signed 16-bit stereo.
    private let framesPerBlock = 960 // 20 ms.
    private let maxBlocks = 12
    private let format: CMAudioFormatDescription
    private var pending = Data()
    private var reportedAudio = false
    private var nextBlock: Int64 = 0
    private var timer: DispatchSourceTimer?

    private let telemetry: CaptureTelemetry

    init(telemetry: CaptureTelemetry) {
        self.telemetry = telemetry
        guard let pcm = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 48_000,
                                      channels: 2, interleaved: true) else {
            fail("Cannot configure stereo programme audio")
        }
        format = pcm.formatDescription
    }

    func enqueue(_ data: Data) {
        guard !data.isEmpty, data.count % bytesPerFrame == 0 else { return }
        if !reportedAudio, data.contains(where: { $0 != 0 }) {
            FileHandle.standardError.write(Data("Receiving programme audio from WebKit\n".utf8))
            reportedAudio = true
        }
        let limit = maxBlocks * framesPerBlock * bytesPerFrame
        telemetry.count("audioInputFrames", by: Int64(data.count / bytesPerFrame))
        let displaced = max(0, pending.count + data.count - limit)
        if displaced > 0 { telemetry.count("audioBufferDroppedFrames", by: Int64(displaced / bytesPerFrame)) }
        pending.append(data.suffix(limit))
        if pending.count > limit { pending.removeFirst(pending.count - limit) }
    }

    func start(at origin: CMTime, queue: DispatchQueue, input: AVAssetWriterInput) {
        guard timer == nil else { return }
        let clockStart = DispatchTime.now()
        let source = DispatchSource.makeTimerSource(queue: queue)
        source.schedule(deadline: clockStart + .milliseconds(20), repeating: .milliseconds(20))
        source.setEventHandler { [weak self] in
            guard let self else { return }
            let elapsed = DispatchTime.now().uptimeNanoseconds - clockStart.uptimeNanoseconds
            let due = Int64(elapsed / 20_000_000)
            // A long stall must not queue seconds of old sound behind live video.
            let restart = max(self.nextBlock, due - Int64(self.maxBlocks))
            if restart > self.nextBlock { self.telemetry.count("audioClockSkippedBlocks", by: restart - self.nextBlock) }
            self.nextBlock = restart
            while self.nextBlock < due {
                let pts = CMTimeAdd(origin, CMTime(value: self.nextBlock * Int64(self.framesPerBlock),
                                                   timescale: self.rate))
                self.writeBlock(at: pts, input: input)
                self.nextBlock += 1
            }
        }
        timer = source
        source.resume()
    }

    func stop() {
        timer?.cancel()
        timer = nil
        pending.removeAll()
        nextBlock = 0
    }

    private func writeBlock(at pts: CMTime, input: AVAssetWriterInput) {
        let length = framesPerBlock * bytesPerFrame
        let available = min(pending.count, length)
        defer { pending.removeFirst(available) }
        guard input.isReadyForMoreMediaData else { telemetry.count("audioBackpressureBlocks"); return }
        if available < length { telemetry.count("audioSilenceFrames", by: Int64((length - available) / bytesPerFrame)) }
        // Start with silence so holds, empty playlists and web underruns carry audio timestamps.
        var pcm = Data(count: length)
        pcm.replaceSubrange(0..<available, with: pending.prefix(available))

        var memory: CMBlockBuffer?
        let created = CMBlockBufferCreateWithMemoryBlock(allocator: kCFAllocatorDefault,
            memoryBlock: nil, blockLength: length, blockAllocator: kCFAllocatorDefault,
            customBlockSource: nil, offsetToData: 0, dataLength: length, flags: 0,
            blockBufferOut: &memory)
        guard created == noErr, let memory else { fail("Cannot allocate programme PCM (\(created))") }
        let copied = pcm.withUnsafeBytes { (bytes: UnsafeRawBufferPointer) in
            CMBlockBufferReplaceDataBytes(with: bytes.baseAddress!, blockBuffer: memory,
                                           offsetIntoDestination: 0, dataLength: length)
        }
        guard copied == noErr else { fail("Cannot copy programme PCM (\(copied))") }
        var timing = CMSampleTimingInfo(duration: CMTime(value: 1, timescale: rate),
                                       presentationTimeStamp: pts, decodeTimeStamp: .invalid)
        var frameSize = bytesPerFrame
        var sample: CMSampleBuffer?
        let status = CMSampleBufferCreateReady(allocator: kCFAllocatorDefault, dataBuffer: memory,
            formatDescription: format, sampleCount: framesPerBlock, sampleTimingEntryCount: 1,
            sampleTimingArray: &timing, sampleSizeEntryCount: 1, sampleSizeArray: &frameSize,
            sampleBufferOut: &sample)
        guard status == noErr, let sample else { fail("Cannot timestamp programme PCM (\(status))") }
        guard input.append(sample) else {
            telemetry.count("audioEncodeFailures")
            telemetry.publish()
            fail("Could not encode programme audio")
        }
        telemetry.count("audioBlocks")
    }
}
