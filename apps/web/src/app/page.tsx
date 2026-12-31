import Link from "next/link";
import { Wordmark } from "@/components/Brand";
import { HeroWaterfall } from "@/components/landing/HeroWaterfall";
import {
  FailureToGateStory,
  HeroCopyCommand,
  LandingRailNav,
  SdkWorkbench,
} from "@/components/landing/LandingInteractive";
import { Reveal } from "@/components/Reveal";

const LEDGER_ROWS: {
  label: string;
  tag?: string;
  lead: string;
  detail: string;
}[] = [
  {
    label: "Tracing",
    lead: "Full span waterfalls.",
    detail: "Nested retrievals, retries, and LLM calls with the critical bottleneck surfaced first.",
  },
  {
    label: "Cost accounting",
    lead: "Per-request spend rollups.",
    detail: "Token counts and exact USD cost rolled up per trace before invoices surprise you.",
  },
  {
    label: "Host safety",
    lead: "Kill-safe SDKs.",
    detail: "Non-blocking client buffers swallow internal errors so observability never breaks user traffic.",
  },
  {
    label: "Search & filters",
    lead: "Instant failure triage.",
    detail: "Query prompts, outputs, models, status codes, and custom metadata in one view.",
  },
  {
    label: "Evals",
    tag: "Roadmap",
    lead: "Datasets, graders & live monitors.",
    detail: "Promote production traces, score prompts statistically, and catch live drift.",
  },
  {
    label: "Deployment",
    lead: "MIT · FastAPI + Redis Streams + Postgres + Next.js.",
    detail: "One docker compose up with zero usage caps and full data ownership.",
  },
];

export default function Landing() {
  return (
    <div className="min-h-screen overflow-x-clip bg-white text-[#0B1015]">
      <style>{`
        .hero-bar { transform-origin: left center; animation: draw-in 0.45s cubic-bezier(0.2, 0.8, 0.3, 1) backwards; }
        @keyframes draw-in { from { transform: scaleX(0); } to { transform: scaleX(1); } }
        .hero-fade-grid {
          background-image:
            linear-gradient(to right, rgba(11, 16, 21, 0.12) 1px, transparent 1px),
            linear-gradient(to bottom, rgba(11, 16, 21, 0.12) 1px, transparent 1px);
          background-size: 48px 48px;
          mask-image: linear-gradient(to bottom, rgba(0, 0, 0, 0.95) 0%, rgba(0, 0, 0, 0.75) 60%, transparent 100%);
          -webkit-mask-image: linear-gradient(to bottom, rgba(0, 0, 0, 0.95) 0%, rgba(0, 0, 0, 0.75) 60%, transparent 100%);
        }
      `}</style>

      {/* Mobile Topbar (< 1024px) */}
      <header className="sticky top-0 z-30 flex h-[52px] items-center justify-between border-b border-[#E5E7EB] bg-white/95 px-4 backdrop-blur-sm lg:hidden">
        <Link href="/" className="shrink-0">
          <Wordmark />
        </Link>
        <div className="flex shrink-0 items-center gap-2">
          <a
            href="https://github.com/nishanroy561/Anvil"
            target="_blank"
            rel="noopener noreferrer"
            aria-label="View source on GitHub"
            className="grid h-[30px] w-[30px] place-items-center border border-[#E5E7EB] bg-white text-[#595D60] hover:text-[#0B1015]"
          >
            <svg viewBox="0 0 16 16" fill="currentColor" className="h-3.5 w-3.5" aria-hidden="true">
              <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z" />
            </svg>
          </a>
          <Link
            href="/login"
            className="border border-[#E5E7EB] bg-white px-2.5 py-1.5 font-mono text-[11px] text-[#0B1015]"
          >
            Sign in
          </Link>
          <Link
            href="/signup"
            className="bg-[#3B76FF] px-2.5 py-1.5 font-mono text-[11px] font-medium text-white"
          >
            Get started
          </Link>
        </div>
      </header>

      {/* Two-Column Editorial Shell: Fixed Solid #FFFFFF 232px Left Rail + Pure-White Right Canvas */}
      <div className="min-h-screen">
        {/* Left Fixed Editorial Rail (solid #FFFFFF, never scrolls with page, never bleeds hero grid) */}
        <aside
          aria-label="Primary navigation"
          className="fixed inset-y-0 left-0 z-20 hidden w-[232px] flex-col justify-between overflow-y-auto border-r border-[#E5E7EB] bg-white px-[22px] pb-6 pt-7 lg:flex"
        >
          <div>
            <Link href="/" className="inline-flex items-center">
              <Wordmark />
            </Link>
            <div className="mt-2 font-mono text-[10px] uppercase tracking-[0.08em] text-[#6B7280]">
              MIT · Self-hosted
            </div>
            <LandingRailNav />
          </div>

          <div className="flex flex-col gap-4 border-t border-[#E5E7EB] pt-4">
            <div className="flex flex-col gap-1.5 text-[12.5px] text-[#595D60]">
              <Link
                href="/home"
                prefetch={false}
                className="flex items-center justify-between py-0.5 hover:text-[#0B1015]"
              >
                <span>Dashboard</span>
                <span className="font-mono text-[11px] text-[#6B7280]">↗</span>
              </Link>
              <a
                href="https://github.com/nishanroy561/Anvil"
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center justify-between py-0.5 hover:text-[#0B1015]"
              >
                <span>GitHub</span>
                <span className="font-mono text-[11px] text-[#6B7280]">↗</span>
              </a>
              <a
                href="https://github.com/nishanroy561/Anvil/blob/main/CONTRIBUTING.md"
                target="_blank"
                rel="noopener noreferrer"
                className="flex items-center justify-between py-0.5 hover:text-[#0B1015]"
              >
                <span>Contributing</span>
                <span className="font-mono text-[11px] text-[#6B7280]">↗</span>
              </a>
            </div>
            <div className="flex flex-col gap-1.5">
              <Link
                href="/signup"
                className="inline-flex h-9 w-full items-center justify-center bg-[#3B76FF] font-mono text-[11px] font-medium uppercase tracking-wider text-white transition-colors hover:bg-[#2563EB]"
              >
                Get started
              </Link>
              <Link
                href="/login"
                className="inline-flex h-9 w-full items-center justify-center border border-[#E5E7EB] bg-[#F4F4F6] font-mono text-[11px] uppercase tracking-wider text-[#0B1015] transition-colors hover:bg-[#E9EAEE]"
              >
                Sign in
              </Link>
            </div>
          </div>
        </aside>

        {/* Right Reading Canvas */}
        <main className="min-w-0 bg-white lg:pl-[232px]">
          {/* Quiet Hosted Demo Whisper Line */}
          <div className="border-b border-[#E5E7EB] bg-white">
            <div className="mx-auto max-w-[980px] px-4 py-2.5 text-[12px] text-[#595D60] sm:px-6 lg:px-14">
              <span className="font-medium text-[#0B1015]">Hosted demo</span> — shared data resets periodically.{" "}
              <a
                href="https://github.com/nishanroy561/Anvil"
                target="_blank"
                rel="noopener noreferrer"
                className="text-[#3B76FF] underline underline-offset-4 hover:text-[#2563EB]"
              >
                Clone on GitHub
              </a>{" "}
              and run <code className="bg-[#F4F4F6] px-1.5 py-0.5 font-mono text-[11px] text-[#0B1015]">docker compose up</code>.
            </div>
          </div>

          {/* 00 · Overview Hero with Author-Requested 48px Vertical Fade-Out Square Grid */}
          <section
            id="overview"
            className="relative overflow-hidden border-b border-[#E5E7EB] bg-white pb-16 pt-10 sm:pb-20 sm:pt-16"
          >
            <div aria-hidden="true" className="hero-fade-grid pointer-events-none absolute inset-0" />

            <div className="relative z-10 mx-auto max-w-[980px] px-4 sm:px-6 lg:px-14">
              <h1 className="rise max-w-[22ch] text-[34px] font-medium leading-[1.09] tracking-[-0.035em] text-[#0B1015] sm:text-[46px] lg:text-[52px]">
                Debug AI in production
                <br />
                <span className="font-normal text-[#595D60]">without guessing which span broke.</span>
              </h1>

              <p
                className="rise mt-5 max-w-[56ch] text-[15.5px] leading-[1.65] text-[#595D60] sm:text-[16px]"
                style={{ animationDelay: "60ms" }}
              >
                Anvil records every retrieval, prompt, and model call with exact token cost, promotes bad outputs into datasets, and blocks regressions in CI.
              </p>

              <div
                className="rise mt-7 flex flex-col items-stretch sm:flex-row sm:items-center"
                style={{ animationDelay: "120ms" }}
              >
                <Link
                  href="/signup"
                  className="inline-flex h-[42px] items-center justify-center bg-[#3B76FF] px-5 font-mono text-[11.5px] font-medium uppercase tracking-wider text-white transition-colors hover:bg-[#2563EB]"
                >
                  Start tracing →
                </Link>
                <HeroCopyCommand command="docker compose up" />
              </div>

              <p
                className="rise mt-4 text-[12.5px] text-[#6B7280]"
                style={{ animationDelay: "160ms" }}
              >
                Ten lines of SDK · MIT licensed ·{" "}
                <Link
                  href="/login"
                  className="text-[#0B1015] underline underline-offset-4 hover:text-[#3B76FF]"
                >
                  Sign in
                </Link>{" "}
                or{" "}
                <Link
                  href="/home"
                  prefetch={false}
                  className="text-[#0B1015] underline underline-offset-4 hover:text-[#3B76FF]"
                >
                  open dashboard
                </Link>
                .
              </p>
            </div>
          </section>

          {/* 01 · Live Trace Proof (Solid #FFFFFF background — grid dissolved cleanly above) */}
          <section id="trace" className="border-b border-[#E5E7EB] bg-white py-14 sm:py-20">
            <div className="mx-auto max-w-[980px] px-4 sm:px-6 lg:px-14">
              <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.08em] text-[#6B7280]">
                01. Trace
              </div>
              <h2 className="mb-8 max-w-[44ch] text-[21px] font-normal leading-[1.32] tracking-[-0.02em] text-[#595D60] sm:text-[26px]">
                Follow <strong className="font-medium text-[#0B1015]">one live request</strong> across{" "}
                <strong className="font-medium text-[#0B1015]">retrievals, retries, and model calls</strong>, with inputs, outputs, latency, and cost.
              </h2>

              <div className="min-w-0 bg-white">
                <HeroWaterfall />
              </div>
            </div>
          </section>

          {/* 02 · Interactive 3-Beat Narrative: From Failure to CI Gate */}
          <section id="loop" className="border-b border-[#E5E7EB] bg-white py-14 sm:py-20">
            <div className="mx-auto max-w-[980px] px-4 sm:px-6 lg:px-14">
              <Reveal>
                <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.08em] text-[#6B7280]">
                  02. From failure to CI gate
                </div>
                <h2 className="mb-8 max-w-[44ch] text-[21px] font-normal leading-[1.32] tracking-[-0.02em] text-[#595D60] sm:text-[26px]">
                  Turn <strong className="font-medium text-[#0B1015]">one bad production answer</strong> into a{" "}
                  <strong className="font-medium text-[#0B1015]">frozen regression test</strong> before the next prompt merges.
                </h2>
              </Reveal>

              <Reveal delay={70}>
                <FailureToGateStory />
              </Reveal>
            </div>
          </section>

          {/* 03 · SDK Instrumentation (Solid #FFFFFF card, 4 equal tabs + Copy in filename bar) */}
          <section id="sdk" className="border-b border-[#E5E7EB] bg-white py-14 sm:py-20">
            <div className="mx-auto max-w-[980px] px-4 sm:px-6 lg:px-14">
              <Reveal>
                <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.08em] text-[#6B7280]">
                  03. Instrument
                </div>
                <h2 className="mb-8 max-w-[44ch] text-[21px] font-normal leading-[1.32] tracking-[-0.02em] text-[#595D60] sm:text-[26px]">
                  Drop <strong className="font-medium text-[#0B1015]">one decorator</strong>. If Anvil goes down,{" "}
                  <strong className="font-medium text-[#0B1015]">your app keeps serving</strong>.
                </h2>
              </Reveal>

              <Reveal delay={70}>
                <SdkWorkbench />
                <div className="mt-3.5 flex flex-wrap gap-x-6 gap-y-2 font-mono text-[11.5px] text-[#6B7280]">
                  <span>Async ring buffer drains on reconnect</span>
                  <span>Built-in PII redaction before egress</span>
                  <span>Zero DB writes on ingest path</span>
                </div>
              </Reveal>
            </div>
          </section>

          {/* 04 · Horizontal Editorial Architecture Ledger */}
          <section id="specs" className="border-b border-[#E5E7EB] bg-white py-14 sm:py-20">
            <div className="mx-auto max-w-[980px] px-4 sm:px-6 lg:px-14">
              <Reveal>
                <div className="mb-3 font-mono text-[11px] uppercase tracking-[0.08em] text-[#6B7280]">
                  04. Architecture &amp; guarantees
                </div>
                <h2 className="mb-8 max-w-[44ch] text-[21px] font-normal leading-[1.32] tracking-[-0.02em] text-[#595D60] sm:text-[26px]">
                  Built to stay <strong className="font-medium text-[#0B1015]">boring, inspectable, and self-hosted</strong> on your own hardware.
                </h2>
              </Reveal>

              <Reveal delay={70}>
                <dl className="m-0 border-t border-[#E5E7EB]">
                  {LEDGER_ROWS.map((row) => (
                    <div
                      key={row.label}
                      className="grid grid-cols-1 items-baseline gap-1.5 border-b border-[#E5E7EB] py-4 sm:grid-cols-[200px_minmax(0,1fr)] sm:gap-6 sm:py-5"
                    >
                      <dt className="flex items-center gap-2 font-mono text-[11.5px] uppercase tracking-[0.06em] text-[#6B7280]">
                        <span>{row.label}</span>
                        {row.tag && (
                          <span className="border border-[#E5E7EB] bg-[#F4F4F6] px-1.5 py-0.5 text-[9.5px] text-[#595D60]">
                            {row.tag}
                          </span>
                        )}
                      </dt>
                      <dd className="m-0 text-[14.5px] leading-[1.6] text-[#595D60]">
                        <strong className="font-medium text-[#0B1015]">{row.lead}</strong> {row.detail}
                      </dd>
                    </div>
                  ))}
                </dl>
              </Reveal>
            </div>
          </section>

          {/* Calm Closing CTA */}
          <section className="border-b border-[#E5E7EB] bg-white py-16 sm:py-20">
            <div className="mx-auto max-w-[980px] px-4 sm:px-6 lg:px-14">
              <Reveal>
                <h2 className="m-0 text-[26px] font-medium tracking-[-0.03em] text-[#0B1015] sm:text-[34px]">
                  Your next incident is already traced.
                </h2>
                <p className="mt-3 max-w-[50ch] text-[15px] text-[#595D60]">
                  Spin up Anvil beside your app tonight and read tomorrow&apos;s weird answer span by span.
                </p>
                <div className="mt-7 flex flex-col items-stretch sm:flex-row sm:items-center">
                  <Link
                    href="/signup"
                    className="inline-flex h-[42px] items-center justify-center bg-[#3B76FF] px-5 font-mono text-[11.5px] font-medium uppercase tracking-wider text-white transition-colors hover:bg-[#2563EB]"
                  >
                    Get started free
                  </Link>
                  <a
                    href="https://github.com/nishanroy561/Anvil"
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex h-[42px] items-center justify-center border border-[#E5E7EB] border-t-0 bg-[#F4F4F6] px-5 font-mono text-[11.5px] uppercase tracking-wider text-[#0B1015] transition-colors hover:bg-[#E9EAEE] sm:border-l-0 sm:border-t"
                  >
                    View on GitHub ↗
                  </a>
                </div>
              </Reveal>
            </div>
          </section>

          {/* Minimal Footer */}
          <footer className="bg-white py-7 text-[12px] text-[#6B7280]">
            <div className="mx-auto flex max-w-[980px] flex-wrap items-center justify-between gap-4 px-4 sm:px-6 lg:px-14">
              <span>Anvil · MIT licensed · Self-hosted</span>
              <div className="flex flex-wrap items-center gap-5">
                <Link href="/login" className="hover:text-[#0B1015]">
                  Sign in
                </Link>
                <Link href="/signup" className="hover:text-[#0B1015]">
                  Get started
                </Link>
                <Link href="/home" prefetch={false} className="hover:text-[#0B1015]">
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
        </main>
      </div>
    </div>
  );
}
