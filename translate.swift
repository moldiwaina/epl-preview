// 英語 → 日本語の翻訳（macOS 内蔵。オフライン・無料・登録不要）
//
// 1. Apple Intelligence の端末内 AI（Foundation Models）に、指示と対訳を付けて訳させる
// 2. 端末内 AI が使えない・失敗したときは、Translation フレームワーク（機械翻訳）で訳す
//
// 標準入力:  {"items": [{"text": "英文", "instructions": "訳し方の指示（対訳を含む）"}, ...]}
// 標準出力:  {"texts": ["訳文", ...], "engines": ["ai" | "mt", ...]}
// どちらでも訳せなかったら終了コード 1（標準エラーに理由）
//
// epl_preview.py が必要なときに  swiftc -parse-as-library -O translate.swift -o bin/translate
// でビルドして使う。

import Foundation
import FoundationModels
import Translation

struct Item: Decodable { let text: String; let instructions: String }
struct Input: Decodable { let items: [Item] }
struct Output: Encodable { let texts: [String]; let engines: [String] }

func fail(_ msg: String) -> Never {
    FileHandle.standardError.write((msg + "\n").data(using: .utf8)!)
    exit(1)
}

@main
struct TranslateCLI {
    static func machineTranslate(_ text: String) async throws -> String {
        let src = Locale.Language(identifier: "en")
        let dst = Locale.Language(identifier: "ja")
        guard await LanguageAvailability().status(from: src, to: dst) == .installed else {
            throw NSError(domain: "translate", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: "英語→日本語の翻訳データが入っていません"])
        }
        return try await TranslationSession(installedSource: src, target: dst).translate(text).targetText
    }

    static func main() async {
        let raw = FileHandle.standardInput.readDataToEndOfFile()
        guard let input = try? JSONDecoder().decode(Input.self, from: raw) else {
            fail("入力の形式が違います")
        }
        // 翻訳は「書き換え」の用途なので、そのためのゆるいフィルター設定を使う
        // （標準設定だとサッカー記事の表現に反応して止まる段落があった）
        let model = SystemLanguageModel(guardrails: .permissiveContentTransformations)
        let aiAvailable = model.availability == .available
        var texts: [String] = []
        var engines: [String] = []
        for item in input.items {
            if item.text.isEmpty { texts.append(""); engines.append("mt"); continue }
            if aiAvailable {
                do {
                    // 段落ごとに新しいセッション（前の段落の訳に引きずられないように）
                    let session = LanguageModelSession(model: model, instructions: item.instructions)
                    let r = try await session.respond(to: item.text)
                    let out = r.content.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !out.isEmpty { texts.append(out); engines.append("ai"); continue }
                } catch {
                    FileHandle.standardError.write("端末内AIで訳せず機械翻訳に切り替え: \(error)\n".data(using: .utf8)!)
                }
            }
            do {
                texts.append(try await machineTranslate(item.text))
                engines.append("mt")
            } catch {
                fail("翻訳に失敗: \(error)")
            }
        }
        FileHandle.standardOutput.write(try! JSONEncoder().encode(Output(texts: texts, engines: engines)))
    }
}
