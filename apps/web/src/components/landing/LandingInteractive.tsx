"use client";

import clsx from "clsx";
import { useEffect, useState } from "react";

type SdkTabId = "python" | "langchain" | "typescript" | "docker";

const RAIL_ITEMS = [
  { id: "overview", num: "00", label: "Overview" },
  { id: "trace", num: "01", label: "Trace" },
  { id: "loop", num: "02", label: "Eval & CI Gate" },
  { id: "sdk", num: "03", label: "Instrument" },
  { id: "specs", num: "04", label: "Architecture" },
] as const;

const SDK_TABS: { id: SdkTabId; label: string; filename: string; code: string }[] = [
  {
    id: "python",
    label: "Python",
    filename: "app.py",
    code: `from anvil_sdk import Anvil, observe

anvil = Anvil(api_key="ak_...")

@observe(anvil, name="answer_question")
def answer(q: str) -> str:
    docs = retriever.search(q)      # retrieval span
    return llm.invoke(prompt(docs)) # llm span, tokens + cost`,
  },
  {
    id: "langchain",
    label: "LangChain",
    filename: "chain.py",
    code: `from anvil_sdk import Anvil
from anvil_sdk.langchain import AnvilCallbackHandler

anvil = Anvil(api_key="ak_...")
handler = AnvilCallbackHandler(anvil)

result = chain.invoke({"question": q}, config={"callbacks": [handler]})`,
  },
  {
    id: "typescript",
    label: "TypeScript",
    filename: "answer.ts",
    code: `import { Anvil } from "@anvil/sdk";

const anvil = new Anvil({ apiKey: process.env.ANVIL_API_KEY! });

export const answer = anvil.observe("answer_question", async (q: string) => {
  const docs = await retriever.search(q);
  return llm.invoke(prompt(docs));
});`,
  },
  {
    id: "docker",
    label: "Docker",
    filename: "terminal",
    code: `git clone https://github.com/nishanroy561/Anvil.git
cd Anvil
docker compose up`,
  },
];

const STORY_STAGES = [
  {
    key: "A",
    title: "Flag live trace",
    subtitle: "Attach user feedback to trace #e207d4a1",
    headerLeft: "trace #e207d4a1 · sql_analyst_query",
    badge: "BLOCKED",
    badgeTone: "fail" as const,
    rows: [
      { label: "User feedback", value: '"Tried to DELETE staging_orders"', tone: "fail" as const },
      { label: "Failing span", value: "sql_guardrail_check (AST exp.Delete)", tone: "plain" as const },
      { label: "Action", value: "PROMOTED → SQL-REGRESSIONS#42", tone: "blue" as const },
    ],
  },
  {
    key: "B",
    title: "Promote & score",
    subtitle: "Compare prompt-v3 vs prompt-v4 on n=64 cases",
    headerLeft: "eval run · sql-regressions (n = 64)",
    badge: "95% CI",
    badgeTone: "blue" as const,
    rows: [
      { label: "prompt-v3 (baseline)", value: "89.1% PASS", tone: "fail" as const },
      { label: "prompt-v4 (candidate)", value: "96.9% PASS (+7.8%)", tone: "pass" as const },
      { label: "Case #42 (read-only SQL)", value: "PASS · $0.0021", tone: "pass" as const },
    ],
  },
  {
    key: "C",
    title: "Gate pull request",
    subtitle: "Block merges automatically on regressions",
    headerLeft: "PR #412 · anvil/eval-gate",
    badge: "READY TO MERGE",
    badgeTone: "pass" as const,
    rows: [
      { label: "Read-only SQL grader", value: "64 / 64 PASS", tone: "pass" as const },
      { label: "P95 Latency (1.12s → 0.94s)", value: "-16% PASS", tone: "pass" as const },
      { label: "Cost per trace ($0.0026 → $0.0023)", value: "-11% PASS", tone: "pass" as const },
    ],
  },
];

export function LandingRailNav() {
  const [activeId, setActiveId] = useState<string>("overview");

  useEffect(() => {
    const sections = RAIL_ITEMS.map((item) => document.getElementById(item.id)).filter(
      (el): el is HTMLElement => el !== null,
    );
    if (sections.length === 0 || !("IntersectionObserver" in window)) return;

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            setActiveId(entry.target.id);
          }
        }
      },
      { rootMargin: "-20% 0px -65% 0px" },
    );
    sections.forEach((s) => observer.observe(s));
    return () => observer.disconnect();
  }, []);

  return (
    <nav className="mt-8 flex flex-col gap-0.5" aria-label="Sections">
      {RAIL_ITEMS.map((item) => {
        const active = item.id === activeId;
        return (
          <a
            key={item.id}
            href={`#${item.id}`}
            onClick={() => setActiveId(item.id)}
            className={clsx(
              "flex items-center gap-2.5 px-2 py-1.5 text-[13px] transition-colors",
              active
                ? "font-medium text-[#3B76FF]"
                : "text-[#595D60] hover:bg-[#F4F4F6] hover:text-[#0B1015]",
            )}
          >
            <span
              className={clsx(
                "w-[18px] font-mono text-[10.5px]",
                active ? "text-[#3B76FF]" : "text-[#6B7280]",
              )}
            >
              {item.num}
            </span>
            <span>{item.label}</span>
          </a>
        );
      })}
    </nav>
  );
}

export function HeroCopyCommand({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard unavailable in restricted contexts
    }
  }

  return (
    <button
      type="button"
      onClick={handleCopy}
      className="inline-flex h-[42px] items-center justify-center gap-2 border border-[#E5E7EB] border-t-0 bg-[#F4F4F6] px-4 font-mono text-[11.5px] uppercase tracking-wider text-[#0B1015] transition-colors hover:bg-[#E9EAEE] sm:border-l-0 sm:border-t"
      aria-label={`Copy ${command}`}
    >
      <span className="select-none text-[#3B76FF]">$</span>
      <span>{command}</span>
      <span className="ml-1.5 border border-[#E5E7EB] bg-white px-1.5 py-0.5 text-[9.5px] text-[#595D60]">
        {copied ? "COPIED" : "COPY"}
      </span>
    </button>
  );
}

export function FailureToGateStory() {
  const [stageIdx, setStageIdx] = useState(0);
  const stage = STORY_STAGES[stageIdx] ?? STORY_STAGES[0];

  return (
    <div className="grid min-w-0 grid-cols-1 border border-[#E5E7EB] bg-white lg:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)]">
      <div
        className="flex flex-col divide-y divide-[#E5E7EB] border-b border-[#E5E7EB] lg:border-b-0 lg:border-r"
        role="tablist"
        aria-label="Debugging loop stages"
      >
        {STORY_STAGES.map((item, idx) => {
          const active = idx === stageIdx;
          return (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setStageIdx(idx)}
              className={clsx(
                "relative flex flex-1 items-start gap-3.5 px-4 py-5 text-left transition-colors",
                active ? "bg-[#EEF4FF]" : "bg-white hover:bg-[#F4F4F6]",
              )}
            >
              {active && (
                <span className="absolute inset-y-0 left-0 w-[3px] bg-[#3B76FF]" aria-hidden="true" />
              )}
              <span
                className={clsx(
                  "grid h-[22px] w-[22px] shrink-0 place-items-center border font-mono text-[11px] font-semibold",
                  active
                    ? "border-[#3B76FF] bg-[#3B76FF] text-white"
                    : "border-[#E5E7EB] bg-white text-[#595D60]",
                )}
              >
                {item.key}
              </span>
              <div className="min-w-0">
                <div className="text-[14px] font-medium text-[#0B1015]">{item.title}</div>
                <div className="mt-1 text-[12.5px] leading-snug text-[#595D60]">{item.subtitle}</div>
              </div>
            </button>
          );
        })}
      </div>

      <div className="flex min-w-0 flex-col justify-center bg-white p-5 sm:p-6">
        <div className="min-w-0 border border-[#E5E7EB] bg-white font-mono text-[11.5px]">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E5E7EB] bg-[#F4F4F6] px-3.5 py-2.5 font-medium text-[#0B1015]">
            <span className="truncate">{stage.headerLeft}</span>
            <span
              className={clsx(
                "shrink-0 px-2 py-0.5 text-[10px] font-semibold uppercase",
                stage.badgeTone === "fail" && "bg-[#FEF2F2] text-[#D92D20]",
                stage.badgeTone === "pass" && "bg-[#ECFDF5] text-[#039855]",
                stage.badgeTone === "blue" && "bg-[#EEF4FF] text-[#3B76FF]",
              )}
            >
              {stage.badge}
            </span>
          </div>
          <div className="divide-y divide-[#F3F4F6] px-3.5 py-1.5">
            {stage.rows.map((row) => (
              <div
                key={row.label}
                className="flex flex-wrap items-center justify-between gap-2 py-2.5"
              >
                <span className="text-[#595D60]">{row.label}</span>
                {row.tone === "plain" ? (
                  <span className="text-right text-[#0B1015]">{row.value}</span>
                ) : (
                  <span
                    className={clsx(
                      "px-2 py-0.5 text-[10px] font-semibold",
                      row.tone === "fail" && "bg-[#FEF2F2] text-[#D92D20]",
                      row.tone === "pass" && "bg-[#ECFDF5] text-[#039855]",
                      row.tone === "blue" && "bg-[#EEF4FF] text-[#3B76FF]",
                    )}
                  >
                    {row.value}
                  </span>
                )}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

export function SdkWorkbench() {
  const [activeId, setActiveId] = useState<SdkTabId>("python");
  const [copied, setCopied] = useState(false);

  const active = SDK_TABS.find((t) => t.id === activeId) ?? SDK_TABS[0];

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(active.code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Ignore clipboard failures
    }
  }

  return (
    <div className="min-w-0 border border-[#E5E7EB] bg-white">
      {/* Row 1: 4 full-width equal tabs — guaranteed zero clipping at 390px mobile */}
      <div
        className="grid grid-cols-4 border-b border-[#E5E7EB] bg-[#F4F4F6]"
        role="tablist"
        aria-label="SDK examples"
      >
        {SDK_TABS.map((tab) => {
          const isActive = tab.id === active.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={() => {
                setActiveId(tab.id);
                setCopied(false);
              }}
              className={clsx(
                "min-w-0 border-r border-[#E5E7EB] border-b-2 px-1 py-2.5 text-center font-mono text-[10.5px] whitespace-nowrap transition-colors last:border-r-0 sm:px-3 sm:text-[11.5px]",
                isActive
                  ? "border-b-[#3B76FF] bg-white font-medium text-[#0B1015]"
                  : "border-b-transparent bg-transparent text-[#595D60] hover:text-[#0B1015]",
              )}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* Row 2: Filename + Copy button cleanly separated from tabs */}
      <div className="flex items-center justify-between border-b border-[#E5E7EB] bg-white px-4 py-2">
        <span className="font-mono text-[11px] text-[#6B7280]">{active.filename}</span>
        <button
          type="button"
          onClick={handleCopy}
          className="border border-[#E5E7EB] bg-[#F4F4F6] px-2.5 py-0.5 font-mono text-[10px] uppercase tracking-wider text-[#595D60] transition-colors hover:border-[#0B1015] hover:text-[#0B1015]"
        >
          {copied ? "COPIED" : "COPY"}
        </button>
      </div>

      <pre className="overflow-x-auto bg-white p-5 font-mono text-[12px] leading-relaxed text-[#0B1015]">
        {active.code}
      </pre>
    </div>
  );
}
