import { AnvilMark } from "@/components/Brand";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <main className="relative flex min-h-screen items-center justify-center overflow-hidden bg-white px-4">
      <div className="relative w-full max-w-[360px]">
        <div className="mb-8 flex flex-col items-center gap-3">
          <AnvilMark className="h-9 w-9 text-ink" />
          <div className="text-center">
            <h1 className="font-display text-xl font-semibold tracking-tight">Anvil</h1>
            <p className="mt-1 text-[13px] text-ink-muted">
              Observability for the LLM features you ship
            </p>
          </div>
        </div>
        {children}
      </div>
    </main>
  );
}
