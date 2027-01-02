import type { PromptContent } from "./types";

/** What the prompt form holds: every field as the text in its input. */
export interface PromptDraft {
  system: string;
  user: string;
  model: string;
  temperature: string;
  maxTokens: string;
}

export const EMPTY_DRAFT: PromptDraft = {
  system: "",
  user: "",
  model: "",
  temperature: "",
  maxTokens: "",
};

export function draftFrom({ system_template, user_template, config }: PromptContent): PromptDraft {
  return {
    system: system_template ?? "",
    user: user_template,
    model: config.model ?? "",
    temperature: config.temperature?.toString() ?? "",
    maxTokens: config.max_tokens?.toString() ?? "",
  };
}

export function draftContent(draft: PromptDraft): PromptContent {
  return {
    system_template: draft.system || null,
    user_template: draft.user,
    config: {
      model: draft.model.trim() || null,
      temperature: draft.temperature === "" ? null : Number(draft.temperature),
      max_tokens: draft.maxTokens === "" ? null : Number(draft.maxTokens),
    },
  };
}

/** Whether saving this draft would only repeat `version`. */
export function isUnchanged(draft: PromptDraft, version: PromptContent): boolean {
  const next = draftContent(draft);
  return (
    next.user_template === version.user_template &&
    next.system_template === (version.system_template || null) &&
    next.config.model === version.config.model &&
    next.config.temperature === version.config.temperature &&
    next.config.max_tokens === version.config.max_tokens
  );
}
