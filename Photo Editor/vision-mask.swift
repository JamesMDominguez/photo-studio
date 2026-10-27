// Finds the people in a photo with Apple's on-device Vision framework.
//
// Usage: vision-mask PREVIEW.jpg MASK.png FACES.json
// Writes a grayscale mask the same size as the preview (white = person)
// and a small JSON file with each face's quality score.
import CoreImage
import Foundation
import ImageIO
import UniformTypeIdentifiers
import Vision

let args = CommandLine.arguments
guard args.count == 4 else {
    FileHandle.standardError.write("usage: vision-mask PREVIEW.jpg MASK.png FACES.json\n".data(using: .utf8)!)
    exit(2)
}
let inURL = URL(fileURLWithPath: args[1])
let maskURL = URL(fileURLWithPath: args[2])
let facesURL = URL(fileURLWithPath: args[3])

guard let img = CIImage(contentsOf: inURL, options: [.applyOrientationProperty: true]) else {
    FileHandle.standardError.write("can't read \(args[1])\n".data(using: .utf8)!)
    exit(1)
}
let W = Int(img.extent.width), H = Int(img.extent.height)

let seg = VNGeneratePersonSegmentationRequest()
seg.qualityLevel = .accurate
let faces = VNDetectFaceCaptureQualityRequest()
try VNImageRequestHandler(ciImage: img, options: [:]).perform([seg, faces])

// Scale the mask to exactly the preview's size.
let ctx = CIContext(options: [.workingColorSpace: NSNull()])
var maskImage = CIImage(color: .black).cropped(to: CGRect(x: 0, y: 0, width: W, height: H))
if let buf = seg.results?.first?.pixelBuffer {
    let m = CIImage(cvPixelBuffer: buf)
    maskImage = m.transformed(by: CGAffineTransform(
        scaleX: CGFloat(W) / m.extent.width, y: CGFloat(H) / m.extent.height))
}
let gray = CGColorSpaceCreateDeviceGray()
guard let cg = ctx.createCGImage(maskImage, from: CGRect(x: 0, y: 0, width: W, height: H),
                                 format: .L8, colorSpace: gray),
      let dest = CGImageDestinationCreateWithURL(maskURL as CFURL, UTType.png.identifier as CFString, 1, nil)
else { exit(1) }
CGImageDestinationAddImage(dest, cg, nil)
guard CGImageDestinationFinalize(dest) else { exit(1) }

// Face boxes use Vision's coordinates (0..1, origin bottom-left).
let list: [[String: Any]] = (faces.results ?? []).map { f in
    let b = f.boundingBox
    return ["quality": f.faceCaptureQuality.map { Double($0) } ?? -1,
            "box": [Double(b.minX), Double(1 - b.maxY), Double(b.width), Double(b.height)]]
}
let json = try JSONSerialization.data(withJSONObject: ["width": W, "height": H, "faces": list])
try json.write(to: facesURL)
