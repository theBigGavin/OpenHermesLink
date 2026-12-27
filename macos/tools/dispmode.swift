// 列出 / 切换主显示器模式（含 1x 非 HiDPI 模式）。
//
// 为什么需要：系统设置的「显示器」只列 HiDPI（2x）缩放档，内置屏的 1x 模式在界面上选不到；
// 而屏幕共享推的是**像素**缓冲，只有切到 1x 才能让"选的数字"和"传的数字"一致。
//
//   dispmode list            列出全部模式（标记当前、标出 1x）
//   dispmode set 1147x745    切到该尺寸（优先 1x；找不到就是找不到，不会猜）
//   dispmode restore         回到上一次 set 之前的模式
import Foundation
import CoreGraphics

let args = CommandLine.arguments
let statePath = NSHomeDirectory() + "/.dispmode-last.txt"

func display() -> CGDirectDisplayID { CGMainDisplayID() }

func allModes(_ d: CGDirectDisplayID) -> [CGDisplayMode] {
    (CGDisplayCopyAllDisplayModes(d, nil) as? [CGDisplayMode]) ?? []
}

func currentMode(_ d: CGDirectDisplayID) -> CGDisplayMode? { CGDisplayCopyDisplayMode(d) }

func is1x(_ m: CGDisplayMode) -> Bool { m.pixelWidth == m.width && m.pixelHeight == m.height }

func describe(_ m: CGDisplayMode) -> String {
    String(format: "%4dx%-4d px=%dx%d %.0fHz %@",
           m.width, m.height, m.pixelWidth, m.pixelHeight, m.refreshRate,
           is1x(m) ? "1x" : "hidpi")
}

func apply(_ d: CGDirectDisplayID, _ m: CGDisplayMode) -> Bool {
    for (name, opt) in [("forSession", CGConfigureOption.forSession),
                        ("permanently", CGConfigureOption.permanently)] {
        var cfg: CGDisplayConfigRef?
        let begin = CGBeginDisplayConfiguration(&cfg)
        guard begin == .success, let cfg else {
            print("  \(name): CGBeginDisplayConfiguration -> CGError \(begin.rawValue)")
            continue
        }
        CGConfigureDisplayWithDisplayMode(cfg, d, m, nil)
        let done = CGCompleteDisplayConfiguration(cfg, opt)
        print("  \(name): CGCompleteDisplayConfiguration -> CGError \(done.rawValue)")
        if done == .success { return true }
    }
    return false
}

let d = display()
let cmd = args.count > 1 ? args[1].lowercased() : "list"

switch cmd {
case "list":
    let cur = currentMode(d)
    print("display=\(d) current=\(cur.map(describe) ?? "?")")
    var seen = Set<String>()
    for m in allModes(d).sorted(by: { ($0.width, $0.height, $0.pixelWidth, $0.refreshRate) <
                                     ($1.width, $1.height, $1.pixelWidth, $1.refreshRate) }) {
        let key = describe(m)
        if seen.contains(key) { continue }
        seen.insert(key)
        let isCur = cur.map { $0.width == m.width && $0.height == m.height &&
                              $0.pixelWidth == m.pixelWidth && $0.pixelHeight == m.pixelHeight } ?? false
        print((isCur ? "* " : "  ") + key)
    }
case "set":
    guard args.count > 2 else { print("usage: dispmode set 1147x745"); exit(2) }
    let parts = args[2].lowercased().split(separator: "x").compactMap { Int($0) }
    guard parts.count == 2 else { print("bad size \(args[2])"); exit(2) }
    let (w, h) = (parts[0], parts[1])
    // 优先 1x（1x 模式下 pixelWidth == width），再退到任何同尺寸模式。
    let cands = allModes(d).filter { $0.width == w && $0.height == h }
    guard let pick = cands.first(where: { is1x($0) }) ?? cands.first else {
        print("no mode \(w)x\(h); run `dispmode list`"); exit(3)
    }
    if let cur = currentMode(d) {
        try? String(cur.width).write(toFile: statePath, atomically: true, encoding: .utf8)
    }
    print("set → \(describe(pick)) \(apply(d, pick) ? "ok" : "FAILED")")
case "restore":
    let saved = (try? String(contentsOfFile: statePath, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines)
    guard let w = Int(saved ?? "") else { print("nothing to restore"); exit(3) }
    guard let m = allModes(d).first(where: { $0.width == w }) else { print("mode \(w) gone"); exit(3) }
    print("restore → \(describe(m)) \(apply(d, m) ? "ok" : "FAILED")")
default:
    print("usage: dispmode list | set WxH | restore")
}
