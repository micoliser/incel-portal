"use client";

import { ArrowRight, BedDouble, Check, FileCheck2, Luggage, Plane, Sparkles, Undo2 } from "lucide-react";

import { SERVICES, type ServiceKind } from "@/lib/api/service-requests";
import { cn } from "@/lib/utils";

import { SERVICE_CHOICES } from "./model";

const ICONS: Record<ServiceKind, typeof Plane> = {
  ticket: Plane,
  visa: FileCheck2,
  hotel: BedDouble,
  other_service: Sparkles,
  travel_package: Luggage,
  refund: Undo2,
};

/** Every service on the first step, refunds last. */
const CHOICES: Array<{ service: ServiceKind; text: string }> = [
  ...SERVICE_CHOICES,
  { service: "refund", text: "Money back to a client, in part or in full, on a transaction that went through." },
];

/**
 * The first step of every request: one card per service. `allowed` limits the
 * cards to the services this person may submit (all when unknown); `chosen` is
 * shown as selected.
 */
export function ServiceCards({
  allowed,
  chosen,
  onPick,
}: {
  allowed?: string[];
  chosen: ServiceKind | null;
  onPick: (service: ServiceKind) => void;
}) {
  return (
    <div role="radiogroup" aria-label="Service" className="grid gap-3 sm:grid-cols-2">
      {CHOICES.filter((option) => !allowed || allowed.includes(option.service)).map((option) => {
        const Icon = ICONS[option.service];
        const selected = chosen === option.service;
        return (
          <button
            key={option.service}
            type="button"
            role="radio"
            aria-checked={selected}
            onClick={() => onPick(option.service)}
            className={cn(
              "group flex items-start gap-4 rounded-xl border p-5 text-left outline-none transition-[border-color,background-color,box-shadow] duration-150",
              "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background",
              selected
                ? "border-[#0d47a1] bg-[#0d47a1]/[0.04] shadow-[0_0_0_1px_#0d47a1] dark:border-[#38bdf8] dark:shadow-[0_0_0_1px_#38bdf8]"
                : "border-border hover:border-foreground/30 hover:bg-muted/30",
            )}
          >
            <span
              className={cn(
                "flex size-11 shrink-0 items-center justify-center rounded-lg transition-colors",
                selected ? "bg-[#0d47a1] text-white" : "bg-[#0d47a1]/10 text-[#0d47a1] dark:text-[#38bdf8]",
              )}
            >
              <Icon className="size-5" aria-hidden="true" />
            </span>
            <span className="min-w-0 flex-1">
              <span className="flex items-center gap-2 font-semibold text-foreground">
                {SERVICES[option.service].label}
                {selected ? <Check className="size-4 text-[#0d47a1] dark:text-[#38bdf8]" aria-hidden="true" /> : null}
              </span>
              <span className="mt-1 block text-sm text-muted-foreground">{option.text}</span>
            </span>
            <ArrowRight
              className="mt-3 size-4 text-muted-foreground transition-transform duration-150 group-hover:translate-x-0.5"
              aria-hidden="true"
            />
          </button>
        );
      })}
    </div>
  );
}
