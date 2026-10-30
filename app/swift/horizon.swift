// Finds how tilted each photo's horizon is, using Apple's on-device Vision.
//
// Usage: horizon PHOTO.jpg [PHOTO.jpg ...]
// Prints one JSON line per photo:
//   {"file": ..., "angle": a}   a in degrees, the horizon's tilt (positive:
//                                the right side is higher); no "angle" when
//                                Vision finds no horizon.
import CoreImage
import Foundation
import Vision

for path in CommandLine.arguments.dropFirst() {
    autoreleasepool {
        let url = URL(fileURLWithPath: path)
        guard let img = CIImage(contentsOf: url, options: [.applyOrientationProperty: true]) else {
            print("{\"file\": \"\(path)\", \"error\": \"unreadable\"}")
            return
        }
        let req = VNDetectHorizonRequest()
        do {
            try VNImageRequestHandler(ciImage: img, options: [:]).perform([req])
        } catch {
            print("{\"file\": \"\(path)\", \"error\": \"vision failed\"}")
            return
        }
        var obj: [String: Any] = ["file": path]
        if let h = req.results?.first {
            obj["angle"] = Double(h.angle) * 180 / Double.pi
        }
        if let data = try? JSONSerialization.data(withJSONObject: obj), let s = String(data: data, encoding: .utf8) {
            print(s)
        }
    }
}
