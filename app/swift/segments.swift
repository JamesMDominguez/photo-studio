// Outlines for the Masks tab, using Apple's on-device Vision framework.
//
// Usage: segments PREVIEW.jpg OUT_PREFIX
// Writes grayscale PNGs the same size as the preview (white = selected):
//   OUT_PREFIX.subject.png        the main subject(s), people or not
//   OUT_PREFIX.person1.png, ...   each person on their own (Vision finds up to 4)
// and prints {"persons": N, "subject": true|false}.
import CoreImage
import Foundation
import ImageIO
import UniformTypeIdentifiers
import Vision

let args = CommandLine.arguments
guard args.count == 3 else {
    FileHandle.standardError.write("usage: segments PREVIEW.jpg OUT_PREFIX\n".data(using: .utf8)!)
    exit(2)
}
guard let img = CIImage(contentsOf: URL(fileURLWithPath: args[1]), options: [.applyOrientationProperty: true]) else {
    FileHandle.standardError.write("can't read \(args[1])\n".data(using: .utf8)!)
    exit(1)
}
let prefix = args[2]
let W = Int(img.extent.width), H = Int(img.extent.height)
let ctx = CIContext(options: [.workingColorSpace: NSNull()])
let gray = CGColorSpaceCreateDeviceGray()

func save(_ buf: CVPixelBuffer, _ path: String) -> Bool {
    let m = CIImage(cvPixelBuffer: buf)
    let scaled = m.transformed(by: CGAffineTransform(scaleX: CGFloat(W) / m.extent.width, y: CGFloat(H) / m.extent.height))
    guard let cg = ctx.createCGImage(scaled, from: CGRect(x: 0, y: 0, width: W, height: H), format: .L8, colorSpace: gray),
          let dest = CGImageDestinationCreateWithURL(URL(fileURLWithPath: path) as CFURL, UTType.png.identifier as CFString, 1, nil)
    else { return false }
    CGImageDestinationAddImage(dest, cg, nil)
    return CGImageDestinationFinalize(dest)
}

let handler = VNImageRequestHandler(ciImage: img, options: [:])
let subject = VNGenerateForegroundInstanceMaskRequest()
let persons = VNGeneratePersonInstanceMaskRequest()
try handler.perform([subject, persons])

var hasSubject = false
if let obs = subject.results?.first, !obs.allInstances.isEmpty,
   let buf = try? obs.generateScaledMaskForImage(forInstances: obs.allInstances, from: handler) {
    hasSubject = save(buf, "\(prefix).subject.png")
}
var n = 0
if let obs = persons.results?.first {
    for i in obs.allInstances.sorted() {
        if let buf = try? obs.generateScaledMaskForImage(forInstances: IndexSet(integer: i), from: handler),
           save(buf, "\(prefix).person\(n + 1).png") {
            n += 1
        }
    }
}
print("{\"persons\": \(n), \"subject\": \(hasSubject)}")
