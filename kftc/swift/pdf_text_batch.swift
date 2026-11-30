// PDF 여러 개에서 글자를 뽑아 같은 이름의 .txt로 저장한다(macOS PDFKit).
// 사용법: pdf_text_batch <목록파일>   목록 한 줄 = "<pdf 경로>\t<txt 경로>"
// 쪽마다 "=== p.N ===" 머리줄을 넣는다. 이미 txt가 있으면 건너뛴다.
// 결과 한 줄씩 표준출력: OK|SKIP|FAIL \t 쪽수 \t 글자수 \t pdf 경로
import Foundation
import PDFKit

let args = CommandLine.arguments
guard args.count == 2, let list = try? String(contentsOfFile: args[1], encoding: .utf8) else {
    FileHandle.standardError.write("사용법: pdf_text_batch <목록파일>\n".data(using: .utf8)!)
    exit(2)
}
let fm = FileManager.default
for line in list.split(separator: "\n") {
    let parts = line.split(separator: "\t", omittingEmptySubsequences: false).map(String.init)
    if parts.count != 2 { continue }
    let (pdf, txt) = (parts[0], parts[1])
    if fm.fileExists(atPath: txt) {
        print("SKIP\t0\t0\t\(pdf)")
        continue
    }
    autoreleasepool {
        guard let doc = PDFDocument(url: URL(fileURLWithPath: pdf)) else {
            print("FAIL\t0\t0\t\(pdf)")
            return
        }
        var out = ""
        for i in 0..<doc.pageCount {
            out += "=== p.\(i + 1) ===\n"
            out += (doc.page(at: i)?.string ?? "") + "\n"
        }
        let dir = (txt as NSString).deletingLastPathComponent
        try? fm.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let tmp = txt + ".part"
        do {
            try out.write(toFile: tmp, atomically: false, encoding: .utf8)
            if fm.fileExists(atPath: txt) { try fm.removeItem(atPath: txt) }
            try fm.moveItem(atPath: tmp, toPath: txt)
            print("OK\t\(doc.pageCount)\t\(out.count)\t\(pdf)")
        } catch {
            print("FAIL\t\(doc.pageCount)\t0\t\(pdf)")
        }
    }
    fflush(stdout)
}
