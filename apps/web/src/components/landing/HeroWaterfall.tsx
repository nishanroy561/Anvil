const HERO_SPANS: {
  name: string;
  type: "chain" | "retrieval" | "llm" | "tool" | "embedding";
  depth: number;
  left: number;
  width: number;
  label: string;
  error?: boolean;
  hot?: boolean;
}[] = [
  { name: "answer_question", type: "chain", depth: 0, left: 0, width: 100, label: "1.84 s" },
  { name: "embed_query", type: "embedding", depth: 1, left: 1, width: 7, label: "128 ms" },
  { name: "vector_search", type: "retrieval", depth: 1, left: 9, width: 13, label: "241 ms" },
  { name: "rerank", type: "retrieval", depth: 2, left: 17, width: 8, label: "147 ms" },
  { name: "fetch_user_context", type: "tool", depth: 1, left: 9, width: 6, label: "110 ms", error: true },
  { name: "fetch_user_context (retry)", type: "tool", depth: 1, left: 16, width: 5, label: "92 ms" },
  { name: "build_prompt", type: "chain", depth: 1, left: 25, width: 4, label: "71 ms" },
  { name: "gpt-4o", type: "llm", depth: 1, left: 30, width: 68, label: "1.25 s", hot: true },
];

const SPAN_HEX: Record<string, string> = {
  llm: "#7C3AED",
  retrieval: "#1570EF",
  tool: "#DC6803",
  embedding: "#039855",
  chain: "#64748B",
};

const ERROR_HEX = "#D92D20";

const LABEL_W = 190;

export function HeroWaterfall() {
  return (
    <div className="overflow-hidden rounded-2xl border border-line bg-iron-900 shadow-panel">
      <div className="flex items-center gap-2 border-b border-line bg-iron-950 px-3.5 py-2.5">
        <span className="flex gap-1.5" aria-hidden="true">
          <span className="h-2.5 w-2.5 rounded-full bg-line-strong" />
          <span className="h-2.5 w-2.5 rounded-full bg-line-strong" />
          <span className="h-2.5 w-2.5 rounded-full bg-line-strong" />
        </span>
        <span className="ml-2 flex-1 truncate rounded-md border border-line bg-iron-900 px-2.5 py-1 font-mono text-2xs text-ink-faint">
          anvil.local/traces/8f3a1c92
        </span>
      </div>

      <div className="flex flex-wrap items-center gap-2.5 border-b border-line px-3.5 py-2.5">
        <span className="font-display text-[13px] font-semibold">answer_question</span>
        <span className="inline-flex items-center gap-1.5 font-mono text-2xs font-medium text-status-ok">
          <span className="h-1.5 w-1.5 rounded-full bg-status-ok" aria-hidden="true" />
          ok
        </span>
        <span className="ml-auto font-mono text-2xs text-ink-faint">1.84 s · $0.0041 · 1.9k tok</span>
      </div>

      <div className="overflow-x-auto">
        <div className="min-w-[640px]">
          <div className="flex border-b border-line" aria-hidden="true">
            <div
              className="shrink-0 border-r border-line px-3 py-1 font-mono text-2xs uppercase tracking-wider text-ink-faint"
              style={{ width: LABEL_W }}
            >
              8 spans
            </div>
            <div className="relative h-6 flex-1">
              {[0, 20, 40, 60, 80, 100].map((pct, i) => (
                <span
                  key={pct}
                  className="absolute top-0 flex h-full flex-col justify-between"
                  style={{ left: `${pct}%` }}
                >
                  <span
                    className={`font-mono text-2xs text-ink-faint ${pct === 100 ? "-translate-x-full pr-1" : "pl-1"}`}
                  >
                    {["0", "370ms", "740ms", "1.1s", "1.5s", "1.8s"][i]}
                  </span>
                  <span className="h-1 w-px bg-line-strong" />
                </span>
              ))}
            </div>
          </div>

          <div aria-label="Example trace waterfall" role="img" className="py-1">
            {HERO_SPANS.map((s, i) => (
              <div key={i} className="flex h-7 items-center">
                <div
                  className="flex h-full shrink-0 items-center gap-1.5 overflow-hidden border-r border-line pr-2"
                  style={{ width: LABEL_W, paddingLeft: 12 + s.depth * 14 }}
                >
                  <span
                    className="h-2 w-2 shrink-0 rounded-sm"
                    style={{ background: s.error ? ERROR_HEX : SPAN_HEX[s.type] }}
                    aria-hidden="true"
                  />
                  <span
                    className={`overflow-hidden text-ellipsis whitespace-nowrap font-mono text-2xs ${s.error ? "text-status-error" : "text-ink-muted"}`}
                    title={s.name}
                  >
                    {s.name}
                  </span>
                </div>

                <div className="relative h-full flex-1">
                  {[20, 40, 60, 80].map((pct) => (
                    <span
                      key={pct}
                      className="absolute inset-y-0 w-px bg-line/60"
                      style={{ left: `${pct}%` }}
                      aria-hidden="true"
                    />
                  ))}
                  <span
                    className={`hero-bar absolute top-1/2 h-3 -translate-y-1/2 rounded-[3px] ${s.hot ? "shadow-ember" : ""}`}
                    style={{
                      left: `${s.left}%`,
                      width: `${s.width}%`,
                      background: s.error ? ERROR_HEX : SPAN_HEX[s.type],
                      outline: s.hot ? "1px solid #3B76FF" : undefined,
                      outlineOffset: 1,
                      opacity: s.depth === 0 ? 0.3 : 1,
                      animationDelay: `${0.75 + i * 0.08}s`,
                    }}
                  />
                  <span
                    className={`absolute top-1/2 -translate-y-1/2 whitespace-nowrap font-mono text-2xs ${s.hot ? "font-medium text-ember" : s.error ? "text-status-error" : "text-ink-faint"}`}
                    style={
                      s.left + s.width > 78
                        ? { right: `${Math.max(100 - s.left, 2)}%`, paddingRight: 6 }
                        : { left: `${s.left + s.width}%`, paddingLeft: 6 }
                    }
                  >
                    {s.error ? "error" : s.label}
                  </span>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
