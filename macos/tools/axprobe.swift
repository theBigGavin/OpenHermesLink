// axprobe — the macOS analogue of `uiautomator dump`.
//
// Prints the Accessibility tree of a running app (role, title/value, frame) so a gate can assert
// "this control is on screen" without screenshots and without a pixel model. Zero dependencies:
// ApplicationServices ships with the OS, so this compiles with plain `swiftc`.
//
//   swiftc -O axprobe.swift -o axprobe
//   ./axprobe HermesLink [maxDepth]
//
// Requires the invoking process to be trusted for Accessibility
// (System Settings → Privacy & Security → Accessibility). It says so explicitly instead of
// printing an empty tree, because "empty tree" and "no permission" look identical otherwise.

import ApplicationServices
import AppKit
import Foundation

func attr(_ el: AXUIElement, _ name: String) -> AnyObject? {
    var value: AnyObject?
    let err = AXUIElementCopyAttributeValue(el, name as CFString, &value)
    return err == .success ? value : nil
}

func str(_ el: AXUIElement, _ name: String) -> String {
    (attr(el, name) as? String) ?? ""
}

func frame(_ el: AXUIElement) -> String {
    var pos = CGPoint.zero
    var size = CGSize.zero
    // AXValue is a CoreFoundation type: Swift 6 rejects `as?` on it ("conditional downcast ...
    // will always succeed"), so check the type id and cast directly.
    if let p = attr(el, kAXPositionAttribute), CFGetTypeID(p) == AXValueGetTypeID() {
        AXValueGetValue(p as! AXValue, .cgPoint, &pos)
    }
    if let s = attr(el, kAXSizeAttribute), CFGetTypeID(s) == AXValueGetTypeID() {
        AXValueGetValue(s as! AXValue, .cgSize, &size)
    }
    if size.width == 0 && size.height == 0 { return "" }
    return String(format: " [%.0f,%.0f %.0fx%.0f]", pos.x, pos.y, size.width, size.height)
}

var seen = Set<CFHashCode>()

func walk(_ el: AXUIElement, depth: Int, maxDepth: Int) {
    let role = str(el, kAXRoleAttribute)
    let title = str(el, kAXTitleAttribute)
    let value = str(el, kAXValueAttribute)
    let desc = str(el, kAXDescriptionAttribute)
    var line = String(repeating: "  ", count: depth) + role
    if !title.isEmpty { line += " title=\(title)" }
    if !desc.isEmpty { line += " desc=\(desc)" }
    if !value.isEmpty { line += " value=\(value.prefix(40))" }
    line += frame(el)
    print(line)

    // Cycles: an app element's children include an element that hashes the same as the app itself
    // (measured: 952 lines of AXApplication repeating). Without this guard the dump never ends and
    // "no window" looks like "the app has no UI".
    guard seen.insert(CFHash(el)).inserted else {
        print(String(repeating: "  ", count: depth) + "(already printed, cycle)")
        return
    }
    guard depth < maxDepth else { return }
    for child in (attr(el, kAXChildrenAttribute) as? [AXUIElement]) ?? [] {
        walk(child, depth: depth + 1, maxDepth: maxDepth)
    }
}

let args = CommandLine.arguments
let target = args.count > 1 ? args[1] : "HermesLink"
let maxDepth = args.count > 2 ? (Int(args[2]) ?? 8) : 8

guard AXIsProcessTrusted() else {
    let msg = "NOT TRUSTED: grant Accessibility to the process that runs axprobe "
        + "(System Settings → Privacy & Security → Accessibility).\n"
    FileHandle.standardError.write(Data(msg.utf8))
    exit(2)
}

let apps = NSWorkspace.shared.runningApplications.filter {
    ($0.localizedName ?? "").localizedCaseInsensitiveContains(target)
        || ($0.bundleIdentifier ?? "").localizedCaseInsensitiveContains(target)
        || ($0.executableURL?.lastPathComponent ?? "").localizedCaseInsensitiveContains(target)
}
guard let app = apps.first else {
    FileHandle.standardError.write(Data("no running app matching \(target)\n".utf8))
    exit(3)
}

print("app: \(app.localizedName ?? "?") pid=\(app.processIdentifier) bundle=\(app.bundleIdentifier ?? "-")")
walk(AXUIElementCreateApplication(app.processIdentifier), depth: 0, maxDepth: maxDepth)
