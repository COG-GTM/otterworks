import { useRef, useState, type KeyboardEvent } from "react";
import { AlertTriangle } from "lucide-react";

// Tracks Caps Lock for a focused input. Browsers only expose the Caps Lock state
// on keyboard events, so the warning appears on the first key press while focused.
export function useCapsLock() {
  const [capsLockOn, setCapsLockOn] = useState(false);
  const capsLockKeyDown = useRef(false);

  // Events for the Caps Lock key itself report a stale modifier state on some
  // platforms (e.g. Chrome on Linux), so that key toggles the state instead.
  // macOS sends only keyup when Caps Lock is turned off, hence the keydown tracking.
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "CapsLock") {
      setCapsLockOn(event.getModifierState("CapsLock"));
    } else if (!event.repeat) {
      capsLockKeyDown.current = true;
      setCapsLockOn((on) => !on);
    }
  };

  const onKeyUp = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "CapsLock") {
      setCapsLockOn(event.getModifierState("CapsLock"));
    } else if (capsLockKeyDown.current) {
      capsLockKeyDown.current = false;
    } else {
      setCapsLockOn((on) => !on);
    }
  };

  return {
    capsLockOn,
    onKeyDown,
    onKeyUp,
    onBlur: () => {
      capsLockKeyDown.current = false;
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
