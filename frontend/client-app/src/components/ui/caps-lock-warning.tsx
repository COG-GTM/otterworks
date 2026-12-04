import { useRef, useState, type KeyboardEvent } from "react";
import { AlertTriangle } from "lucide-react";

// Tracks Caps Lock for a focused input. Browsers only expose the Caps Lock state
// on keyboard events, so the warning appears on the first key press while focused.
export function useCapsLock() {
  const [capsLockOn, setCapsLockOn] = useState(false);
  const stateKnown = useRef(false);
  const capsLockKeyDown = useRef(false);

  const readState = (event: KeyboardEvent<HTMLInputElement>) => {
    stateKnown.current = true;
    setCapsLockOn(event.getModifierState("CapsLock"));
  };

  // Events for the Caps Lock key itself can report the pre-toggle state (e.g. Chrome
  // on Linux), so a press of that key flips the last state read from another key.
  // Until such a key has been pressed the state is unknown and the warning stays hidden.
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "CapsLock") return readState(event);
    if (event.repeat) return;
    capsLockKeyDown.current = true;
    if (stateKnown.current) setCapsLockOn((on) => !on);
  };

  // macOS may send only keydown when Caps Lock turns on and only keyup when it turns
  // off, but reports the new state correctly, so its keyup is trusted as is.
  const onKeyUp = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "CapsLock") return readState(event);
    const pressedHere = capsLockKeyDown.current;
    capsLockKeyDown.current = false;
    if (/Mac|iPhone|iPad/.test(navigator.platform)) return readState(event);
    if (!pressedHere && stateKnown.current) setCapsLockOn((on) => !on);
  };

  return {
    capsLockOn,
    onKeyDown,
    onKeyUp,
    onBlur: () => {
      stateKnown.current = false;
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
