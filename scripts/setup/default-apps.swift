// Prints the app macOS opens each URL scheme or file type with, as LaunchServices answers now. Its preferences file
// takes a change later, so only this shows a change just made.
//   default-apps "scheme http" "type public.json all"   prints {"scheme http": "com.brave.Browser", ...}
// A key macOS has no app for is left out.
//   default-apps set "scheme http" com.brave.Browser    asks macOS to open http links with Brave
// Since macOS 26, macOS shows the person at the Mac a dialog for each such change and answers only once they do: set
// exits 0 when they confirm it, and 3 when macOS reports it was not confirmed.
import AppKit
import UniformTypeIdentifiers

let notConfirmed: Int32 = 3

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

func ask(_ change: @escaping @Sendable () async throws -> Void) -> Never {
    Task {
        do {
            try await change()
            exit(0)
        } catch {
            let reason = error as NSError
            FileHandle.standardError.write(Data("\(reason.localizedDescription) (\(reason.domain) \(reason.code))\n".utf8))
            exit(notConfirmed)
        }
    }
    RunLoop.main.run()
    fail("default-apps: macOS never answered")
}

func setDefault(_ key: String, to bundleIdentifier: String) -> Never {
    guard let app = NSWorkspace.shared.urlForApplication(withBundleIdentifier: bundleIdentifier) else {
        fail("default-apps: no app on this Mac is \(bundleIdentifier)")
    }
    let words = key.split(separator: " ").map(String.init)
    switch (words.first, words.count) {
    case ("scheme", 2):
        let scheme = words[1]
        ask { try await NSWorkspace.shared.setDefaultApplication(at: app, toOpenURLsWithScheme: scheme) }
    case ("type", 3) where words[2] == "all":
        guard let type = UTType(words[1]) else {
            fail("default-apps: macOS knows no type \(words[1])")
        }
        ask { try await NSWorkspace.shared.setDefaultApplication(at: app, toOpen: type) }
    default:
        fail("default-apps: set takes \"scheme NAME\" or \"type UTI all\", not \(key)")
    }
}

let arguments = Array(CommandLine.arguments.dropFirst())
if arguments.first == "set" {
    guard arguments.count == 3 else {
        fail("usage: default-apps set KEY BUNDLE_ID")
    }
    setDefault(arguments[1], to: arguments[2])
}

var answers: [String: String] = [:]
for key in arguments {
    if let app = appOpening(key), let bundleIdentifier = Bundle(url: app)?.bundleIdentifier {
        answers[key] = bundleIdentifier
    }
}
guard let json = try? JSONSerialization.data(withJSONObject: answers, options: [.sortedKeys]) else {
    fail("default-apps: could not write the answers as JSON")
}
FileHandle.standardOutput.write(json)
FileHandle.standardOutput.write(Data("\n".utf8))
