import { useEffect, useState } from "react";
import { getPromptVersion } from "./api";
import type { PromptVersion } from "./types";

/** Loads one version's text. Saved versions never change, so only the number matters. */
export function usePromptVersion(promptId: string, number: number) {
  const [version, setVersion] = useState<PromptVersion | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let stale = false;
    setFailed(false);
    getPromptVersion(promptId, number)
      .then((v) => {
        if (!stale) setVersion(v);
      })
      .catch(() => {
        if (!stale) setFailed(true);
      });
    return () => {
      stale = true;
    };
  }, [promptId, number]);
  const loaded = version?.template_id === promptId && version.version === number;
  return { version: loaded ? version : null, failed };
}
