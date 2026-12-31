import AppKit

@main
enum FullScreenChecks {
    static func expect(_ condition: Bool, line: Int = #line) {
        if !condition {
            FileHandle.standardError.write(Data("Full screen check failed on line \(line)\n".utf8))
            exit(EXIT_FAILURE)
        }
    }

    static func main() {
        var windows = FirstPresentation<Int>()
        expect(!windows.present(1) { .enter })
        windows.created(2)
        windows.created(3)
        expect(!windows.present(1) { .enter })
        expect(!windows.present(3) { .waiting })
        expect(windows.present(3) { .enter })
        expect(!windows.present(3) { .enter })
        windows.created(3)
        expect(!windows.present(3) { .enter })
        expect(windows.present(2) { .enter })
        windows.created(4)
        windows.destroyed(4)
        expect(!windows.present(4) { .enter })
        windows.created(5)
        expect(!windows.present(5) { .skip })
        expect(!windows.present(5) { .enter })
        expect(!windows.pending)
        ordinaryWindow()

        expect(!eligible("com.apple.systempreferences"))
        expect(!eligible("com.apple.SecurityAgent"))
        expect(!eligible("org.example.game", category: "public.app-category.strategy-games"))
        expect(!eligible("org.example.test", path: "/tmp/Example.app"))
        expect(!eligible("org.chromium.Chromium", path: "/Applications/Tools.app/Contents/Helper.app"))
        expect(eligible("com.superlogical.rex"))
        expect(eligible("com.apple.TextEdit", path: "/System/Applications/TextEdit.app"))
        expect(eligible("com.apple.Home", path: "/System/Applications/Home.app", category: ""))
        expect(WindowPolicy.accepts(title: "Open questions"))
        expect(WindowPolicy.accepts(title: "Apple Support - Security"))
        expect(!eligible("com.mitchellh.ghostty"))
        expect(!WindowPolicy.accepts(title: "Settings - Server"))
        expect(!WindowPolicy.accepts(title: "Mail Settings"))
        expect(!WindowPolicy.accepts(title: "Sign In"))
        expect(WindowPolicy.accepts(title: "Untitled"))
        expect(WindowPolicy.accepts(title: "Notes for tomorrow"))
        expect(!WindowPolicy.unlocked(nil))
        expect(!WindowPolicy.unlocked(["kCGSSessionOnConsoleKey": true, "CGSSessionScreenIsLocked": true]))
        expect(!WindowPolicy.unlocked(["kCGSSessionOnConsoleKey": false]))
        expect(WindowPolicy.unlocked(["kCGSSessionOnConsoleKey": true]))
    }

    static func ordinaryWindow() {
        let control = AXUIElementCreateSystemWide()
        let ordinary: [String: AnyObject] = [
            kAXRoleAttribute: kAXWindowRole as NSString, kAXSubroleAttribute: kAXStandardWindowSubrole as NSString,
            kAXMainAttribute: kCFBooleanTrue, kAXTitleAttribute: "Open questions" as NSString,
            kAXModalAttribute: kCFBooleanFalse, kAXMinimizedAttribute: kCFBooleanFalse,
            "AXFullScreen": kCFBooleanFalse, kAXMinimizeButtonAttribute: control,
            kAXCloseButtonAttribute: control, kAXZoomButtonAttribute: control
        ]
        expect(WindowPolicy.presentation(ordinary) == .enter)
        for key in [kAXModalAttribute, kAXMinimizedAttribute, "AXFullScreen"] {
            var blocked = ordinary
            blocked[key] = kCFBooleanTrue
            expect(WindowPolicy.presentation(blocked) == .skip)
            blocked.removeValue(forKey: key)
            expect(WindowPolicy.presentation(blocked) == .skip)
        }
        var changing = ordinary
        changing[kAXTitleAttribute] = "" as NSString
        expect(WindowPolicy.presentation(changing) == .waiting)
        changing[kAXMainAttribute] = kCFBooleanFalse
        changing[kAXTitleAttribute] = "Ready" as NSString
        expect(WindowPolicy.presentation(changing) == .waiting)
        changing[kAXMainAttribute] = kCFBooleanTrue
        expect(WindowPolicy.presentation(changing) == .enter)
        changing["AXSheets"] = [control] as NSArray
        expect(WindowPolicy.presentation(changing) == .skip)
        changing.removeValue(forKey: "AXSheets")
        changing[kAXSubroleAttribute] = kAXDialogSubrole as NSString
        expect(WindowPolicy.presentation(changing) == .skip)
    }

    static func eligible(_ identifier: String, path: String = "/Applications/Example.app",
                         category: String = "public.app-category.productivity") -> Bool {
        WindowPolicy.accepts(identifier: identifier, path: path, category: category)
    }
}
