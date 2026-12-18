// The on-device model sees a fresh, tool-free session per call. Only stdin carries private data.
import Foundation
import FoundationModels

struct Request: Decodable {
    let instructions: String
    let prompt: String
    let limit: Int
    let structured: Bool
}

@Generable
struct Analysis: Encodable {
    @Guide(description: "Short specific task name, no customer data.")
    var title: String
    @Guide(description: "One common underlying mistake supported by the examples.")
    var cause: String
    @Guide(description: "The supplied integer case IDs that demonstrate this same mistake.")
    var cases: [Int]
    @Guide(description: "Two to four short literal terms copied from the requests that identify this task.")
    var terms: [String]
    @Guide(description: "A new step-by-step procedure, including a check of its result, without example data.")
    var procedure: String
}

struct Result: Encodable {
    let text: String
    let tokens: Int
}

do {
    let model = SystemLanguageModel.default
    guard case .available = model.availability else { exit(2) }
    let request = try JSONDecoder().decode(Request.self, from: FileHandle.standardInput.readDataToEndOfFile())
    let session = LanguageModelSession(instructions: request.instructions)
    let options = GenerationOptions(temperature: 0, maximumResponseTokens: request.limit)
    let output: String
    if request.structured {
        let reply = try await session.respond(to: request.prompt, generating: Analysis.self, options: options)
        output = String(decoding: try JSONEncoder().encode(reply.content), as: UTF8.self)
    } else {
        output = try await session.respond(to: request.prompt, options: options).content
    }
    let result = Result(text: output, tokens: try await model.tokenCount(for: session.transcript))
    FileHandle.standardOutput.write(try JSONEncoder().encode(result))
} catch {
    // The error can quote an example. Never include it in hook logs.
    exit(3)
}
