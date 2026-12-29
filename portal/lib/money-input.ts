// Money as people type it (2026-12-22): grouped in thousands with commas, so
// a missing or extra zero shows. The value kept and sent has no commas.

/** Digits and one decimal point only: what the user meant, without the commas. */
export function ungroup(typed: string): string {
  let seenPoint = false;
  let kept = "";
  for (const character of typed) {
    if (character >= "0" && character <= "9") kept += character;
    else if (character === "." && !seenPoint) {
      seenPoint = true;
      kept += character;
    }
  }
  return kept;
}

/** "1500000.5" → "1,500,000.5". Anything that is not a plain number is shown as it is. */
export function groupThousands(raw: string): string {
  const value = raw.replace(/,/g, "");
  if (!/^\d*\.?\d*$/.test(value)) return raw;
  const [whole, fraction] = value.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return fraction === undefined ? grouped : `${grouped}.${fraction}`;
}

/** Where the caret goes in `shown` to sit after `kept` digits or points. */
export function caretAfter(shown: string, kept: number): number {
  let count = 0;
  let index = 0;
  while (index < shown.length && count < kept) {
    if (shown[index] !== ",") count += 1;
    index += 1;
  }
  return index;
}

/**
 * The value after a keystroke in a grouped field, and where the caret goes
 * (in kept characters). Deleting a comma deletes the digit before it.
 */
export function afterTyping(typed: string, caret: number, previous: string, shownBefore: string) {
  let value = ungroup(typed);
  let kept = ungroup(typed.slice(0, caret)).length;
  if (value === ungroup(previous) && typed.length < shownBefore.length && kept > 0) {
    const before = ungroup(typed.slice(0, caret));
    value = before.slice(0, -1) + ungroup(typed.slice(caret));
    kept -= 1;
  }
  return { value, kept };
}
