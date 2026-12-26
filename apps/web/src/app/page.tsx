import Link from "next/link";
import { Wordmark } from "@/components/Brand";
import { HeroWaterfall } from "@/components/landing/HeroWaterfall";
import { Reveal } from "@/components/Reveal";

const SNIPPET = `from anvil_sdk import Anvil, observe

anvil = Anvil(api_key="ak_...")

@observe(anvil, name="answer_question")
def answer(q: str) -> str:
    docs = retriever.search(q)      # retrieval span
    return llm.invoke(prompt(docs)) # llm span, tokens + cost`;

const FEATURES: { title: string; status?: "coming"; dot: string; body: string }[] = [
  {
    title: "Waterfall tracing",
    dot: "#7C3AED",
    body: "The full execution tree of every AI request — nested spans, latency proportions, and the slowest span highlighted so you look there first.",
  },
  {
    title: "Cost per request",
    dot: "#3B76FF",
    body: "Token counts and dollar cost on every model call, rolled up per trace. Know which feature burns the budget before the invoice does.",
  },
  {
    title: "Kill-safe SDKs",
    dot: "#039855",
    body: "Python and TypeScript. If Anvil goes down, your app doesn't: traces buffer client-side and the backlog drains itself on reconnect.",
  },
  {
    title: "Search & filters",
    dot: "#DC6803",
    body: "Free-text search over prompts and outputs, plus filters on status, model, and your own metadata. Errors are one click away.",
  },
  {
    title: "Self-hosted & MIT",
    dot: "#64748B",
    body: "docker compose up gives you the whole platform on your own hardware. No caps, no nags, and your prompts never leave your network.",
  },
  {
    title: "Evals & monitors",
    status: "coming",
    dot: "#DD2590",
    body: "Promote real traces into datasets, score them with graders and LLM judges, gate CI on regressions, and catch drift in live traffic.",
  },
];

export default function Landing() {
  return (
    <main className="relative min-h-screen overflow-hidden">
      {/* bar entrance: drawn left-to-right; globals.css zeroes it for reduced motion */}
      <style>{`
        .hero-bar { transform-origin: left center; animation: draw-in 0.5s cubic-bezier(0.2, 0.8, 0.3, 1) backwards; }
        @keyframes draw-in { from { transform: scaleX(0); } to { transform: scaleX(1); } }
      `}</style>

      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 h-[70vh]"
        style={{
          background:
            "radial-gradient(55% 55% at 50% 0%, rgba(59,118,255,0.07) 0%, rgba(59,118,255,0.02) 55%, transparent 80%)",
        }}
      />

      <div className="relative mx-auto max-w-5xl px-5">
        <nav className="flex h-16 items-center justify-between gap-2" aria-label="Main">
          <Wordmark />
          <div className="flex items-center gap-1.5 sm:gap-2">
            <a
              href="https://github.com/nishanroy561/Anvil"
              target="_blank"
              rel="noopener noreferrer"
              aria-label="View source on GitHub"
              className="btn-ghost flex items-center gap-1.5 rounded-full px-2.5 sm:px-3"
            >
              <svg
                viewBox="0 0 16 16"
                fill="currentColor"
                className="h-4 w-4"
                aria-hidden="true"
              >
                <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
              </svg>
              <span className="hidden sm:inline">GitHub</span>
            </a>
            <Link href="/login" className="btn-ghost rounded-full px-3 sm:px-4">
              Sign in
            </Link>
            <Link href="/signup" className="btn-ember rounded-full px-3 sm:px-4">
              Get started
            </Link>
          </div>
        </nav>

        <div className="flex items-center gap-2 rounded-lg border border-blue-500/20 bg-blue-500/5 px-3.5 py-2 text-[13px] text-ink-muted">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" className="h-3.5 w-3.5 shrink-0 text-blue-400" aria-hidden="true">
            <circle cx="8" cy="8" r="6.5" /><path d="M8 7v4M8 5.5v.5" />
          </svg>
          <span>
            <span className="font-medium text-ink">Hosted demo</span> — data is shared and may be reset.{" "}
            Want your own?{" "}
            <a href="https://github.com/nishanroy561/Anvil" target="_blank" rel="noopener noreferrer" className="font-medium text-blue-400 underline-offset-2 hover:underline">
              Clone the repo
            </a>
            {" "}and run <code className="rounded bg-blue-500/10 px-1 font-mono text-2xs">docker compose up</code>.
          </span>
        </div>


        <section className="flex flex-col items-center pb-16 pt-16 text-center lg:pt-24">
          <p className="rise inline-flex items-center gap-2 rounded-full border border-line bg-iron-900 px-3 py-1 text-2xs font-medium text-ink-muted">
            <span className="h-1.5 w-1.5 rounded-full bg-ember" aria-hidden="true" />
            Open-source LLM observability
          </p>
          <h1
            className="rise mt-5 max-w-3xl font-display text-4xl font-semibold leading-[1.05] tracking-[-0.03em] text-ink sm:text-5xl lg:text-6xl"
            style={{ animationDelay: "80ms" }}
          >
            Know exactly what your AI feature just did.
          </h1>
          <p
            className="rise mt-5 max-w-xl text-[15px] leading-relaxed text-ink-muted"
            style={{ animationDelay: "160ms" }}
          >
            Anvil traces every AI request span by span — each retrieval, prompt,
            and model call with the tokens and dollars it burned. Ten lines of
            SDK. Self-hosted. MIT.
          </p>
          <div
            className="rise mt-8 flex flex-wrap items-center justify-center gap-3"
            style={{ animationDelay: "240ms" }}
          >
            <Link href="/signup" className="btn-ember h-11 rounded-full px-7 text-sm">
              Start tracing
            </Link>
            <Link href="/login" className="btn-ghost h-11 rounded-full px-7 text-sm">
              Sign in
            </Link>
          </div>
          <p
            className="rise mt-4 font-mono text-2xs text-ink-faint"
            style={{ animationDelay: "320ms" }}
          >
            docker compose up · no caps, no nags, no data leaving your network
          </p>

          <div className="rise mt-14 w-full max-w-4xl text-left" style={{ animationDelay: "400ms" }}>
            <HeroWaterfall />
          </div>
        </section>

        <section className="border-t border-line py-16" aria-label="What Anvil does">
          <Reveal>
            <h2 className="max-w-xl font-display text-2xl font-semibold tracking-[-0.02em] text-ink sm:text-3xl">
              Everything a production AI feature needs to explain itself.
            </h2>
          </Reveal>
          <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map((f, i) => (
              <Reveal key={f.title} delay={i * 70}>
                <div className="h-full rounded-xl border border-line bg-iron-900 p-5 transition-shadow duration-150 hover:shadow-panel">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <span
                        className="h-2 w-2 rounded-full"
                        style={{ background: f.dot }}
                        aria-hidden="true"
                      />
                      <h3 className="font-display text-[15px] font-semibold text-ink">{f.title}</h3>
                    </div>
                    {f.status && (
                      <span className="rounded-full border border-line bg-iron-950 px-2 py-0.5 font-mono text-2xs text-ink-faint">
                        {f.status}
                      </span>
                    )}
                  </div>
                  <p className="mt-2.5 text-[13px] leading-relaxed text-ink-muted">{f.body}</p>
                </div>
              </Reveal>
            ))}
          </div>
        </section>

        <section className="grid items-center gap-10 border-t border-line py-16 lg:grid-cols-2">
          <Reveal>
            <h2 className="font-display text-2xl font-semibold tracking-[-0.02em] text-ink sm:text-3xl">
              Instrumentation is a decorator, not a migration.
            </h2>
            <p className="mt-4 max-w-md text-[14px] leading-relaxed text-ink-muted">
              Wrap the function that serves your AI feature. Nested calls — the
              retriever, the prompt build, the model — become spans on their
              own. LangChain apps get a callback handler instead.
            </p>
          </Reveal>
          <Reveal delay={120}>
            <div className="overflow-hidden rounded-2xl border border-[#26262c] bg-[#131316] shadow-panel">
              <div className="flex items-center justify-between border-b border-[#26262c] px-4 py-2 font-mono text-2xs text-[#8f8f9c]">
                <span>app.py</span>
                <span>python</span>
              </div>
              <pre className="overflow-x-auto p-4 font-mono text-2xs leading-relaxed text-[#e7e7ea]">
                {SNIPPET}
              </pre>
            </div>
          </Reveal>
        </section>

        <section className="border-t border-line py-20 text-center" aria-label="Get started">
          <Reveal>
            <h2 className="mx-auto max-w-2xl font-display text-3xl font-semibold tracking-[-0.03em] text-ink sm:text-4xl">
              Your next incident is already traced.
            </h2>
            <p className="mx-auto mt-4 max-w-md text-[14px] leading-relaxed text-ink-muted">
              Spin up Anvil beside your app tonight and read tomorrow&apos;s
              weird answer span by span.
            </p>
            <div className="mt-7 flex items-center justify-center">
              <Link href="/signup" className="btn-ember h-11 rounded-full px-7 text-sm">
                Get started free
              </Link>
            </div>
          </Reveal>
        </section>

        <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-line py-8">
          <Wordmark />
          <p className="font-mono text-2xs text-ink-faint">
            MIT licensed · self-hosted by default · FastAPI + Postgres + Redis + Next.js
          </p>
        </footer>
      </div>
    </main>
  );
}
