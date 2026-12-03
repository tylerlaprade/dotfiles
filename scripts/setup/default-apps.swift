// Prints the app macOS opens each URL scheme or file type with, as LaunchServices answers now. Its preferences file
// takes a change later, so only this shows a change just made.
//   default-apps "scheme http" "type public.json all"   prints {"scheme http": "com.brave.Browser", ...}
// A key macOS has no app for is left out.
import AppKit
import UniformTypeIdentifiers

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

func appOpening(_ key: String) -> URL? {
    let words = key.split(separator: " ").map(String.init)
    guard words.count >= 2 else {
        fail("default-apps: \(key) is neither \"scheme NAME\" nor \"type UTI ROLE\"")
    }
    switch words[0] {
    case "scheme":
        return URL(string: "\(words[1]):").flatMap { NSWorkspace.shared.urlForApplication(toOpen: $0) }
    case "type":
        return UTType(words[1]).flatMap { NSWorkspace.shared.urlForApplication(toOpen: $0) }
    default:
        fail("default-apps: \(key) is neither \"scheme NAME\" nor \"type UTI ROLE\"")
    }
}

var answers: [String: String] = [:]
for key in CommandLine.arguments.dropFirst() {
    if let app = appOpening(key), let bundleIdentifier = Bundle(url: app)?.bundleIdentifier {
        answers[key] = bundleIdentifier
    }
}
guard let json = try? JSONSerialization.data(withJSONObject: answers, options: [.sortedKeys]) else {
    fail("default-apps: could not write the answers as JSON")
}
FileHandle.standardOutput.write(json)
FileHandle.standardOutput.write(Data("\n".utf8))
