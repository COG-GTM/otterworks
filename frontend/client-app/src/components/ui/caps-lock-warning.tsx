import { useState, type KeyboardEvent } from "react";
import { AlertTriangle } from "lucide-react";

// Tracks Caps Lock for a focused input. Browsers only expose the Caps Lock state
// on keyboard events, so the warning appears on the first key press while focused.
export function useCapsLock() {
  const [capsLockOn, setCapsLockOn] = useState(false);

  const onKeyEvent = (event: KeyboardEvent<HTMLInputElement>) =>
    setCapsLockOn(event.getModifierState("CapsLock"));

  return {
    capsLockOn,
    onKeyDown: onKeyEvent,
    onKeyUp: onKeyEvent,
    onBlur: () => setCapsLockOn(false),
  };
}

export function CapsLockWarning({ id, show }: { id: string; show: boolean }) {
  if (!show) return null;
  return (
    <p
      id={id}
      role="status"
      className="flex items-center gap-1 text-xs text-amber-600 mt-1"
    >
      <AlertTriangle size={14} aria-hidden="true" />
      Caps Lock is on
    </p>
  );
}
