// How appealing each photo is, using Apple's on-device Vision photo scoring
// (the same kind of score Photos uses for Memories and featured photos).
//
// Usage: aesthetics PHOTO.jpg [PHOTO.jpg ...]
// Prints one JSON line per photo: {"file": ..., "score": s, "utility": u}
// "score" is -1 (poor) .. 1 (great): composition, light, focus, expressions.
// "utility" is true for snapshots of things rather than moments (receipts,
// screenshots, test shots).
import Foundation
import Vision

@main
struct Aesthetics {
    static func main() async {
        let req = CalculateImageAestheticsScoresRequest()
        for path in CommandLine.arguments.dropFirst() {
            var obj: [String: Any] = ["file": path]
            do {
                let r = try await req.perform(on: URL(fileURLWithPath: path))
                obj["score"] = (Double(r.overallScore) * 1000).rounded() / 1000
                obj["utility"] = r.isUtility
            } catch {
                obj["error"] = "vision failed"
            }
            if let data = try? JSONSerialization.data(withJSONObject: obj), let s = String(data: data, encoding: .utf8) {
                print(s)
                fflush(stdout)
            }
        }
    }
}
