"use client";

import clsx from "clsx";
import { useState } from "react";

type SdkTabId = "python" | "langchain" | "typescript" | "docker";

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

export function CopyCommandChip({ command }: { command: string }) {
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
      className="inline-flex max-w-full items-center gap-2 rounded-md border border-[#E5E7EB] bg-white px-2.5 py-1 font-mono text-[11.5px] text-[#0B1015] transition-colors hover:border-[#D1D5DB] hover:bg-[#FAFAFB]"
      aria-label={`Copy ${command}`}
    >
      <span className="select-none text-[#6B7280]">$</span>
      <span className="truncate">{command}</span>
      <span className="ml-1 shrink-0 rounded bg-[#F4F4F6] px-1.5 py-0.5 text-[10px] font-medium text-[#595D60]">
        {copied ? "Copied" : "Copy"}
      </span>
    </button>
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
    <div className="min-w-0 overflow-hidden rounded-lg border border-[#E5E7EB] bg-white">
      <div className="flex items-center justify-between gap-2 border-b border-[#E5E7EB] bg-[#F4F4F6] px-2">
        <div className="flex min-w-0 overflow-x-auto" role="tablist" aria-label="SDK examples">
          {SDK_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={tab.id === active.id}
              onClick={() => {
                setActiveId(tab.id);
                setCopied(false);
              }}
              className={clsx(
                "border-b-2 px-3 py-2.5 font-mono text-[11.5px] whitespace-nowrap transition-colors",
                tab.id === active.id
                  ? "border-[#3B76FF] font-medium text-[#0B1015]"
                  : "border-transparent text-[#595D60] hover:text-[#0B1015]",
              )}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <button
          type="button"
          onClick={handleCopy}
          className="shrink-0 rounded-md border border-[#E5E7EB] bg-white px-2.5 py-1 font-mono text-[11px] text-[#595D60] transition-colors hover:border-[#D1D5DB] hover:text-[#0B1015]"
        >
          {copied ? "Copied" : "Copy"}
        </button>
      </div>

      <div className="flex items-center justify-between border-b border-[#232830] bg-[#0B1015] px-4 py-2 font-mono text-[11px] text-[#9CA3AF]">
        <span>{active.filename}</span>
        <span>{active.label}</span>
      </div>
      <pre className="overflow-x-auto bg-[#0B1015] p-4 font-mono text-[12px] leading-relaxed text-[#E5E7EB]">
        {active.code}
      </pre>
    </div>
  );
}
