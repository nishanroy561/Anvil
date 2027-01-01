import clsx from "clsx";
import { diffTextLines, type DiffLine } from "@/lib/diff";
import type { PromptVersion } from "@/lib/types";

const CONFIG_FIELDS = [
  ["Model", "model"],
  ["Temperature", "temperature"],
  ["Max tokens", "max_tokens"],
] as const;

const HEADING = "font-mono text-2xs uppercase tracking-wider text-ink-faint";
const BOX =
  "mt-1 rounded-md border border-line bg-iron-900 p-2 font-mono text-2xs leading-relaxed text-ink";
// Wraps anywhere, so one long unbroken line can't widen the page on a phone.
const WRAP = "whitespace-pre-wrap [overflow-wrap:anywhere]";

function TemplateText({ text }: { text: string | null }) {
  return (
    <pre className={clsx(BOX, WRAP)}>
      {text || <span className="text-ink-faint">Not set</span>}
    </pre>
  );
}

export function PromptVersionView({ version }: { version: PromptVersion }) {
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <section>
        <h3 className={HEADING}>System template</h3>
        <TemplateText text={version.system_template} />
      </section>
      <section>
        <h3 className={HEADING}>User template</h3>
        <TemplateText text={version.user_template} />
      </section>
      <section>
        <h3 className={HEADING}>Config</h3>
        <dl className={clsx(BOX, "grid grid-cols-[7rem_minmax(0,1fr)] gap-y-1")}>
          {CONFIG_FIELDS.map(([label, key]) => (
            <div key={key} className="contents">
              <dt className="text-ink-muted">{label}</dt>
              <dd className="[overflow-wrap:anywhere]">{version.config[key] ?? "Not set"}</dd>
            </div>
          ))}
        </dl>
      </section>
    </div>
  );
}

function diffLines(before: string, after: string): DiffLine[] | null {
  // An unset template has no lines. Splitting "" would show one blank line as changed.
  if (!before) return after.split("\n").map((text) => ({ kind: "added", text }));
  if (!after) return before.split("\n").map((text) => ({ kind: "removed", text }));
  return diffTextLines(before, after);
}

const MARK = { added: "+ ", removed: "− ", context: "  " };

function TemplateDiff({
  title,
  a,
  b,
}: {
  title: string;
  a: { version: number; text: string };
  b: { version: number; text: string };
}) {
  if (a.text === b.text) {
    return (
      <section>
        <h3 className={HEADING}>{title}</h3>
        <p className="mt-1 text-[13px] text-ink-muted">No changes.</p>
      </section>
    );
  }
  const lines = diffLines(a.text, b.text);
  return (
    <section>
      <h3 className={HEADING}>{title}</h3>
      {lines ? (
        <div className={BOX}>
          {lines.map((line, i) => (
            <div
              key={i}
              className={clsx(WRAP, {
                "bg-status-ok/5 text-status-ok": line.kind === "added",
                "bg-status-error/5 text-status-error": line.kind === "removed",
              })}
            >
              <span aria-hidden>{MARK[line.kind]}</span>
              {line.kind !== "context" && <span className="sr-only">{line.kind}: </span>}
              {line.text || " "}
            </div>
          ))}
        </div>
      ) : (
        <>
          <p className="mt-1 text-[13px] text-ink-muted">
            Too long to compare line by line, so both are shown in full.
          </p>
          <div className="mt-2 grid gap-2 md:grid-cols-2">
            {[a, b].map(({ version, text }) => (
              <div key={version} className="min-w-0">
                <p className="font-mono text-2xs text-ink-muted">v{version}</p>
                <TemplateText text={text} />
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  );
}

export function PromptVersionDiff({ a, b }: { a: PromptVersion; b: PromptVersion }) {
  const changed = CONFIG_FIELDS.filter(([, key]) => a.config[key] !== b.config[key]);
  const side = (version: PromptVersion, key: "system_template" | "user_template") => ({
    version: version.version,
    text: version[key] ?? "",
  });
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <TemplateDiff
        title="System template"
        a={side(a, "system_template")}
        b={side(b, "system_template")}
      />
      <TemplateDiff
        title="User template"
        a={side(a, "user_template")}
        b={side(b, "user_template")}
      />
      <section>
        <h3 className={HEADING}>Config</h3>
        {changed.length === 0 ? (
          <p className="mt-1 text-[13px] text-ink-muted">No changes.</p>
        ) : (
          <dl className={clsx(BOX, "grid grid-cols-[7rem_minmax(0,1fr)] gap-y-1")}>
            {changed.map(([label, key]) => (
              <div key={key} className="contents">
                <dt className="text-ink-muted">{label}</dt>
                <dd className="[overflow-wrap:anywhere]">
                  <span className="text-status-error">{a.config[key] ?? "Not set"}</span>
                  {" → "}
                  <span className="text-status-ok">{b.config[key] ?? "Not set"}</span>
                </dd>
              </div>
            ))}
          </dl>
        )}
      </section>
    </div>
  );
}
