"use client";

import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { FOREIGN_CURRENCIES, rateWarning } from "@/lib/api/service-requests";
import { useLastRates } from "@/lib/use-last-rates";
import { cn } from "@/lib/utils";

import type { Fx } from "./model";
import { Computed, Field } from "./parts";

type Props = {
  /** Field ids start with this, e.g. "ticket-pricing" gives ticket-pricing_currency and ticket-pricing_rate. */
  id: string;
  fx: Fx;
  /** The currency is fixed (a credit client's): shown, not chosen. */
  fixed?: string | null;
  currency: string;
  rate: string;
  onCurrency: (value: string) => void;
  onRate: (value: string) => void;
  currencyError?: string;
  rateError?: string;
  rateHint?: string;
};

/**
 * A section's currency and its rate to Naira, typed on the transaction. A
 * currency already used by an earlier section keeps that rate (one rate per
 * currency), so its rate is shown, not typed.
 */
export function CurrencyFields({ id, fx, fixed, currency, rate, onCurrency, onRate, currencyError, rateError, rateHint }: Props) {
  const code = fixed || currency;
  const rateLabel = `Rate (₦ per ${code || "unit"})`;
  const lastRates = useLastRates();
  const warning = fx?.locked || rateError ? "" : rateWarning(code, rate, lastRates);
  return (
    <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
      <Field id={`${id}_currency`} label="Currency" required error={currencyError}>
        {fixed ? (
          <p id={`${id}_currency`} className="flex h-9 items-center rounded-md bg-muted/60 px-3 text-sm">
            {fixed}
          </p>
        ) : (
          <Select value={currency || undefined} onValueChange={onCurrency}>
            <SelectTrigger id={`${id}_currency`} className="w-full" aria-invalid={Boolean(currencyError)}>
              <SelectValue placeholder="Choose" />
            </SelectTrigger>
            <SelectContent>
              {FOREIGN_CURRENCIES.map((option) => (
                <SelectItem key={option} value={option}>
                  {option}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      </Field>
      {fx?.locked ? (
        <Computed
          label={rateLabel}
          value={fx.rate === null ? "—" : fx.rate.toLocaleString("en-NG", { maximumFractionDigits: 6 })}
          hint={`${code} already has this rate on this transaction.`}
        />
      ) : (
        <Field id={`${id}_rate`} label={rateLabel} required error={rateError} hint={rateHint}>
          <Input
            id={`${id}_rate`}
            value={rate}
            inputMode="decimal"
            onChange={(event) => onRate(event.target.value)}
            aria-invalid={Boolean(rateError)}
            aria-describedby={rateError ? `${id}_rate-error` : undefined}
            className={cn(rateError && "border-destructive", warning && "border-amber-500")}
          />
          {warning ? (
            <p role="status" className="text-xs text-amber-800 dark:text-amber-200">
              {warning}
            </p>
          ) : null}
        </Field>
      )}
    </div>
  );
}
