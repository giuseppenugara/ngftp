// Converte un SVG in PNG 1024×1024 con sfondo trasparente.
// Uso: swift svg2png.swift icona.svg icona.png
import AppKit

let args = CommandLine.arguments
guard args.count == 3, let img = NSImage(contentsOfFile: args[1]) else {
    FileHandle.standardError.write("uso: swift svg2png.swift in.svg out.png\n".data(using: .utf8)!)
    exit(1)
}
let lato = 1024
let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: lato, pixelsHigh: lato, bitsPerSample: 8,
                           samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                           colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
rep.size = NSSize(width: lato, height: lato)
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
NSColor.clear.set()
NSRect(x: 0, y: 0, width: lato, height: lato).fill(using: .copy)
img.draw(in: NSRect(x: 0, y: 0, width: lato, height: lato))
NSGraphicsContext.restoreGraphicsState()
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: args[2]))
