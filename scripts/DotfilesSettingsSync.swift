import Darwin
import Foundation

enum SettingsSyncError: Error {
    case invalidArguments
    case missingScript
    case processFailure(Int32)
}

// macOS 27 keeps another app's data from a process unless the user turned it on for that process, and it never asks:
// it records the refusal, which lists the process in Privacy & Security › Files & Folders, where the switch is. So the
// browser settings sync runs inside this app, which the sync opens through LaunchServices: macOS then holds this app,
// not the shell or launchd job that started the sync, responsible for reading the browsers' Local State.
@main
enum DotfilesSettingsSync {
    static let browsers = [
        ("Brave Browser", "Library/Application Support/BraveSoftware/Brave-Browser/Local State"),
        ("Google Chrome", "Library/Application Support/Google/Chrome/Local State"),
    ]
    static let refusedStatus: Int32 = 77

    // Each installed browser whose Local State this app may not read.
    static func refused() -> [String] {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        return browsers.compactMap { name, relative in
            let descriptor = open("\(home)/\(relative)", O_RDONLY)
            if descriptor >= 0 {
                close(descriptor)
                return nil
            }
            return errno == ENOENT ? nil : name
        }
    }

    static func refusalMessage(_ names: [String]) -> String {
        let browsers = names.joined(separator: " and ")
        return "Dotfiles Settings Sync may not read \(browsers)'s settings: in System Settings › Privacy & Security › "
            + "Files & Folders, under Dotfiles Settings Sync, turn on \(browsers).\n"
    }

    static func spawnAndWait(_ command: [String]) throws -> Int32 {
        var arguments = command.map { value in value.withCString { strdup($0) } }
        arguments.append(nil)
        var environment = ProcessInfo.processInfo.environment.map { key, value in
            "\(key)=\(value)".withCString { strdup($0) }
        }
        environment.append(nil)
        defer {
            arguments.forEach { free($0) }
            environment.forEach { free($0) }
        }
        var child: pid_t = 0
        let spawned = posix_spawnp(&child, command[0], nil, nil, &arguments, &environment)
        guard spawned == 0 else {
            throw SettingsSyncError.processFailure(spawned)
        }
        var waited: Int32 = 0
        while waitpid(child, &waited, 0) == -1 {
            guard errno == EINTR else {
                throw SettingsSyncError.processFailure(errno)
            }
        }
        // Darwin's wait-status macros are not available in Swift.
        let signal = waited & 0x7f
        return signal == 0 ? (waited >> 8) & 0xff : 128 + signal
    }

    static func runSync() throws -> Int32 {
        let blocked = refused()
        guard blocked.isEmpty else {
            FileHandle.standardError.write(Data(refusalMessage(blocked).utf8))
            return refusedStatus
        }
        guard let script = Bundle.main.object(forInfoDictionaryKey: "SettingsSyncScript") as? String else {
            throw SettingsSyncError.missingScript
        }
        return try spawnAndWait(["/usr/bin/python3", script])
    }

    // Tries each browser's Local State until macOS allows it, for up to half an hour, while Tyler turns on the
    // switches.
    static func authorize() -> Int32 {
        for _ in 0..<900 {
            if refused().isEmpty {
                return 0
            }
            sleep(2)
        }
        FileHandle.standardError.write(Data(refusalMessage(refused()).utf8))
        return refusedStatus
    }

    // `open -W` does not pass on the app's exit status, so each mode writes it to the file named last.
    static func main() {
        let arguments = Array(CommandLine.arguments.dropFirst())
        guard arguments.count >= 2 else {
            FileHandle.standardError.write(
                Data("Usage: DotfilesSettingsSync run|check|authorize STATUS_FILE | exec STATUS_FILE COMMAND...\n".utf8))
            exit(2)
        }
        let code: Int32
        do {
            switch arguments[0] {
            case "exec":
                guard arguments.count >= 3 else {
                    throw SettingsSyncError.invalidArguments
                }
                code = try spawnAndWait(Array(arguments.dropFirst(2)))
            case "run":
                code = try runSync()
            case "check":
                let blocked = refused()
                if !blocked.isEmpty {
                    FileHandle.standardError.write(Data(refusalMessage(blocked).utf8))
                }
                code = blocked.isEmpty ? 0 : refusedStatus
            case "authorize":
                code = authorize()
            default:
                throw SettingsSyncError.invalidArguments
            }
        } catch {
            FileHandle.standardError.write(Data("Dotfiles Settings Sync: \(error)\n".utf8))
            code = 1
        }
        try? "\(code)\n".write(toFile: arguments[1], atomically: true, encoding: .utf8)
        exit(code)
    }
}
