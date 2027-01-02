type NavigationAction = "next" | "previous" | "activate" | "clear";

export function traceNavigationAction(
  event: Pick<KeyboardEvent, "key" | "altKey" | "ctrlKey" | "metaKey" | "shiftKey" | "isComposing" | "defaultPrevented" | "repeat">,
): NavigationAction | null {
  if (
    event.defaultPrevented || event.isComposing || event.altKey ||
    event.ctrlKey || event.metaKey || event.shiftKey
  ) {
    return null;
  }
  switch (event.key) {
    case "j":
    case "ArrowDown":
      return "next";
    case "k":
    case "ArrowUp":
      return "previous";
    case "Enter":
      return event.repeat ? null : "activate";
    case "Escape":
      return event.repeat ? null : "clear";
    default:
      return null;
  }
}

export function ignoreTraceNavigationTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  if (target.closest("input, textarea, select, [contenteditable]:not([contenteditable='false'])")) {
    return true;
  }
  const control = target.closest("a, button, [role='button']");
  return control !== null && !control.hasAttribute("data-trace-nav-item");
}

export function nextTraceIndex(current: number, count: number, direction: "next" | "previous"): number {
  if (count <= 0) return -1;
  if (current < 0) return direction === "next" ? 0 : count - 1;
  return Math.max(0, Math.min(count - 1, current + (direction === "next" ? 1 : -1)));
}
