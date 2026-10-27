// What each part of a photo is (sky, tree, grass, dirt, water...), using
// Apple's DETR scene model (Core ML, on-device). For the Masks tab.
//
// Usage: scene MODEL.mlpackage PREVIEW.jpg OUT.png
// Writes the model's 448 x 448 label map as a grayscale PNG (each pixel is a
// label number; segments.py has the names) and prints the labels found.
// The whole photo is squeezed to a square (nothing cropped); segments.py
// stretches the map back. The model is compiled on first use and kept next
// to it as .mlmodelc.
import CoreImage
import CoreML
import Foundation
import ImageIO
import UniformTypeIdentifiers
import Vision

let args = CommandLine.arguments
guard args.count == 4 else {
    FileHandle.standardError.write("usage: scene MODEL.mlpackage PREVIEW.jpg OUT.png\n".data(using: .utf8)!)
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
let req = VNCoreMLRequest(model: model)
req.imageCropAndScaleOption = .scaleFill
try VNImageRequestHandler(ciImage: img, options: [:]).perform([req])
guard let obs = req.results?.first as? VNCoreMLFeatureValueObservation,
      let arr = obs.featureValue.multiArrayValue, arr.shape.count == 2 else {
    FileHandle.standardError.write("no labels\n".data(using: .utf8)!)
    exit(1)
}
let h = arr.shape[0].intValue, w = arr.shape[1].intValue
var bytes = [UInt8](repeating: 0, count: w * h)
var seen = Set<Int>()
let p = arr.dataPointer.bindMemory(to: Int32.self, capacity: w * h)
let s0 = arr.strides[0].intValue, s1 = arr.strides[1].intValue
for y in 0..<h {
    for x in 0..<w {
        let v = Int(p[y * s0 + x * s1])
        bytes[y * w + x] = UInt8(clamping: v)
        seen.insert(v)
    }
}
let gray = CGColorSpaceCreateDeviceGray()
guard let cg = bytes.withUnsafeMutableBytes({ b -> CGImage? in
          CGContext(data: b.baseAddress, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w,
                    space: gray, bitmapInfo: CGImageAlphaInfo.none.rawValue)?.makeImage() }),
      let dest = CGImageDestinationCreateWithURL(URL(fileURLWithPath: args[3]) as CFURL, UTType.png.identifier as CFString, 1, nil)
else { exit(1) }
CGImageDestinationAddImage(dest, cg, nil)
guard CGImageDestinationFinalize(dest) else { exit(1) }
print("{\"labels\": \(seen.sorted())}")
