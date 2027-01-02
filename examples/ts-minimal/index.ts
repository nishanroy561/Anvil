import * as anvil from "@anvil/sdk";

const apiKey = process.env.ANVIL_API_KEY;
if (!apiKey) {
  console.error("Set ANVIL_API_KEY to a key from your local Anvil project.");
  process.exit(1);
}

anvil.init({
  apiKey,
  baseUrl: process.env.ANVIL_BASE_URL ?? "http://localhost:8000",
  startWorker: false,
});

try {
  const question = "What is Anvil?";
  const { traceId, answer } = await anvil.trace("answer_question", { input: question }, async (trace) => {
    const answer = await anvil.span("answer_chain", { type: "chain" }, async () =>
      anvil.span("generate_answer", { type: "llm", input: question, attributes: { model: "local-stub" } }, (span) => {
        // A deterministic stand-in for an LLM response. No provider key is needed.
        const response = "Anvil provides LLM observability and evaluation.";
        span.end({ output: response });
        return response;
      }),
    );
    trace.output = answer;
    return { traceId: trace.id, answer };
  });

  anvil.feedback({ traceId, rating: 1, comment: "Helpful answer", userRef: "example-user" });
  await anvil.flush();
  const stats = anvil.stats();
  console.log({ traceId, answer, stats });
  if (stats.sent !== 1 || stats.feedbackSent !== 1) {
    console.error("Anvil did not accept both the trace and feedback. Check the server and API key.");
    process.exitCode = 1;
  }
} finally {
  await anvil.shutdown();
}
