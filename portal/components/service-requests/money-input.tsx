"use client";

import { useLayoutEffect, useRef } from "react";

import { Input } from "@/components/ui/input";
import { afterTyping, caretAfter, groupThousands } from "@/lib/money-input";

type Props = Omit<React.ComponentProps<typeof Input>, "value" | "onChange" | "inputMode" | "type"> & {
  value: string;
  /** The amount without commas. */
  onValueChange: (value: string) => void;
};

/** An amount, shown with commas in thousands as it is typed (2026-12-22). */
export function MoneyInput({ value, onValueChange, ...props }: Props) {
  const ref = useRef<HTMLInputElement>(null);
  const caret = useRef<number | null>(null);
  const shown = groupThousands(value);

  useLayoutEffect(() => {
    const input = ref.current;
    if (caret.current === null || !input || document.activeElement !== input) return;
    const position = caretAfter(input.value, caret.current);
    input.setSelectionRange(position, position);
    caret.current = null;
  }, [shown]);

  return (
    <Input
      {...props}
      ref={ref}
      type="text"
      inputMode="decimal"
      autoComplete="off"
      value={shown}
      onChange={(event) => {
        const typed = event.target.value;
        const { value: next, kept } = afterTyping(typed, event.target.selectionStart ?? typed.length, value, shown);
        caret.current = kept;
        onValueChange(next);
      }}
    />
  );
}
