// Reads or sets Night Shift's schedule and warmth, which macOS keeps in a root-only file that
// `defaults` cannot reach. CoreBrightness's CBBlueLightClient is the private class System Settings uses.
//   night-shift read                  prints {"mode": 2, "from": "20:00", "to": "06:30", "strength": 0.2}
//   night-shift write '<that JSON>'   applies it
// mode is 0 for off, 1 for sunset to sunrise, 2 for the custom from and to times.
import Foundation

typealias StatusCall = @convention(c) (AnyObject, Selector, UnsafeMutableRawPointer) -> Bool
typealias StrengthReadCall = @convention(c) (AnyObject, Selector, UnsafeMutablePointer<Float>) -> Bool
typealias ScheduleCall = @convention(c) (AnyObject, Selector, UnsafeMutablePointer<Int32>) -> Bool
typealias ModeCall = @convention(c) (AnyObject, Selector, Int32) -> Bool
typealias StrengthWriteCall = @convention(c) (AnyObject, Selector, Float, Bool) -> Bool

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

func call<Function>(_ client: NSObject, _ name: String, as _: Function.Type) -> (Function, Selector) {
    let selector = NSSelectorFromString(name)
    guard client.responds(to: selector) else {
        fail("CBBlueLightClient has no \(name)")
    }
    return (unsafeBitCast(client.method(for: selector), to: Function.self), selector)
}

func clock(_ hour: Int32, _ minute: Int32) -> String {
    String(format: "%02d:%02d", hour, minute)
}

func parseClock(_ text: Any?) -> (Int32, Int32) {
    guard let text = text as? String else {
        fail("expected a time like 20:00, got \(String(describing: text))")
    }
    let parts = text.split(separator: ":").compactMap { Int32($0) }
    guard parts.count == 2 else {
        fail("expected a time like 20:00, got \(text)")
    }
    return (parts[0], parts[1])
}

guard let framework = Bundle(path: "/System/Library/PrivateFrameworks/CoreBrightness.framework"), framework.load(),
      let clientClass = NSClassFromString("CBBlueLightClient") as? NSObject.Type else {
    fail("Night Shift is not available on this Mac")
}
let client = clientClass.init()
let arguments = CommandLine.arguments.dropFirst()

switch arguments.first {
case "read":
    let (readStatus, statusSelector) = call(client, "getBlueLightStatus:", as: StatusCall.self)
    let (readStrength, strengthSelector) = call(client, "getStrength:", as: StrengthReadCall.self)
    var status = [UInt8](repeating: 0, count: 64)
    var strength: Float = 0
    let statusRead = status.withUnsafeMutableBytes { buffer in
        buffer.baseAddress.map { readStatus(client, statusSelector, $0) } ?? false
    }
    guard statusRead, readStrength(client, strengthSelector, &strength) else {
        fail("Night Shift did not report its settings")
    }
    // A virtual machine's display cannot warm, though Night Shift's own status and support check both say it can.
    var virtualMachine: Int32 = 0
    var virtualMachineSize = MemoryLayout<Int32>.size
    guard sysctlbyname("kern.hv_vmm_present", &virtualMachine, &virtualMachineSize, nil, 0) != 0 || virtualMachine == 0 else {
        fail("Night Shift is not available on this Mac")
    }
    let number = { (offset: Int) in status.withUnsafeBytes { $0.load(fromByteOffset: offset, as: Int32.self) } }
    let settings: [String: Any] = [
        "mode": Int(number(4)),
        "from": clock(number(8), number(12)),
        "to": clock(number(16), number(20)),
        "strength": Decimal(string: String(format: "%.2f", strength)) ?? 0
    ]
    let json = try JSONSerialization.data(withJSONObject: settings, options: [.sortedKeys])
    guard let output = String(bytes: json, encoding: .utf8) else {
        fail("Night Shift settings did not encode")
    }
    print(output)
case "write":
    guard let text = arguments.dropFirst().first,
          let settings = try JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any],
          let mode = settings["mode"] as? Int,
          let strength = settings["strength"] as? Double else {
        fail("usage: night-shift write '{\"mode\": 2, \"from\": \"20:00\", \"to\": \"06:30\", \"strength\": 0.2}'")
    }
    let (fromHour, fromMinute) = parseClock(settings["from"])
    let (toHour, toMinute) = parseClock(settings["to"])
    var schedule: [Int32] = [fromHour, fromMinute, toHour, toMinute]
    let (setSchedule, scheduleSelector) = call(client, "setSchedule:", as: ScheduleCall.self)
    let (setMode, modeSelector) = call(client, "setMode:", as: ModeCall.self)
    let (setStrength, strengthSelector) = call(client, "setStrength:commit:", as: StrengthWriteCall.self)
    guard setSchedule(client, scheduleSelector, &schedule),
          setMode(client, modeSelector, Int32(mode)),
          setStrength(client, strengthSelector, Float(strength), true) else {
        fail("Night Shift refused the settings")
    }
default:
    fail("usage: night-shift read | night-shift write '<json>'")
}
