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

    init(width: Int, height: Int) {
        video = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264,
            AVVideoWidthKey: width, AVVideoHeightKey: height,
            AVVideoEncoderSpecificationKey: [
                kVTVideoEncoderSpecification_RequireHardwareAcceleratedVideoEncoder as String: true],
            AVVideoCompressionPropertiesKey: [
                AVVideoAverageBitRateKey: 2400000,
                AVVideoMaxKeyFrameIntervalKey: 24,
                AVVideoAllowFrameReorderingKey: false,
                AVVideoExpectedSourceFrameRateKey: 24,
                AVVideoProfileLevelKey: AVVideoProfileLevelH264MainAutoLevel]
        ])
        frames = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: video,
                                                      sourcePixelBufferAttributes: nil)
        audio = AVAssetWriterInput(mediaType: .audio, outputSettings: [
            AVFormatIDKey: kAudioFormatMPEG4AAC, AVNumberOfChannelsKey: 2,
            AVSampleRateKey: 48000, AVEncoderBitRateKey: 128000])
        super.init()
        writer.outputFileTypeProfile = .mpeg4AppleHLS
        writer.preferredOutputSegmentInterval = CMTime(seconds: 1, preferredTimescale: 600)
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
        clock.schedule(deadline: .now(), repeating: 1.0/24)
        clock.setEventHandler { [self] in
            if writer.status == .failed { fail("Writer: \(String(describing: writer.error))") }
            if let image, video.isReadyForMoreMediaData {
                let now = CMClockGetTime(CMClockGetHostTimeClock())
                if !frames.append(image, withPresentationTime: now) {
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
        let config = SCStreamConfiguration()
        let scale = min(1280.0 / Double(display.width), 720.0 / Double(display.height))
        config.width = Int(Double(display.width) * scale / 2) * 2
        config.height = Int(Double(display.height) * scale / 2) * 2
        config.minimumFrameInterval = CMTime(value: 1, timescale: 24)
        config.pixelFormat = kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange
        config.capturesAudio = true
        config.sampleRate = 48000
        config.channelCount = 2
        let capture = Capture(width: config.width, height: config.height)
        let stream = SCStream(filter: SCContentFilter(display: display, excludingWindows: []),
                              configuration: config, delegate: capture)
        capture.stream = stream
        try stream.addStreamOutput(capture, type: .screen, sampleHandlerQueue: capture.queue)
        try stream.addStreamOutput(capture, type: .audio, sampleHandlerQueue: capture.queue)
        try await stream.startCapture()
        while true { try await Task.sleep(nanoseconds: 1_000_000_000) }
    }
}
