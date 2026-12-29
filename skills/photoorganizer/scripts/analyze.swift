// Read image paths from stdin, one per line, and print one JSON object per
// image with Apple Vision scores. Everything runs on this Mac.
import Foundation
import ImageIO
import Vision

let workers = Int(CommandLine.arguments.dropFirst().first ?? "") ?? 6
let lock = NSLock()

func emit(_ object: [String: Any]) {
    let data = try! JSONSerialization.data(withJSONObject: object)
    lock.lock()
    FileHandle.standardOutput.write(data + Data([10]))
    lock.unlock()
}

func analyze(_ path: String) throws -> [String: Any] {
    var out: [String: Any] = ["path": path]
    let url = URL(fileURLWithPath: path) as CFURL
    // Downsample to 1024 px with the EXIF rotation applied.
    let options: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceThumbnailMaxPixelSize: 1024,
    ]
    guard let source = CGImageSourceCreateWithURL(url, nil),
          let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
    else { throw NSError(domain: "cannot decode image", code: 1) }

    let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any] ?? [:]
    out["width"] = props[kCGImagePropertyPixelWidth]
    out["height"] = props[kCGImagePropertyPixelHeight]
    if let exif = props[kCGImagePropertyExifDictionary] as? [CFString: Any] {
        out["taken"] = exif[kCGImagePropertyExifDateTimeOriginal]
    }

    let scores = VNCalculateImageAestheticsScoresRequest()
    let labels = VNClassifyImageRequest()
    let print_ = VNGenerateImageFeaturePrintRequest()
    let faces = VNDetectFaceCaptureQualityRequest()
    try VNImageRequestHandler(cgImage: image).perform([scores, labels, print_, faces])

    if let s = scores.results?.first {
        out["aesthetic"] = s.overallScore
        out["utility"] = s.isUtility
    }
    out["labels"] = Dictionary(
        (labels.results ?? []).filter { $0.confidence >= 0.2 }
            .map { ($0.identifier, Double($0.confidence)) },
        uniquingKeysWith: max)
    out["faces"] = faces.results?.count ?? 0
    out["face_quality"] = faces.results?.compactMap { $0.faceCaptureQuality }.min()
    out["print"] = print_.results?.first?.data.base64EncodedString()
    return out
}

let queue = OperationQueue()
queue.maxConcurrentOperationCount = workers
while let path = readLine() {
    queue.addOperation {
        autoreleasepool {
            do { emit(try analyze(path)) }
            catch { emit(["path": path, "error": "\(error)"]) }
        }
    }
}
queue.waitUntilAllOperationsAreFinished()
