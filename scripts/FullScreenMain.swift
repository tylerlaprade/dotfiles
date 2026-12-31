import ApplicationServices
import Foundation

@main
enum FullScreenMain {
    static func main() {
        let trusted = AXIsProcessTrusted()
        if CommandLine.arguments.dropFirst().elementsEqual(["check"]) {
            print(trusted ? "authorized" : "denied")
            return
        }
        guard CommandLine.arguments.dropFirst().elementsEqual(["watch"]) else { exit(EX_USAGE) }
        guard trusted else {
            FileHandle.standardError.write(Data("Full Screen needs Accessibility in System Settings > Privacy & Security.\n".utf8))
            exit(EX_NOPERM)
        }
        guard AXUIElementSetMessagingTimeout(AXUIElementCreateSystemWide(), 0.1) == .success else {
            exit(EX_UNAVAILABLE)
        }
        FullScreen().run()
    }
}
