// 검은 칠(가림) 점검. 읽기 전용.
// 공개된 PDF 중에는 글자층을 그대로 둔 채 위에 검은 사각형만 덮은 것이 있다. 글자 뽑기(pdf_text_batch)는 검은 칠을
// 보지 못하므로, 쪽을 그림으로 그려 '꽉 찬 검은 사각형'을 찾고 그 아래에 놓인 글자층 글자의 자리를 골라낸다.
//
// 사용법: pdf_redaction_scan <목록파일>      목록 한 줄 = PDF 경로
// 표준출력(TSV, 줄 머리로 구분):
//   H 경로 쪽 시작 길이 글자 덮인비율   가려진 글자 묶음(이어진 글자, 시작·길이는 page.string의 UTF-16 위치)
//   B 경로 쪽 상자픽셀 상자아래글자수   검은 사각형이 있는 쪽
//   D 경로 쪽수 상자쪽수 가린글자수 초  문서마다 끝에 한 줄
//   F 경로                              열지 못함
// H 줄의 글자는 파이썬 쪽(kftc/redaction.py)이 글자 파일과 자리가 맞는지 확인하는 데만 쓰고 저장하지 않는다.
// 판정: 1.5배로 그린 회색 그림에서 밝기 60 미만 = 검은 칸. 가로로 12칸(8pt) 이상 이어진 검은 칸이
//       세로로 9줄(6pt) 이상 쌓인 자리 = 검은 사각형. 글자 상자의 절반 이상이 그 안에 있으면 가려진 글자.
//       1.5배로 그리면 4천만 칸이 넘는 아주 큰 쪽은 배율을 낮춰 그리고 8pt·6pt 기준을 그 배율로 다시 잰다.
//       ■●▶♣ 같은 도형 글자는 글자 자체가 검으므로 그 자리를 검은 사각형에서 빼고, 판정 대상에서도 뺀다.
//       글자 자리는 PDFSelection으로 잰다(characterBounds(at:)는 몇 글자씩 어긋나는 PDF가 있다).
import CoreGraphics
import Foundation
import PDFKit

let baseScale: CGFloat = 1.5
let maxPixels: CGFloat = 40_000_000
let darkLevel: UInt8 = 60
let coverMin = 0.5
func isShape(_ c: UInt16) -> Bool {  // 도형·기호 글자(■●◆♣❶ 등): 글자 자체가 검게 칠해져 있음
    return (0x2580...0x25FF).contains(c) || (0x2600...0x27BF).contains(c) || (0x2B00...0x2BFF).contains(c)
}
func isSpace(_ c: UInt16) -> Bool { return c == 32 || c == 9 || c == 10 || c == 13 || c == 0xA0 || c == 0x3000 }

func scan(_ path: String) {
    let t0 = Date()
    guard let doc = PDFDocument(url: URL(fileURLWithPath: path)) else { print("F\t\(path)"); return }
    var boxPages = 0, hiddenChars = 0
    for pi in 0..<doc.pageCount {
        autoreleasepool {
            guard let page = doc.page(at: pi) else { return }
            page.rotation = 0  // 글자 위치는 회전 전 좌표라 그림도 회전 없이 그림
            let mb = page.bounds(for: .mediaBox)
            guard mb.width > 0, mb.height > 0 else { return }
            var scale = baseScale
            if (mb.width * scale).rounded(.up) * (mb.height * scale).rounded(.up) >= maxPixels {
                scale = (maxPixels / (mb.width * mb.height)).squareRoot() * 0.99
            }
            let minRun = max(2, Int((8 * scale).rounded()))    // 8pt
            let minStack = max(2, Int((6 * scale).rounded()))  // 6pt
            let w = Int((mb.width * scale).rounded(.up)), h = Int((mb.height * scale).rounded(.up))
            guard w > 0, h > 0 else { return }
            var px = [UInt8](repeating: 255, count: w * h)
            px.withUnsafeMutableBytes { raw in
                guard let ctx = CGContext(data: raw.baseAddress, width: w, height: h, bitsPerComponent: 8, bytesPerRow: w,
                                          space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return }
                ctx.setFillColor(gray: 1, alpha: 1)
                ctx.fill(CGRect(x: 0, y: 0, width: w, height: h))
                ctx.scaleBy(x: scale, y: scale)
                ctx.translateBy(x: -mb.origin.x, y: -mb.origin.y)
                page.draw(with: .mediaBox, to: ctx)
            }
            // 가로로 minRun 이상 이어진 검은 칸
            var run = [UInt8](repeating: 0, count: w * h)
            var anyRun = false
            for y in 0..<h {
                var x = 0
                let base = y * w
                while x < w {
                    if px[base + x] < darkLevel {
                        var e = x
                        while e < w && px[base + e] < darkLevel { e += 1 }
                        if e - x >= minRun { for k in x..<e { run[base + k] = 1 }; anyRun = true }
                        x = e
                    } else { x += 1 }
                }
            }
            if !anyRun { return }
            // 세로로 minStack 이상 쌓인 자리 = 검은 사각형
            var box = [UInt8](repeating: 0, count: w * h)
            var boxPx = 0
            for x in 0..<w {
                var y = 0
                while y < h {
                    if run[y * w + x] == 1 {
                        var e = y
                        while e < h && run[e * w + x] == 1 { e += 1 }
                        if e - y >= minStack { for k in y..<e { box[k * w + x] = 1 }; boxPx += e - y }
                        y = e
                    } else { y += 1 }
                }
            }
            if boxPx == 0 { return }
            let ns = (page.string ?? "") as NSString
            func rectOf(_ r: NSRange) -> (Int, Int, Int, Int)? {
                guard let sel = page.selection(for: r) else { return nil }
                let b = sel.bounds(for: page)
                if b.isEmpty || b.width <= 0 || b.height <= 0 { return nil }
                let x0 = max(0, Int(((b.minX - mb.origin.x) * scale).rounded(.down)))
                let x1 = min(w, Int(((b.maxX - mb.origin.x) * scale).rounded(.up)))
                let y0 = max(0, h - Int(((b.maxY - mb.origin.y) * scale).rounded(.up)))
                let y1 = min(h, h - Int(((b.minY - mb.origin.y) * scale).rounded(.down)))
                return (x1 > x0 && y1 > y0) ? (x0, x1, y0, y1) : nil
            }
            // 도형 글자(■ 등, 이름 가림표)는 글자 자체가 검다 → 그 자리는 검은 사각형에서 뺀다
            for i in 0..<ns.length where isShape(ns.character(at: i)) {
                if let (x0, x1, y0, y1) = rectOf(NSRange(location: i, length: 1)) {
                    for yy in max(0, y0 - 2)..<min(h, y1 + 2) { let base = yy * w; for xx in max(0, x0 - 2)..<min(w, x1 + 2) where box[base + xx] == 1 { box[base + xx] = 0; boxPx -= 1 } }
                }
            }
            if boxPx <= 0 { return }
            boxPages += 1
            func cover(_ q: (Int, Int, Int, Int)) -> Double {
                let (x0, x1, y0, y1) = q
                var n = 0
                for yy in y0..<y1 { let base = yy * w; for xx in x0..<x1 where box[base + xx] == 1 { n += 1 } }
                return Double(n) / Double((x1 - x0) * (y1 - y0))
            }
            var hidden: [(Int, Double)] = []
            var i = 0
            while i < ns.length {
                if isSpace(ns.character(at: i)) { i += 1; continue }
                var e = i
                while e < ns.length && !isSpace(ns.character(at: e)) { e += 1 }
                // 낱말 전체 자리가 검은 사각형과 겹칠 때만 글자마다 잰다
                if let q = rectOf(NSRange(location: i, length: e - i)), cover(q) > 0 {
                    for j in i..<e {
                        let c = ns.character(at: j)
                        if isShape(c) || (c >= 0xDC00 && c <= 0xDFFF) { continue }
                        if let r = rectOf(NSRange(location: j, length: 1)) {
                            let cv = cover(r)
                            if cv >= coverMin { hidden.append((j, cv)) }
                        }
                    }
                }
                i = e
            }
            print("B\t\(path)\t\(pi + 1)\t\(boxPx)\t\(hidden.count)")
            hiddenChars += hidden.count
            // 이어진 글자끼리 묶어 출력(사이에 공백 등 뺀 글자가 끼면 끊음)
            var k = 0
            while k < hidden.count {
                var e = k
                var cmin = hidden[k].1
                while e + 1 < hidden.count && hidden[e + 1].0 == hidden[e].0 + 1 { e += 1; cmin = min(cmin, hidden[e].1) }
                let start = hidden[k].0, len = hidden[e].0 - start + 1
                let txt = ns.substring(with: NSRange(location: start, length: len)).replacingOccurrences(of: "\t", with: " ")
                print("H\t\(path)\t\(pi + 1)\t\(start)\t\(len)\t\(txt)\t\(String(format: "%.2f", cmin))")
                k = e + 1
            }
        }
    }
    print("D\t\(path)\t\(doc.pageCount)\t\(boxPages)\t\(hiddenChars)\t\(String(format: "%.1f", Date().timeIntervalSince(t0)))")
    fflush(stdout)
}

let args = CommandLine.arguments
guard args.count == 2, let list = try? String(contentsOfFile: args[1], encoding: .utf8) else {
    FileHandle.standardError.write("사용법: pdf_redaction_scan <목록파일>\n".data(using: .utf8)!)
    exit(2)
}
for line in list.split(separator: "\n") where !line.isEmpty { scan(String(line)) }
