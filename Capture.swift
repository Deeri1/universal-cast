import Foundation
import ScreenCaptureKit
import AVFoundation
import UniformTypeIdentifiers
import VideoToolbox

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

final class Capture: NSObject, SCStreamOutput, SCStreamDelegate, AVAssetWriterDelegate {
    let queue = DispatchQueue(label: "UniversalCast.capture")
    let writer = AVAssetWriter(contentType: .mpeg4Movie)
    let video: AVAssetWriterInput
    let audio: AVAssetWriterInput
    let frames: AVAssetWriterInputPixelBufferAdaptor
    var image: CVPixelBuffer?
    var start: CMTime?
    var timer: DispatchSourceTimer?
    var stream: SCStream?

    let fps: Int32

    init(width: Int, height: Int, fps: Int32, segmentFrames: Int) {
        self.fps = fps
        video = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264,
            AVVideoWidthKey: width, AVVideoHeightKey: height,
            AVVideoEncoderSpecificationKey: [
                kVTVideoEncoderSpecification_RequireHardwareAcceleratedVideoEncoder as String: true],
            AVVideoCompressionPropertiesKey: [
                AVVideoAverageBitRateKey: fps == 60 ? 5000000 : 2400000,
                AVVideoMaxKeyFrameIntervalKey: segmentFrames,
                AVVideoAllowFrameReorderingKey: false,
                AVVideoExpectedSourceFrameRateKey: Int(fps),
                AVVideoProfileLevelKey: AVVideoProfileLevelH264MainAutoLevel]
        ])
        // Each 36 fps frame spans exactly 2,500 ticks on the MPEG-TS clock.
        if fps == 36 { video.mediaTimeScale = 90000 }
        frames = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: video,
                                                      sourcePixelBufferAttributes: nil)
        audio = AVAssetWriterInput(mediaType: .audio, outputSettings: [
            AVFormatIDKey: kAudioFormatMPEG4AAC, AVNumberOfChannelsKey: 2,
            AVSampleRateKey: 48000, AVEncoderBitRateKey: 128000])
        super.init()
        writer.outputFileTypeProfile = .mpeg4AppleHLS
        writer.preferredOutputSegmentInterval = CMTime(value: Int64(segmentFrames), timescale: fps)
        writer.delegate = self
        for input in [video, audio] {
            input.expectsMediaDataInRealTime = true
            writer.add(input)
        }
    }

    func assetWriter(_ writer: AVAssetWriter, didOutputSegmentData data: Data,
                     segmentType: AVAssetSegmentType) {
        do { try FileHandle.standardOutput.write(contentsOf: data) }
        catch { exit(0) }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        fail(error.localizedDescription)
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer,
                of type: SCStreamOutputType) {
        let pts = sample.presentationTimeStamp
        if type == .audio {
            if let start, pts >= start, audio.isReadyForMoreMediaData {
                if !audio.append(sample) { fail("Audio: \(String(describing: writer.error))") }
            }
            return
        }
        guard let buffer = sample.imageBuffer,
              let info = (CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                as? [[SCStreamFrameInfo: Any]])?.first,
              info[.status] as? Int == SCFrameStatus.complete.rawValue else { return }
        image = buffer
        guard start == nil else { return }
        start = pts
        writer.initialSegmentStartTime = pts
        guard writer.startWriting() else { fail("Encoder: \(String(describing: writer.error))") }
        writer.startSession(atSourceTime: pts)
        // Keep the live playlist advancing even when the desktop is stationary.
        let clock = DispatchSource.makeTimerSource(queue: queue)
        clock.schedule(deadline: .now(), repeating: 1.0 / Double(fps))
        let original = CommandLine.arguments.contains("--original")
        let origin = CMClockGetTime(CMClockGetHostTimeClock())
        var previous: Int64 = -1
        clock.setEventHandler { [self] in
            if writer.status == .failed { fail("Writer: \(String(describing: writer.error))") }
            if let image, video.isReadyForMoreMediaData {
                let now = CMClockGetTime(CMClockGetHostTimeClock())
                // v1.0 stamped every timer callback directly with the audio host clock.
                if original {
                    if !frames.append(image, withPresentationTime: now) {
                        fail("Video: \(String(describing: writer.error))")
                    }
                    return
                }
                // Quantize to frame boundaries without accumulating timer jitter.
                let tick = CMTimeConvertScale(now - origin, timescale: fps, method: .default).value
                guard tick > previous else { return }
                previous = tick
                if !frames.append(image, withPresentationTime: origin + CMTime(value: tick, timescale: fps)) {
                    fail("Video: \(String(describing: writer.error))")
                }
            }
        }
        timer = clock
        clock.resume()
    }
}

@main struct Main {
    static func main() async throws {
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let display = content.displays.first(where: { $0.displayID == CGMainDisplayID() })
            else { fail("Main screen unavailable") }
        let movie = CommandLine.arguments.contains("--movie")
        let balanced = CommandLine.arguments.contains("--balanced")
        let fps36 = CommandLine.arguments.contains("--fps36")
        let fps: Int32
        if movie { fps = 60 }
        else if fps36 { fps = 36 }
        else { fps = balanced ? 30 : 24 }
        let config = SCStreamConfiguration()
        // Keep 36 fps within the decoding budget of H.264 Level 3.1 receivers.
        let scale = min((fps36 ? 960.0 : 1280.0) / Double(display.width),
                        (fps36 ? 540.0 : 720.0) / Double(display.height))
        config.width = Int(Double(display.width) * scale / 2) * 2
        config.height = Int(Double(display.height) * scale / 2) * 2
        config.minimumFrameInterval = CMTime(value: 1, timescale: fps)
        config.pixelFormat = kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
        config.capturesAudio = true
        config.sampleRate = 48000
        config.channelCount = 2
        let args = CommandLine.arguments
        let senderPID = args.firstIndex(of: "--native").flatMap { index in
            args.indices.contains(index + 1) ? Int32(args[index + 1]) : nil
        }
        let frames = movie || balanced || fps36 || args.contains("--stable") || args.contains("--original") ? Int(fps) : 12
        let capture = Capture(width: config.width, height: config.height, fps: fps,
                              segmentFrames: senderPID == nil ? frames : 4)
        // Omit the dedicated Cast window to avoid a reflection of the desktop.
        let excluded = content.windows.filter { window in
            if let pid = senderPID { return window.owningApplication?.processID == pid }
            return false
        }
        let stream = SCStream(filter: SCContentFilter(display: display, excludingWindows: excluded),
                              configuration: config, delegate: capture)
        capture.stream = stream
        try stream.addStreamOutput(capture, type: .screen, sampleHandlerQueue: capture.queue)
        try stream.addStreamOutput(capture, type: .audio, sampleHandlerQueue: capture.queue)
        try await stream.startCapture()
        while true { try await Task.sleep(nanoseconds: 1_000_000_000) }
    }
}
