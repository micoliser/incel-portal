"use client";

import { Copy } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatMoney } from "@/lib/api/clients";
import { parseAmount } from "@/lib/api/service-requests";
import { cn } from "@/lib/utils";

import { currencyOf, inCurrency, personTone, toNaira, type Fx, type PersonFigures, type PersonPrice } from "./model";
import { Computed, Field } from "./parts";

const naira = (value: number | null) => (value === null ? "—" : formatMoney(value, "NGN"));
const symbol = (fx: Fx) => (fx ? fx.currency || "other currency" : "₦");
/** The Naira amount under an amount typed in another currency. */
const nairaHint = (amount: number | null, fx: Fx) => {
  if (!fx) return undefined;
  const value = toNaira(amount, fx);
  return value === null ? `In Naira at the ${currencyOf(fx)} rate.` : `= ${naira(value)}`;
};
const withNaira = (amount: number | null, fx: Fx) =>
  amount === null ? "—" : fx ? `${inCurrency(amount, fx)} (${naira(toNaira(amount, fx))})` : naira(amount);

type Person = { index: number; name: string; price: PersonPrice };

type Props = {
  /** The named people, each with their row of prices. */
  people: Person[];
  /** Their numbers, in the same order. */
  figures: PersonFigures[];
  /** A ticket's airline discount is used: each person's cost is worked out from it. */
  discount: boolean;
  discountFx: Fx;
  pricingFx: Fx;
  /** Field ids start with it: `${idPrefix}-${row}-${field}`. */
  idPrefix: string;
  /** The message for one person's field (by their row), if any. */
  error: (row: number, field: keyof PersonPrice) => string | undefined;
  onChange: (row: number, field: keyof PersonPrice, value: string) => void;
  /** Give everyone the first person's prices. */
  onCopyFirst: () => void;
  /** "passenger", "guest"…: for the copy button. */
  noun: string;
};

/**
 * Each person's prices under their name (2026-12-09): the fields a whole
 * booking had, the same rules, and the request's prices are their totals.
 * One person looks as a single booking always did.
 */
export function PersonPrices({ people, figures, discount, discountFx, pricingFx, idPrefix, error, onChange, onCopyFirst, noun }: Props) {
  const many = people.length > 1;
  return (
    <div className="space-y-4">
      {people.map((person, n) => {
        const f = figures[n];
        const id = (field: string) => `${idPrefix}-${person.index}-${field}`;
        const invalid = (field: keyof PersonPrice) => {
          const message = error(person.index, field);
          return {
            "aria-invalid": Boolean(message),
            "aria-describedby": message ? `${id(field)}-error` : undefined,
            className: cn(message && "border-destructive"),
          };
        };
        const input = (field: keyof PersonPrice) => (
          <Input
            id={id(field)}
            inputMode="decimal"
            value={person.price[field]}
            onChange={(event) => onChange(person.index, field, event.target.value)}
            {...invalid(field)}
          />
        );
        const fields = (
          <div className="space-y-5">
            {discount ? (
              <div className="grid gap-x-4 gap-y-5 sm:grid-cols-3">
                <Field
                  id={id("published_fare")}
                  label={`Published fare (${symbol(discountFx)})`}
                  required
                  error={error(person.index, "published_fare")}
                  hint={nairaHint(parseAmount(person.price.published_fare), discountFx) ?? "The airline's fare."}
                >
                  {input("published_fare")}
                </Field>
                <Field
                  id={id("net_commission")}
                  label={`Net commission (${symbol(discountFx)})`}
                  required
                  error={error(person.index, "net_commission")}
                  hint={nairaHint(parseAmount(person.price.net_commission), discountFx) ?? "After withholding tax."}
                >
                  {input("net_commission")}
                </Field>
                <Field
                  id={id("commission_given")}
                  label={`Commission given (${symbol(discountFx)})`}
                  required
                  error={error(person.index, "commission_given")}
                  hint={nairaHint(parseAmount(person.price.commission_given), discountFx) ?? "To the customer."}
                >
                  {input("commission_given")}
                </Field>
                <Computed
                  label="Balance commission"
                  hint="Net commission − commission given: what the company keeps."
                  value={withNaira(f?.balanceCommission ?? null, discountFx)}
                  tone={f && f.balanceCommission !== null && f.balanceCommission < 0 ? "bad" : undefined}
                />
              </div>
            ) : null}
            <div className="grid gap-x-4 gap-y-5 sm:grid-cols-3">
              <Field
                id={id("selling_price")}
                label={`Selling price (${symbol(pricingFx)})`}
                required
                error={error(person.index, "selling_price")}
                hint={nairaHint(f?.selling ?? null, pricingFx)}
              >
                {input("selling_price")}
              </Field>
              {discount ? (
                <Computed
                  label={`Cost price (${symbol(pricingFx)})`}
                  value={inCurrency(f?.costFromDiscount ?? null, pricingFx)}
                  hint={
                    currencyOf(discountFx) === currencyOf(pricingFx)
                      ? `Published fare − net commission.${pricingFx ? ` ${nairaHint(f?.cost ?? null, pricingFx)}` : ""}`
                      : `Published fare − net commission, converted at the rates. ${nairaHint(f?.cost ?? null, pricingFx) ?? ""}`.trim()
                  }
                />
              ) : (
                <Field
                  id={id("cost_price")}
                  label={`Cost price (${symbol(pricingFx)})`}
                  required
                  error={error(person.index, "cost_price")}
                  hint={nairaHint(f?.cost ?? null, pricingFx)}
                >
                  {input("cost_price")}
                </Field>
              )}
              <Computed
                label="Revenue"
                value={inCurrency(f?.revenue ?? null, pricingFx)}
                hint={pricingFx && f ? `= ${naira(f.revenueNaira)}` : undefined}
                tone={f ? personTone(f) : undefined}
              />
            </div>
          </div>
        );
        if (!many) return <div key={person.index}>{fields}</div>;
        return (
          <fieldset key={person.index} className="rounded-lg border border-border px-4 pt-2 pb-4">
            <legend className="flex items-center gap-2 px-1.5 text-sm font-semibold text-foreground">
              <span className="text-xs font-normal tabular-nums text-muted-foreground">{n + 1}</span>
              {person.name}
            </legend>
            {n === 0 ? (
              <div className="-mt-1 mb-3 flex justify-end">
                <Button type="button" variant="ghost" size="sm" className="h-7 text-xs text-[#0d47a1] dark:text-[#38bdf8]" onClick={onCopyFirst}>
                  <Copy className="mr-1.5 size-3.5" aria-hidden="true" />
                  Use these prices for every {noun}
                </Button>
              </div>
            ) : null}
            {fields}
          </fieldset>
        );
      })}
    </div>
  );
}
