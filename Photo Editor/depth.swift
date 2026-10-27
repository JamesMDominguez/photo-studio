// Depth for Lens blur, using Apple's Depth Anything V2 (Core ML, on-device).
//
// Usage: depth MODEL.mlpackage PREVIEW.jpg OUT.png
// Writes a grayscale PNG the size of the preview: white = near, black = far
// (the model's relative closeness, stretched to 0..255 for this photo).
// The model is compiled on first use and kept next to it as .mlmodelc.
import CoreImage
import CoreML
import Foundation
import ImageIO
import UniformTypeIdentifiers
import Vision

let args = CommandLine.arguments
guard args.count == 4 else {
    FileHandle.standardError.write("usage: depth MODEL.mlpackage PREVIEW.jpg OUT.png\n".data(using: .utf8)!)
    exit(2)
}
let pkg = URL(fileURLWithPath: args[1])
let compiled = pkg.deletingPathExtension().appendingPathExtension("mlmodelc")
if !FileManager.default.fileExists(atPath: compiled.path) {
    let tmp = try MLModel.compileModel(at: pkg)
    try? FileManager.default.removeItem(at: compiled)
    try FileManager.default.moveItem(at: tmp, to: compiled)
}
let config = MLModelConfiguration()
config.computeUnits = .cpuAndNeuralEngine
let model = try VNCoreMLModel(for: MLModel(contentsOf: compiled, configuration: config))

guard let img = CIImage(contentsOf: URL(fileURLWithPath: args[2]), options: [.applyOrientationProperty: true]) else {
    FileHandle.standardError.write("can't read \(args[2])\n".data(using: .utf8)!)
    exit(1)
}
let W = Int(img.extent.width), H = Int(img.extent.height)
let req = VNCoreMLRequest(model: model)
req.imageCropAndScaleOption = .scaleFill
try VNImageRequestHandler(ciImage: img, options: [:]).perform([req])
guard let obs = req.results?.first as? VNPixelBufferObservation else {
    FileHandle.standardError.write("no depth\n".data(using: .utf8)!)
    exit(1)
}

// Read the model's output as floats, whatever its pixel format.
let buf = obs.pixelBuffer
let ctx = CIContext(options: [.workingColorSpace: NSNull(), .outputColorSpace: NSNull()])
let dm = CIImage(cvPixelBuffer: buf)
let dw = Int(dm.extent.width), dh = Int(dm.extent.height)
var vals = [Float](repeating: 0, count: dw * dh * 4)
ctx.render(dm, toBitmap: &vals, rowBytes: dw * 16, bounds: dm.extent, format: .RGBAf, colorSpace: nil)
var d = (0..<(dw * dh)).map { vals[$0 * 4] }
// Stretch to 0..1 between the 1st and 99th percentiles (ignores a few stray pixels).
let sorted = d.sorted()
let lo = sorted[sorted.count / 100], hi = sorted[sorted.count * 99 / 100]
d = d.map { max(0, min(1, ($0 - lo) / max(hi - lo, 1e-6))) }
var bytes = d.map { UInt8(($0 * 255).rounded()) }

// Scale to the preview's size and save.
let gray = CGColorSpaceCreateDeviceGray()
let small = bytes.withUnsafeMutableBytes { p -> CGImage? in
    CGContext(data: p.baseAddress, width: dw, height: dh, bitsPerComponent: 8, bytesPerRow: dw,
              space: gray, bitmapInfo: CGImageAlphaInfo.none.rawValue)?.makeImage()
}
guard let small,
      let big = CGContext(data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W,
                          space: gray, bitmapInfo: CGImageAlphaInfo.none.rawValue) else { exit(1) }
big.interpolationQuality = .high
big.draw(small, in: CGRect(x: 0, y: 0, width: W, height: H))
guard let out = big.makeImage(),
      let dest = CGImageDestinationCreateWithURL(URL(fileURLWithPath: args[3]) as CFURL, UTType.png.identifier as CFString, 1, nil)
else { exit(1) }
CGImageDestinationAddImage(dest, out, nil)
exit(CGImageDestinationFinalize(dest) ? 0 : 1)
