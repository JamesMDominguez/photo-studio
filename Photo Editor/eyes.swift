// Measures how open each person's eyes are, using Apple's on-device Vision.
//
// Usage: eyes PHOTO.jpg [PHOTO.jpg ...]
// Prints one JSON line per photo:
//   {"file": ..., "width": W, "height": H,
//    "faces": [{"box": [x, y, w, h] (0..1, top-left origin), "quality": q,
//               "left": l, "right": r}]}
// "left"/"right" are eye openness: eye height / eye width from the eye
// outline, in real pixels (about 0.25-0.4 open, under ~0.15 closed).
import CoreImage
import Foundation
import Vision

func openness(_ region: VNFaceLandmarkRegion2D?, _ size: CGSize) -> Double {
    guard let r = region else { return -1 }
    let pts = r.pointsInImage(imageSize: size)
    guard pts.count > 2 else { return -1 }
    let xs = pts.map { $0.x }, ys = pts.map { $0.y }
    let w = xs.max()! - xs.min()!, h = ys.max()! - ys.min()!
    return w > 0 ? Double(h / w) : -1
}

for path in CommandLine.arguments.dropFirst() {
    autoreleasepool {
        let url = URL(fileURLWithPath: path)
        guard let img = CIImage(contentsOf: url, options: [.applyOrientationProperty: true]) else {
            print("{\"file\": \"\(path)\", \"error\": \"unreadable\"}")
            return
        }
        let size = img.extent.size
        let quality = VNDetectFaceCaptureQualityRequest()
        let marks = VNDetectFaceLandmarksRequest()
        do {
            try VNImageRequestHandler(ciImage: img, options: [:]).perform([quality, marks])
        } catch {
            print("{\"file\": \"\(path)\", \"error\": \"vision failed\"}")
            return
        }
        let qs = quality.results ?? []
        var faces: [[String: Any]] = []
        for f in marks.results ?? [] {
            let b = f.boundingBox
            // Match the quality score by the closest face box.
            let q = qs.min(by: { hypot($0.boundingBox.midX - b.midX, $0.boundingBox.midY - b.midY)
                                 < hypot($1.boundingBox.midX - b.midX, $1.boundingBox.midY - b.midY) })
            faces.append([
                "box": [Double(b.minX), Double(1 - b.maxY), Double(b.width), Double(b.height)],
                "quality": q?.faceCaptureQuality.map { Double($0) } ?? -1,
                "left": openness(f.landmarks?.leftEye, size),
                "right": openness(f.landmarks?.rightEye, size),
            ])
        }
        let obj: [String: Any] = ["file": path, "width": Int(size.width), "height": Int(size.height), "faces": faces]
        if let data = try? JSONSerialization.data(withJSONObject: obj), let s = String(data: data, encoding: .utf8) {
            print(s)
        }
    }
}
