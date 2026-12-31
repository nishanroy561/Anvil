import Link from "next/link";
import { Wordmark } from "@/components/Brand";
import { HeroWaterfall } from "@/components/landing/HeroWaterfall";
import { CopyCommandChip, SdkWorkbench } from "@/components/landing/LandingInteractive";
import { Reveal } from "@/components/Reveal";

const LOOP_STEPS: { num: string; title: string; body: string }[] = [
  {
    num: "01",
    title: "Trace",
    body: "Capture nested spans, token counts, and dollar cost on every request.",
  },
  {
    num: "02",
    title: "Feedback",
    body: "Attach user flags or reviewer scores directly to production traces.",
  },
  {
    num: "03",
    title: "Dataset",
    body: "Promote failing outputs into versioned regression datasets in one click.",
  },
  {
    num: "04",
    title: "Eval",
    body: "Compare prompts and models with deterministic graders and LLM judges.",
  },
  {
    num: "05",
    title: "CI Gate",
    body: "Block pull requests when quality or latency regresses against baseline.",
  },
];

const CAPABILITIES: { title: string; status?: "Roadmap"; body: string }[] = [
  {
    title: "Waterfall tracing",
    body: "Inspect the full span tree of each AI call with the slowest step highlighted first.",
  },
  {
    title: "Cost per request",
    body: "Track prompt tokens, completion tokens, and spend rolled up by trace and feature.",
  },
  {
    title: "Kill-safe SDKs",
    body: "Client-side buffering ensures Anvil downtime never slows or breaks your app.",
  },
  {
    title: "Search & filters",
    body: "Filter by status, model, latency, or custom metadata to isolate failures in seconds.",
  },
  {
    title: "Self-hosted & MIT",
    body: "Run the entire stack on your own hardware with docker compose up and zero usage caps.",
  },
  {
    title: "Evals & monitors",
    status: "Roadmap",
    body: "Score production datasets automatically, gate CI merges, and alert on live drift.",
  },
];

export default function Landing() {
  return (
    <div className="min-h-screen overflow-x-hidden bg-white text-[#0B1015]">
      <style>{`
        .hero-bar { transform-origin: left center; animation: draw-in 0.45s cubic-bezier(0.2, 0.8, 0.3, 1) backwards; }
        @keyframes draw-in { from { transform: scaleX(0); } to { transform: scaleX(1); } }
      `}</style>

      {/* Hosted Demo Notice */}
      <div className="border-b border-[#E5E7EB] bg-[#F4F4F6]">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-2 px-5 py-2 text-[12px] text-[#595D60]">
          <p className="min-w-0">
            <span className="font-medium text-[#0B1015]">Hosted demo</span> — data is shared and may be reset. Want your own?{" "}
            <a
              href="https://github.com/nishanroy561/Anvil"
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-[#3B76FF] underline-offset-2 hover:underline"
            >
              Clone the repo
            </a>{" "}
            and run <code className="font-mono text-[11px] text-[#0B1015]">docker compose up</code>.
          </p>
          <CopyCommandChip command="docker compose up" />
        </div>
      </div>

      {/* Top Navigation */}
      <header className="sticky top-0 z-20 border-b border-[#E5E7EB] bg-white/95 backdrop-blur-sm">
        <nav
          aria-label="Main"
          className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-4 px-5"
        >
          <div className="flex min-w-0 items-center gap-3">
            <Link href="/" className="shrink-0">
              <Wordmark />
            </Link>
            <span className="hidden rounded border border-[#E5E7EB] bg-[#F4F4F6] px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider text-[#595D60] sm:inline-block">
              MIT · Self-hosted
            </span>
          </div>

          <div className="hidden items-center gap-6 text-[13px] text-[#595D60] md:flex">
            <a href="#workflow" className="transition-colors hover:text-[#0B1015]">
              Workflow
            </a>
            <a href="#capabilities" className="transition-colors hover:text-[#0B1015]">
              Capabilities
            </a>
            <a href="#sdk" className="transition-colors hover:text-[#0B1015]">
              SDK
            </a>
            <Link href="/home" className="transition-colors hover:text-[#0B1015]">
              Dashboard
            </Link>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <a
              href="https://github.com/nishanroy561/Anvil"
              target="_blank"
              rel="noopener noreferrer"
              aria-label="View source on GitHub"
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-[#E5E7EB] bg-white px-2.5 text-[12.5px] font-medium text-[#595D60] transition-colors hover:bg-[#F4F4F6] hover:text-[#0B1015]"
            >
              <svg viewBox="0 0 16 16" fill="currentColor" className="h-3.5 w-3.5" aria-hidden="true">
                <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
              </svg>
              <span className="hidden sm:inline">GitHub</span>
            </a>
            <Link
              href="/login"
              className="inline-flex h-8 items-center rounded-md border border-[#E5E7EB] bg-white px-3 text-[12.5px] font-medium text-[#0B1015] transition-colors hover:bg-[#F4F4F6]"
            >
              Sign in
            </Link>
            <Link
              href="/signup"
              className="inline-flex h-8 items-center rounded-md bg-[#0B1015] px-3 text-[12.5px] font-medium text-white transition-colors hover:bg-[#3B76FF]"
            >
              Get started
            </Link>
          </div>
        </nav>
      </header>

      <main>
        {/* Product-First Hero */}
        <section className="mx-auto max-w-6xl px-5 pb-20 pt-14 lg:pt-20">
          <div className="max-w-3xl">
            <div className="rise inline-flex items-center gap-2 rounded-md border border-[#E5E7EB] bg-[#F4F4F6] px-2.5 py-1 font-mono text-[11px] font-medium text-[#595D60]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#3B76FF]" aria-hidden="true" />
              Open-source LLM observability &amp; evals
            </div>

            <h1
              className="rise mt-6 text-[34px] font-semibold leading-[1.08] tracking-[-0.035em] text-[#0B1015] sm:text-[48px] lg:text-[54px]"
              style={{ animationDelay: "60ms" }}
            >
              Know exactly what your AI feature just did.
            </h1>

            <p
              className="rise mt-5 max-w-2xl text-[16px] leading-relaxed text-[#595D60]"
              style={{ animationDelay: "120ms" }}
            >
              Trace every retrieval, prompt, and model call with token cost, turn production failures into eval datasets, and gate CI before regressions ship.
            </p>

            <div
              className="rise mt-8 flex flex-wrap items-center gap-3"
              style={{ animationDelay: "180ms" }}
            >
              <Link
                href="/signup"
                className="inline-flex h-10 items-center justify-center rounded-md bg-[#0B1015] px-5 text-[13.5px] font-medium text-white transition-colors hover:bg-[#3B76FF]"
              >
                Start tracing
              </Link>
              <Link
                href="/login"
                className="inline-flex h-10 items-center justify-center rounded-md border border-[#E5E7EB] bg-white px-5 text-[13.5px] font-medium text-[#0B1015] transition-colors hover:bg-[#F4F4F6]"
              >
                Sign in
              </Link>
              <Link
                href="/home"
                className="inline-flex h-10 items-center px-2 text-[13px] font-medium text-[#595D60] transition-colors hover:text-[#3B76FF]"
              >
                Open dashboard →
              </Link>
            </div>

            <p
              className="rise mt-4 font-mono text-[11.5px] text-[#6B7280]"
              style={{ animationDelay: "220ms" }}
            >
              Ten lines of SDK · Self-hosted via Docker · No data leaving your network
            </p>
          </div>

          <div className="rise mt-12 min-w-0" style={{ animationDelay: "260ms" }}>
            <HeroWaterfall />
          </div>
        </section>

        {/* Production Debugging Loop */}
        <section id="workflow" className="border-t border-[#E5E7EB] py-20">
          <div className="mx-auto max-w-6xl px-5">
            <Reveal>
              <p className="font-mono text-[11px] uppercase tracking-wider text-[#3B76FF]">
                Production Loop
              </p>
              <h2 className="mt-2 max-w-2xl text-[26px] font-semibold tracking-[-0.025em] text-[#0B1015] sm:text-[32px]">
                From live trace to CI gate in one closed loop.
              </h2>
            </Reveal>

            <Reveal delay={80}>
              <div className="mt-10 grid grid-cols-1 divide-y divide-[#E5E7EB] rounded-lg border border-[#E5E7EB] bg-white md:grid-cols-5 md:divide-x md:divide-y-0">
                {LOOP_STEPS.map((step) => (
                  <div key={step.num} className="min-w-0 p-5">
                    <div className="font-mono text-[11px] font-medium text-[#3B76FF]">{step.num}</div>
                    <h3 className="mt-2 text-[15px] font-semibold tracking-[-0.015em] text-[#0B1015]">
                      {step.title}
                    </h3>
                    <p className="mt-2 text-[13px] leading-relaxed text-[#595D60]">{step.body}</p>
                  </div>
                ))}
              </div>
            </Reveal>
          </div>
        </section>

        {/* Core Capabilities */}
        <section id="capabilities" className="border-t border-[#E5E7EB] py-20">
          <div className="mx-auto max-w-6xl px-5">
            <Reveal>
              <p className="font-mono text-[11px] uppercase tracking-wider text-[#3B76FF]">
                Capabilities
              </p>
              <h2 className="mt-2 max-w-2xl text-[26px] font-semibold tracking-[-0.025em] text-[#0B1015] sm:text-[32px]">
                Everything a production AI feature needs to explain itself.
              </h2>
            </Reveal>

            <Reveal delay={80}>
              <div className="mt-10 grid grid-cols-1 overflow-hidden rounded-lg border border-[#E5E7EB] bg-[#E5E7EB] gap-px sm:grid-cols-2 lg:grid-cols-3">
                {CAPABILITIES.map((item) => (
                  <div key={item.title} className="min-w-0 bg-white p-6">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="text-[15px] font-semibold tracking-[-0.015em] text-[#0B1015]">
                        {item.title}
                      </h3>
                      {item.status && (
                        <span className="rounded bg-[#F4F4F6] px-2 py-0.5 font-mono text-[10px] font-medium text-[#595D60]">
                          {item.status}
                        </span>
                      )}
                    </div>
                    <p className="mt-2.5 text-[13.5px] leading-relaxed text-[#595D60]">{item.body}</p>
                  </div>
                ))}
              </div>
            </Reveal>
          </div>
        </section>

        {/* SDK Section */}
        <section id="sdk" className="border-t border-[#E5E7EB] py-20">
          <div className="mx-auto grid max-w-6xl grid-cols-1 items-start gap-10 px-5 lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)]">
            <Reveal>
              <p className="font-mono text-[11px] uppercase tracking-wider text-[#3B76FF]">
                Instrumentation
              </p>
              <h2 className="mt-2 text-[26px] font-semibold tracking-[-0.025em] text-[#0B1015] sm:text-[32px]">
                A decorator, not a migration.
              </h2>
              <p className="mt-4 max-w-md text-[14.5px] leading-relaxed text-[#595D60]">
                Wrap the function that serves your AI feature and nested retrievals, prompts, and model calls record automatically.
              </p>
              <p className="mt-3 max-w-md font-mono text-[12px] text-[#6B7280]">
                Python · TypeScript · LangChain callback · Client-side ring buffer
              </p>
            </Reveal>

            <Reveal delay={80} className="min-w-0">
              <SdkWorkbench />
            </Reveal>
          </div>
        </section>

        {/* Bottom CTA */}
        <section className="border-t border-[#E5E7EB] bg-[#FAFAFB] py-20">
          <div className="mx-auto max-w-6xl px-5">
            <Reveal>
              <div className="flex flex-col items-start justify-between gap-6 md:flex-row md:items-center">
                <div className="max-w-xl">
                  <h2 className="text-[28px] font-semibold tracking-[-0.03em] text-[#0B1015] sm:text-[34px]">
                    Your next incident is already traced.
                  </h2>
                  <p className="mt-2 text-[14.5px] leading-relaxed text-[#595D60]">
                    Spin up Anvil beside your app tonight and read tomorrow&apos;s weird answer span by span.
                  </p>
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-3">
                  <Link
                    href="/signup"
                    className="inline-flex h-10 items-center justify-center rounded-md bg-[#0B1015] px-5 text-[13.5px] font-medium text-white transition-colors hover:bg-[#3B76FF]"
                  >
                    Get started free
                  </Link>
                  <a
                    href="https://github.com/nishanroy561/Anvil"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex h-10 items-center justify-center rounded-md border border-[#E5E7EB] bg-white px-5 text-[13.5px] font-medium text-[#0B1015] transition-colors hover:bg-[#F4F4F6]"
                  >
                    View on GitHub
                  </a>
                </div>
              </div>
            </Reveal>
          </div>
        </section>
      </main>

      {/* Footer */}
      <footer className="border-t border-[#E5E7EB] bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-5 py-8">
          <div className="flex items-center gap-4">
            <Wordmark />
            <span className="font-mono text-[11px] text-[#6B7280]">
              MIT · FastAPI + Postgres + Redis + Next.js
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-5 text-[12.5px] text-[#595D60]">
            <Link href="/login" className="hover:text-[#0B1015]">
              Sign in
            </Link>
            <Link href="/signup" className="hover:text-[#0B1015]">
              Get started
            </Link>
            <Link href="/home" className="hover:text-[#0B1015]">
              Dashboard
            </Link>
            <a
              href="https://github.com/nishanroy561/Anvil"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-[#0B1015]"
            >
              GitHub
            </a>
            <a
              href="https://github.com/nishanroy561/Anvil/blob/main/CONTRIBUTING.md"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-[#0B1015]"
            >
              Contributing
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
