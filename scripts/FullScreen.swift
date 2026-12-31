import AppKit
import ApplicationServices

struct FirstPresentation<Window: Hashable> {
    private var seen = Set<Window>()
    private var waiting = Set<Window>()

    var pending: Bool { !waiting.isEmpty }

    @discardableResult
    mutating func created(_ window: Window) -> Bool {
        if seen.insert(window).inserted {
            waiting.insert(window)
            return true
        }
        return false
    }

    mutating func destroyed(_ window: Window) {
        waiting.remove(window)
        seen.remove(window)
    }

    mutating func present(_ window: Window, when evaluate: () -> Presentation) -> Bool {
        guard waiting.contains(window) else { return false }
        switch evaluate() {
        case .waiting:
            return false
        case .skip:
            waiting.remove(window)
            return false
        case .enter:
            waiting.remove(window)
            return true
        }
    }
}

enum Presentation {
    case waiting
    case skip
    case enter
}

enum WindowPolicy {
    private static let excluded: Set<String> = [
        "com.apple.systempreferences", "com.apple.SecurityAgent", "com.apple.loginwindow",
        "com.apple.SystemProfiler", "com.apple.keychainaccess", "com.apple.Passwords",
        "com.apple.ScreenSharing", "com.apple.ScreenSaver.Engine", "com.apple.iphonesimulator",
        "com.mitchellh.ghostty", "com.microsoft.VSCode", "com.tylerlaprade.full-screen",
        "com.lwouis.alt-tab-macos", "com.superultra.Homerow", "anomaly.hex",
        "io.github.keycastr", "com.zeitalabs.jottleai", "com.apple.ScreenTime",
        "com.apple.ScreenTimeAgent", "com.google.Chrome.forTesting", "org.chromium.Chromium",
        "com.apple.SafariTechnologyPreview.WebDriver", "com.microsoft.playwright"
    ]
    private static let special = [
        "settings", "preferences", "sign in", "log in", "authentication", "security",
        "permission", "password", "welcome to", "about", "print", "open", "save"
    ]

    static func accepts(identifier: String, path: String, category: String) -> Bool {
        guard !excluded.contains(identifier), !category.hasSuffix("games") else { return false }
        if identifier == "com.apple.finder" {
            return path == "/System/Library/CoreServices/Finder.app"
        }
        let roots = ["/Applications/", "/System/Applications/", NSHomeDirectory() + "/Applications/"]
        return roots.contains { path.hasPrefix($0) } && !path.contains(".app/") && path.hasSuffix(".app")
    }

    static func accepts(title: String) -> Bool {
        let name = title.lowercased().trimmingCharacters(in: .whitespacesAndNewlines)
        return !special.contains(name) && !["settings", "preferences"].contains {
            name.hasPrefix($0 + " - ") || name.hasPrefix($0 + " — ") || name.hasSuffix(" " + $0)
        }
    }

    static func unlocked(_ session: [String: Any]?) -> Bool {
        session?["kCGSSessionOnConsoleKey"] as? Bool == true
            && session?["CGSSessionScreenIsLocked"] as? Bool != true
    }
}

private extension AXUIElement {
    func attribute(_ name: String) -> CFTypeRef? {
        var result: CFTypeRef?
        guard AXUIElementCopyAttributeValue(self, name as CFString, &result) == .success else { return nil }
        return result
    }

    var focusedWindow: AXUIElement? {
        guard let value = attribute(kAXFocusedWindowAttribute), CFGetTypeID(value) == AXUIElementGetTypeID()
        else { return nil }
        return unsafeDowncast(value, to: AXUIElement.self)
    }

    var presentation: Presentation {
        let attributes = [
            kAXRoleAttribute, kAXSubroleAttribute, kAXModalAttribute, kAXMinimizedAttribute,
            "AXFullScreen", kAXTitleAttribute, kAXMainAttribute, kAXMinimizeButtonAttribute,
            kAXCloseButtonAttribute, kAXFullScreenButtonAttribute, kAXZoomButtonAttribute, "AXSheets"
        ]
        var result: CFArray?
        guard AXUIElementCopyMultipleAttributeValues(self, attributes as CFArray, [], &result) == .success,
              let values = result as? [AnyObject], values.count == attributes.count else { return .skip }
        return WindowPolicy.presentation(Dictionary(uniqueKeysWithValues: zip(attributes, values)))
    }
}

extension WindowPolicy {
    static func presentation(_ fields: [String: AnyObject]) -> Presentation {
        func button(_ name: String) -> Bool {
            guard let value = fields[name] else { return false }
            return CFGetTypeID(value) == AXUIElementGetTypeID()
        }
        guard fields[kAXRoleAttribute] as? String == kAXWindowRole,
              fields[kAXSubroleAttribute] as? String == kAXStandardWindowSubrole,
              fields[kAXModalAttribute] as? Bool == false,
              fields[kAXMinimizedAttribute] as? Bool == false,
              fields["AXFullScreen"] as? Bool == false,
              (fields["AXSheets"] as? [Any])?.isEmpty != false else { return .skip }
        guard fields[kAXMainAttribute] as? Bool == true,
              let title = fields[kAXTitleAttribute] as? String, !title.isEmpty else { return .waiting }
        guard accepts(title: title), button(kAXCloseButtonAttribute), button(kAXMinimizeButtonAttribute),
              button(kAXFullScreenButtonAttribute) || button(kAXZoomButtonAttribute) else { return .skip }
        return .enter
    }
}

private final class ApplicationWindows {
    private let app: NSRunningApplication
    private let element: AXUIElement
    private let observer: AXObserver
    private var windows = FirstPresentation<AXUIElement>()
    private var untitled = Set<AXUIElement>()

    init?(_ app: NSRunningApplication, launched: Bool) {
        let pid = app.processIdentifier
        var created: AXObserver?
        let status = AXObserverCreate(pid, { _, window, event, context in
            guard let context else { return }
            let owner = Unmanaged<ApplicationWindows>.fromOpaque(context).takeUnretainedValue()
            owner.receive(window, event: event as String)
        }, &created)
        guard status == .success, let created else { return nil }
        self.app = app
        element = AXUIElementCreateApplication(pid)
        observer = created
        let notifications = [kAXWindowCreatedNotification, kAXFocusedWindowChangedNotification,
                             kAXMainWindowChangedNotification]
        for notification in notifications {
            guard AXObserverAddNotification(observer, element, notification as CFString,
                                            Unmanaged.passUnretained(self).toOpaque()) == .success
            else { return nil }
        }
        CFRunLoopAddSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(observer), .defaultMode)
        if launched, let initial = element.attribute(kAXWindowsAttribute) as? [AXUIElement] {
            for window in initial {
                track(window)
            }
            present()
        }
    }

    deinit {
        CFRunLoopRemoveSource(CFRunLoopGetMain(), AXObserverGetRunLoopSource(observer), .defaultMode)
    }

    private func track(_ window: AXUIElement) {
        guard windows.created(window) else { return }
        AXObserverAddNotification(observer, window, kAXUIElementDestroyedNotification as CFString,
                                  Unmanaged.passUnretained(self).toOpaque())
    }

    private func receive(_ window: AXUIElement, event: String) {
        switch event {
        case kAXWindowCreatedNotification:
            track(window)
        case kAXUIElementDestroyedNotification:
            untitled.remove(window)
            windows.destroyed(window)
            return
        case kAXFocusedWindowChangedNotification, kAXMainWindowChangedNotification, kAXTitleChangedNotification:
            break
        default:
            preconditionFailure("Unexpected window notification")
        }
        present()
    }

    private var foreground: Bool {
        app.isActive && !app.isHidden && !app.isTerminated
            && NSWorkspace.shared.frontmostApplication == app
    }

    func present() {
        guard windows.pending, foreground, let window = element.focusedWindow else { return }
        let enter = windows.present(window) {
            let state = window.presentation
            if state == .waiting {
                if untitled.insert(window).inserted {
                    AXObserverAddNotification(observer, window, kAXTitleChangedNotification as CFString,
                                              Unmanaged.passUnretained(self).toOpaque())
                }
                return .waiting
            }
            if untitled.remove(window) != nil {
                AXObserverRemoveNotification(observer, window, kAXTitleChangedNotification as CFString)
            }
            if state == .enter, !frontWindowBelongsToApp() { return .waiting }
            return state
        }
        guard enter else { return }
        var writable = DarwinBoolean(false)
        guard AXUIElementIsAttributeSettable(window, "AXFullScreen" as CFString, &writable) == .success,
              writable.boolValue, element.focusedWindow == window, foreground,
              WindowPolicy.unlocked(CGSessionCopyCurrentDictionary() as? [String: Any]) else { return }
        let status = AXUIElementSetAttributeValue(window, "AXFullScreen" as CFString, kCFBooleanTrue)
        if status != .success {
            let message = "Full Screen could not set AXFullScreen for PID \(app.processIdentifier), AX error \(status.rawValue).\n"
            FileHandle.standardError.write(Data(message.utf8))
        }
    }

    private func frontWindowBelongsToApp() -> Bool {
        let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
        guard let list = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else {
            return false
        }
        for item in list {
            guard let layer = item[kCGWindowLayer as String] as? Int,
                  let alpha = item[kCGWindowAlpha as String] as? Double, alpha > 0 else { continue }
            let owner = item[kCGWindowOwnerName as String] as? String ?? ""
            if owner == "loginwindow" || owner.hasPrefix("Screen Time") || owner.hasPrefix("ScreenTime") {
                return false
            }
            if layer == 0 {
                return item[kCGWindowOwnerPID as String] as? pid_t == app.processIdentifier
            }
            if layer > 0, layer < CGWindowLevelForKey(.mainMenuWindow) { return false }
        }
        return false
    }
}

final class FullScreen: NSObject {
    private let started = Date()
    private var observers: [pid_t: ApplicationWindows] = [:]

    func run() {
        let workspace = NSWorkspace.shared
        let center = workspace.notificationCenter
        center.addObserver(self, selector: #selector(changed), name: NSWorkspace.didLaunchApplicationNotification, object: nil)
        center.addObserver(self, selector: #selector(changed), name: NSWorkspace.didActivateApplicationNotification, object: nil)
        center.addObserver(self, selector: #selector(terminated), name: NSWorkspace.didTerminateApplicationNotification, object: nil)
        for app in workspace.runningApplications {
            watch(app)
        }
        RunLoop.main.run()
    }

    @objc private func terminated(_ event: Notification) {
        guard let app = event.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication else { return }
        observers.removeValue(forKey: app.processIdentifier)
    }

    @objc private func changed(_ event: Notification) {
        guard let app = event.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication else { return }
        watch(app)
    }

    private func watch(_ app: NSRunningApplication) {
        let pid = app.processIdentifier
        if let existing = observers[pid] {
            existing.present()
            return
        }
        guard app.activationPolicy == .regular, !app.isTerminated, app.isFinishedLaunching,
              let url = app.bundleURL, let identifier = app.bundleIdentifier else { return }
        let category = Bundle(url: url)?.object(forInfoDictionaryKey: "LSApplicationCategoryType") as? String ?? ""
        guard WindowPolicy.accepts(identifier: identifier, path: url.path, category: category) else { return }
        observers[pid] = ApplicationWindows(app, launched: (app.launchDate ?? .distantPast) > started)
    }
}
