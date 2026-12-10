"use client";

import { Check } from "lucide-react";

import { cn } from "@/lib/utils";

type Props<T extends string> = {
  /** The steps, named for the service (the third step differs). */
  steps: Array<{ id: T; label: string; short: string }>;
  current: T;
  /** The furthest step reached; any step up to it can be revisited. */
  reached: number;
  /** Steps shown as done but not reachable (they cannot be changed). */
  locked?: T[];
  onGo: (step: T) => void;
};

/**
 * Where you are in the request. Steps already reached are buttons, so you can
 * go back to any of them; later ones are shown but not reachable yet. On a
 * phone it collapses to "Step 3 of 6" and a progress bar.
 */
export function Stepper<T extends string>({ steps: STEPS, current, reached, locked, onGo }: Props<T>) {
  const index = STEPS.findIndex((step) => step.id === current);
  return (
    <nav aria-label="Request steps">
      <div className="sm:hidden">
        <div className="h-1 overflow-hidden rounded-full bg-muted" aria-hidden="true">
          <div
            className="h-full rounded-full bg-[#0d47a1] transition-[width] duration-300 ease-out dark:bg-[#38bdf8]"
            style={{ width: `${((index + 1) / STEPS.length) * 100}%` }}
          />
        </div>
        <p className="mt-1.5 text-right text-xs text-muted-foreground">
          {index < STEPS.length - 1 ? `Next: ${STEPS[index + 1].label}` : "Last step"}
        </p>
      </div>
      <ol className="hidden sm:flex items-center">
        {STEPS.map((step, i) => {
          const done = i < index;
          const active = i === index;
          const reachable = i <= reached && !active && !locked?.includes(step.id);
          return (
            <li key={step.id} className={cn("flex items-center", i < STEPS.length - 1 && "flex-1")}>
              <button
                type="button"
                disabled={!reachable}
                onClick={() => onGo(step.id)}
                aria-current={active ? "step" : undefined}
                className={cn(
                  "group flex shrink-0 items-center gap-2 rounded-md py-1 pr-2 text-left outline-none transition-colors",
                  "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background",
                  reachable && "cursor-pointer",
                )}
              >
                <span
                  className={cn(
                    "flex size-7 items-center justify-center rounded-full text-xs font-semibold tabular-nums transition-colors",
                    active && "bg-[#0d47a1] text-white shadow-[0_2px_6px_rgba(13,71,161,0.35)]",
                    done && "bg-[#0d47a1]/10 text-[#0d47a1] group-hover:bg-[#0d47a1]/20 dark:bg-[#38bdf8]/15 dark:text-[#38bdf8]",
                    !active && !done && "border border-border text-muted-foreground",
                    !active && !done && reachable && "group-hover:border-foreground/40 group-hover:text-foreground",
                  )}
                >
                  {done ? <Check className="size-3.5" aria-hidden="true" /> : i + 1}
                </span>
                <span
                  className={cn(
                    "text-xs font-medium whitespace-nowrap",
                    active ? "text-foreground" : done ? "text-foreground/80 group-hover:text-foreground" : "text-muted-foreground",
                  )}
                >
                  <span className="lg:hidden">{step.short}</span>
                  <span className="hidden lg:inline">{step.label}</span>
                  {done ? <span className="sr-only"> (done)</span> : null}
                </span>
              </button>
              {i < STEPS.length - 1 ? (
                <span
                  aria-hidden="true"
                  className={cn("mx-2 h-px flex-1 transition-colors", i < index ? "bg-[#0d47a1]/40 dark:bg-[#38bdf8]/40" : "bg-border")}
                />
              ) : null}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
