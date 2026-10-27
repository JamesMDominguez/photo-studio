// Face parts for the Masks tab's Portrait areas, using Apple's on-device Vision.
//
// Usage: landmarks PREVIEW.jpg ['[[x, y, w, h], ...]']
// The optional boxes (0..1, top-left origin) are faces already found elsewhere
// (people.json); Vision's own face finder misses some turned or small faces,
// and is asked to measure those too.
// Prints {"width": W, "height": H, "faces": [{"box": [x, y, w, h] (0..1, top-left origin),
//         "contour": [[x, y], ...], "leftEye": ..., "rightEye": ..., "leftBrow": ...,
//         "rightBrow": ..., "outerLips": ..., "innerLips": ..., "nose": ...}]}
// with points in preview pixels, top-left origin.
import CoreImage
import Foundation
import Vision

guard (2...3).contains(CommandLine.arguments.count),
      let img = CIImage(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]), options: [.applyOrientationProperty: true])
else {
    FileHandle.standardError.write("usage: landmarks PREVIEW.jpg\n".data(using: .utf8)!)
    exit(2)
}
let size = img.extent.size
let handler = VNImageRequestHandler(ciImage: img, options: [:])
let found = VNDetectFaceRectanglesRequest()
try handler.perform([found])
var faceObs = found.results ?? []
if CommandLine.arguments.count == 3,
   let boxes = try? JSONSerialization.jsonObject(with: CommandLine.arguments[2].data(using: .utf8)!) as? [[Double]] {
    for b in boxes where b.count == 4 {
        let r = CGRect(x: b[0], y: 1 - b[1] - b[3], width: b[2], height: b[3])   // Vision is bottom-left
        let seen = faceObs.contains { hypot($0.boundingBox.midX - r.midX, $0.boundingBox.midY - r.midY) < max(r.width, r.height) * 0.6 }
        if !seen { faceObs.append(VNFaceObservation(boundingBox: r)) }
    }
}
let marks = VNDetectFaceLandmarksRequest()
marks.constellation = .constellation76Points
marks.inputFaceObservations = faceObs
try handler.perform([marks])

func pts(_ r: VNFaceLandmarkRegion2D?) -> [[Double]] {
    (r?.pointsInImage(imageSize: size) ?? []).map { [Double($0.x), Double(size.height - $0.y)] }
}

var faces: [[String: Any]] = []
for f in marks.results ?? [] {
    guard let l = f.landmarks else { continue }
    let b = f.boundingBox
    faces.append([
        "box": [Double(b.minX), Double(1 - b.maxY), Double(b.width), Double(b.height)],
        "contour": pts(l.faceContour), "leftEye": pts(l.leftEye), "rightEye": pts(l.rightEye),
        "leftBrow": pts(l.leftEyebrow), "rightBrow": pts(l.rightEyebrow),
        "outerLips": pts(l.outerLips), "innerLips": pts(l.innerLips), "nose": pts(l.nose),
    ])
}
let obj: [String: Any] = ["width": Int(size.width), "height": Int(size.height), "faces": faces]
let data = try JSONSerialization.data(withJSONObject: obj)
print(String(data: data, encoding: .utf8)!)
