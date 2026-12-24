// Draws the app icon (orange tile, white chip, lightning bolt) into an .iconset folder.
import AppKit

let out = URL(fileURLWithPath: CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "AppIcon.iconset")
try? FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)

func draw(size: CGFloat) -> NSBitmapImageRep {
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: Int(size), pixelsHigh: Int(size), bitsPerSample: 8,
        samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let s = size / 1024
    let ctx = NSGraphicsContext.current!.cgContext

    // Tile with a warm gradient and soft shadow.
    let tile = NSRect(x: 100 * s, y: 100 * s, width: 824 * s, height: 824 * s)
    let path = NSBezierPath(roundedRect: tile, xRadius: 185 * s, yRadius: 185 * s)
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -10 * s), blur: 30 * s, color: NSColor.black.withAlphaComponent(0.25).cgColor)
    NSColor(calibratedRed: 0.96, green: 0.55, blue: 0.05, alpha: 1).setFill()
    path.fill()
    ctx.restoreGState()
    NSGradient(
        starting: NSColor(calibratedRed: 1.0, green: 0.74, blue: 0.16, alpha: 1),
        ending: NSColor(calibratedRed: 0.94, green: 0.42, blue: 0.04, alpha: 1))!.draw(in: path, angle: -90)

    // Chip body with pins.
    let chip = NSRect(x: 292 * s, y: 292 * s, width: 440 * s, height: 440 * s)
    NSColor.white.setFill()
    for i in 0..<4 {
        let offset = (352 + CGFloat(i) * 107) * s
        for rect in [
            NSRect(x: offset - 18 * s, y: 222 * s, width: 36 * s, height: 90 * s),
            NSRect(x: offset - 18 * s, y: 712 * s, width: 36 * s, height: 90 * s),
            NSRect(x: 222 * s, y: offset - 18 * s, width: 90 * s, height: 36 * s),
            NSRect(x: 712 * s, y: offset - 18 * s, width: 90 * s, height: 36 * s),
        ] {
            NSBezierPath(roundedRect: rect, xRadius: 14 * s, yRadius: 14 * s).fill()
        }
    }
    NSBezierPath(roundedRect: chip, xRadius: 70 * s, yRadius: 70 * s).fill()

    // Bolt.
    let bolt = NSBezierPath()
    let points: [(CGFloat, CGFloat)] = [(548, 676), (398, 492), (500, 492), (466, 348), (626, 540), (522, 540), (548, 676)]
    bolt.move(to: NSPoint(x: points[0].0 * s, y: points[0].1 * s))
    for p in points.dropFirst() { bolt.line(to: NSPoint(x: p.0 * s, y: p.1 * s)) }
    bolt.close()
    NSGradient(
        starting: NSColor(calibratedRed: 1.0, green: 0.66, blue: 0.10, alpha: 1),
        ending: NSColor(calibratedRed: 0.90, green: 0.36, blue: 0.02, alpha: 1))!.draw(in: bolt, angle: -90)

    NSGraphicsContext.restoreGraphicsState()
    return rep
}

for (name, px) in [
    ("icon_16x16", 16), ("icon_16x16@2x", 32), ("icon_32x32", 32), ("icon_32x32@2x", 64),
    ("icon_128x128", 128), ("icon_128x128@2x", 256), ("icon_256x256", 256), ("icon_256x256@2x", 512),
    ("icon_512x512", 512), ("icon_512x512@2x", 1024),
] {
    let png = draw(size: CGFloat(px)).representation(using: .png, properties: [:])!
    try! png.write(to: out.appendingPathComponent(name + ".png"))
}
print("icon ->", out.path)
