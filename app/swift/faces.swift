// Finds each face in a photo and makes two "fingerprints" for it, using
// Apple's on-device Vision, so the same person can be matched across photos.
//
// Usage: faces PHOTO.jpg [PHOTO.jpg ...]
// Prints one JSON line per photo:
//   {"file": ..., "faces": [{"box": [x, y, w, h] (0..1, top-left origin),
//                            "quality": q, "face": [...], "body": [...]}],
//    "people": [{"box": [x, y, w, h], "print": [...]}]}
// "face" fingerprints the head; "body" fingerprints the clothes just below it
// (people keep the same outfit through a shoot, which helps tell them apart).
// "people" are whole bodies, found even when the face is turned away or too
// small, with a fingerprint of the whole figure (mostly the outfit).
import CoreImage
import Foundation
import Vision

let context = CIContext(options: [.useSoftwareRenderer: false])

func fingerprint(_ img: CIImage, _ rect: CGRect) -> [Float]? {
    let r = rect.intersection(img.extent)
    guard r.width > 8, r.height > 8 else { return nil }
    let side: CGFloat = 256
    let crop = img.cropped(to: r)
        .transformed(by: CGAffineTransform(translationX: -r.minX, y: -r.minY))
        .transformed(by: CGAffineTransform(scaleX: side / r.width, y: side / r.height))
    guard let cg = context.createCGImage(crop, from: CGRect(x: 0, y: 0, width: side, height: side)) else { return nil }
    let req = VNGenerateImageFeaturePrintRequest()
    do { try VNImageRequestHandler(cgImage: cg, options: [:]).perform([req]) } catch { return nil }
    guard let obs = req.results?.first as? VNFeaturePrintObservation,
          obs.elementType == .float else { return nil }
    return obs.data.withUnsafeBytes { Array($0.bindMemory(to: Float.self)) }
}

func short(_ v: [Float]?) -> [Double] {
    (v ?? []).map { (Double($0) * 1000).rounded() / 1000 }
}

for path in CommandLine.arguments.dropFirst() {
    autoreleasepool {
        let url = URL(fileURLWithPath: path)
        guard let full = CIImage(contentsOf: url, options: [.applyOrientationProperty: true]) else {
            print("{\"file\": \"\(path)\", \"error\": \"unreadable\"}")
            return
        }
        // Find faces on a smaller copy (fast), fingerprint them on the full photo (sharp).
        let W = full.extent.width, H = full.extent.height
        let scale = min(1, 2400 / max(W, H))
        let small = full.transformed(by: CGAffineTransform(scaleX: scale, y: scale))
        let quality = VNDetectFaceCaptureQualityRequest()
        let humans = VNDetectHumanRectanglesRequest()
        humans.upperBodyOnly = false
        do {
            try VNImageRequestHandler(ciImage: small, options: [:]).perform([quality, humans])
        } catch {
            print("{\"file\": \"\(path)\", \"error\": \"vision failed\"}")
            return
        }
        var faces: [[String: Any]] = []
        for f in quality.results ?? [] {
            let b = f.boundingBox  // 0..1, bottom-left origin
            let fw = b.width * W, fh = b.height * H
            let cx = b.midX * W, cy = b.midY * H
            let head = CGRect(x: cx - fw * 0.7, y: cy - fh * 0.7, width: fw * 1.4, height: fh * 1.4)
            let body = CGRect(x: cx - fw * 1.1, y: b.minY * H - fh * 2.2, width: fw * 2.2, height: fh * 2.0)
            faces.append([
                "box": [Double(b.minX), Double(1 - b.maxY), Double(b.width), Double(b.height)],
                "quality": f.faceCaptureQuality.map { Double($0) } ?? -1,
                "face": short(fingerprint(full, head)),
                "body": short(fingerprint(full, body)),
            ])
        }
        var bodies: [[String: Any]] = []
        for h in humans.results ?? [] {
            let b = h.boundingBox
            bodies.append([
                "box": [Double(b.minX), Double(1 - b.maxY), Double(b.width), Double(b.height)],
                "print": short(fingerprint(full, CGRect(x: b.minX * W, y: b.minY * H, width: b.width * W, height: b.height * H))),
            ])
        }
        let obj: [String: Any] = ["file": path, "faces": faces, "people": bodies]
        if let data = try? JSONSerialization.data(withJSONObject: obj), let s = String(data: data, encoding: .utf8) {
            print(s)
        }
    }
}
