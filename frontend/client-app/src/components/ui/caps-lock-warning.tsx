import { useRef, useState, type KeyboardEvent } from "react";
import { AlertTriangle } from "lucide-react";

// Tracks Caps Lock for a focused input. Browsers only expose the Caps Lock state
// on keyboard events, so the warning appears on the first key press while focused.
export function useCapsLock() {
  const [capsLockOn, setCapsLockOn] = useState(false);
  const stateKnown = useRef(false);

  const readState = (event: KeyboardEvent<HTMLInputElement>) => {
    stateKnown.current = true;
    setCapsLockOn(event.getModifierState("CapsLock"));
  };

  // macOS reports the new state on Caps Lock key events (it may send only keydown when
  // turning it on and only keyup when turning it off). Elsewhere those events can report
  // the pre-toggle state (e.g. Chrome on Linux), so a keydown flips the last state read
  // from another key, and stays hidden until such a key has been pressed.
  const onCapsLockKey = (event: KeyboardEvent<HTMLInputElement>) => {
    if (/Mac|iPhone|iPad/.test(navigator.platform)) return readState(event);
    if (event.type === "keydown" && !event.repeat && stateKnown.current) {
      setCapsLockOn((on) => !on);
    }
  };

  const onKeyEvent = (event: KeyboardEvent<HTMLInputElement>) =>
    event.key === "CapsLock" ? onCapsLockKey(event) : readState(event);

  return {
    capsLockOn,
    onKeyDown: onKeyEvent,
    onKeyUp: onKeyEvent,
    onBlur: () => {
      stateKnown.current = false;
      setCapsLockOn(false);
    },
  };
}

// The live region stays mounted so screen readers announce the warning when it appears.
export function CapsLockWarning({ id, show }: { id: string; show: boolean }) {
  return (
    <div role="status" aria-live="polite">
      {show && (
        <p id={id} className="flex items-center gap-1 text-xs text-amber-700 mt-1">
          <AlertTriangle size={14} aria-hidden="true" />
          Caps Lock is on
        </p>
      )}
    </div>
  );
}
