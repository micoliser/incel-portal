"use client";

import { BedDouble, FileCheck2, Plane, Plus, Sparkles, Trash2, Wand2 } from "lucide-react";

import { SuggestInput } from "@/components/service-requests/suggest-input";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatMoney } from "@/lib/api/clients";
import { type ComponentKind, type SuggestedField } from "@/lib/api/service-requests";
import { type TripValues } from "@/lib/flights";
import { cn } from "@/lib/utils";

import { CurrencyFields } from "./currency-fields";
import {
  COMPONENT_LABEL,
  COMPONENT_PEOPLE,
  EMPTY_PRICE,
  PREFILLS,
  newComponent,
  packageParts,
  pricedPeople,
  withComponentPeople,
  type ComponentValues,
  type Errors,
  type Fx,
  type PersonPrice,
  type TicketValues,
} from "./model";
import { PersonPrices } from "./person-prices";
import { Field, Toggle } from "./parts";
import { TripFields } from "./trip-fields";

const ICONS = { ticket: Plane, hotel: BedDouble, visa: FileCheck2, other_service: Sparkles } as const;
const KINDS: ComponentKind[] = ["ticket", "hotel", "visa", "other_service"];
const naira = (value: number | null) => (value === null ? "—" : formatMoney(value, "NGN"));

type Props = {
  values: TicketValues;
  errors: Errors;
  /** The package's pricing currency (null for Naira): every component's prices are typed in it. */
  pricingFx: Fx;
  onChange: (components: ComponentValues[]) => void;
};

/**
 * The package's flights, hotels, visas and other services. Each has the same
 * fields and rules as a standalone request of that service; the fields the
 * package already knows (travellers, dates, primary vendor) are filled in and
 * follow it until they are changed here.
 */
export function PackageComponents({ values, errors, pricingFx, onChange }: Props) {
  const components = values.components;
  const parts = packageParts(values, pricingFx);
  const counts: Record<ComponentKind, number> = { ticket: 0, hotel: 0, visa: 0, other_service: 0 };

  const update = (index: number, field: keyof ComponentValues, value: unknown) => {
    onChange(
      components.map((component, i) => {
        if (i !== index) return component;
        const prefilled = field in PREFILLS[component.kind];
        const edited = prefilled && !component.edited.includes(field) ? [...component.edited, field] : component.edited;
        // Each person's prices follow them when the list changes.
        return withComponentPeople(component, { ...component, [field]: value, edited });
      }),
    );
  };

  /** A flight's trip type, route, dates or flights: fields changed here no longer follow the package. */
  const updateTrip = (index: number, changes: Partial<TripValues>) => {
    onChange(
      components.map((component, i) =>
        i === index ? { ...component, ...changes, edited: [...new Set([...component.edited, ...Object.keys(changes)])] } : component,
      ),
    );
  };

  /** One person's price field in a component (their row in its people list). */
  const setPrice = (index: number, row: number, field: keyof PersonPrice, value: string) => {
    onChange(
      components.map((component, i) => {
        if (i !== index) return component;
        const names = component[COMPONENT_PEOPLE[component.kind].field];
        const prices = names.map((_name, j) => component.prices[j] ?? { ...EMPTY_PRICE });
        prices[row] = { ...prices[row], [field]: value };
        return { ...component, prices };
      }),
    );
  };

  /** Everyone in a component takes its first named person's prices. */
  const copyFirst = (index: number) => {
    onChange(
      components.map((component, i) => {
        if (i !== index) return component;
        const names = component[COMPONENT_PEOPLE[component.kind].field];
        const people = pricedPeople(names, component.prices);
        if (!people.length) return component;
        return { ...component, prices: names.map(() => ({ ...people[0].price })) };
      }),
    );
  };

  return (
    <div className="space-y-5">
      {components.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border px-4 py-8 text-center">
          <p className="text-sm font-medium text-foreground">Nothing in the package yet</p>
          <p className="mt-1 text-xs text-muted-foreground">Add the flights, hotels, visas and other services it includes.</p>
        </div>
      ) : null}

      {components.map((component, index) => {
        counts[component.kind] += 1;
        const number = counts[component.kind];
        const label = `${COMPONENT_LABEL[component.kind]} ${number}`;
        const Icon = ICONS[component.kind];
        const f = parts[index];
        const id = (field: string) => `component-${component.key}-${field}`;
        const err = (field: string) => errors[`components.${index}.${field}`];
        const invalid = (field: string) => ({
          "aria-invalid": Boolean(err(field)),
          "aria-describedby": err(field) ? `${id(field)}-error` : undefined,
          className: cn(err(field) && "border-destructive"),
        });
        const filledIn = (field: keyof ComponentValues) =>
          field in PREFILLS[component.kind] && !component.edited.includes(field) ? "From the package. You can change it." : undefined;
        const text = (field: keyof ComponentValues, props: React.ComponentProps<typeof Input> = {}) => (
          <Input
            id={id(field)}
            value={component[field] as string}
            onChange={(event) => update(index, field, event.target.value)}
            {...invalid(field)}
            {...props}
            className={cn(invalid(field).className, props.className)}
          />
        );
        const suggest = (field: keyof ComponentValues & SuggestedField, max: number) => (
          <SuggestInput
            id={id(field)}
            service={component.kind}
            field={field}
            value={component[field] as string}
            onValueChange={(value) => update(index, field, value)}
            maxLength={max}
            {...invalid(field)}
          />
        );
        const field = (
          name: keyof ComponentValues,
          title: string,
          control: React.ReactNode,
          options: { required?: boolean; hint?: string; className?: string } = {},
        ) => (
          <Field
            id={id(name)}
            label={title}
            required={options.required}
            error={err(name)}
            hint={options.hint ?? filledIn(name)}
            className={options.className}
          >
            {control}
          </Field>
        );
        const people = (name: "passengers" | "guests" | "applicants" | "beneficiaries", one: string, many = `${one}s`) => {
          const list = component[name];
          return (
            <div className="sm:col-span-2">
              <span className="text-sm font-medium">
                {many}<span className="text-destructive-text"> *</span>
              </span>
              <ol className="mt-1.5 space-y-2">
                {list.map((person, i) => (
                  <li key={i} className="flex items-center gap-2">
                    <Input
                      aria-label={`${label} ${one.toLowerCase()} ${i + 1}`}
                      value={person}
                      maxLength={150}
                      placeholder="SURNAME/FIRST NAME"
                      aria-invalid={Boolean(err(name)) && !person.trim()}
                      onChange={(event) => update(index, name, list.map((p, j) => (j === i ? event.target.value : p)))}
                    />
                    {list.length > 1 ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={`Remove ${one.toLowerCase()} ${i + 1} from ${label}`}
                        onClick={() => update(index, name, list.filter((_, j) => j !== i))}
                      >
                        <Trash2 className="size-4" />
                      </Button>
                    ) : null}
                  </li>
                ))}
              </ol>
              <div className="mt-1.5 flex flex-wrap items-center gap-x-3">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-[#0d47a1] dark:text-[#38bdf8]"
                  onClick={() => update(index, name, [...list, ""])}
                >
                  <Plus className="mr-1.5 size-3.5" />
                  Add {one.toLowerCase()}
                </Button>
                {filledIn(name) ? <span className="text-xs text-muted-foreground">{filledIn(name)}</span> : null}
              </div>
              {err(name) ? <p className="mt-1 text-xs text-destructive-text">{err(name)}</p> : null}
            </div>
          );
        };

        return (
          <section
            key={component.key}
            aria-label={label}
            className="rounded-lg border border-border bg-background/40 transition-colors focus-within:border-[#0d47a1]/40"
          >
            <header className="flex items-center justify-between gap-2 border-b border-border px-4 py-3">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
                <span className="flex size-7 items-center justify-center rounded-md bg-[#0d47a1]/10 text-[#0d47a1] dark:text-[#38bdf8]">
                  <Icon className="size-4" aria-hidden="true" />
                </span>
                {label}
                {f.selling !== null ? <span className="font-normal text-muted-foreground tabular-nums">· {naira(f.selling)}</span> : null}
              </h3>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => onChange(components.filter((_, i) => i !== index))}
                aria-label={`Remove ${label}`}
              >
                <Trash2 className="mr-1.5 size-4" />
                Remove
              </Button>
            </header>

            <div className="grid gap-x-4 gap-y-5 p-4 sm:grid-cols-2">
              {component.kind === "ticket" ? (
                <>
                  {people("passengers", "Passenger")}
                  {field("airline", "Airline", suggest("airline", 100), { required: true })}
                  {field(
                    "pnr",
                    "PNR / booking reference",
                    text("pnr", { maxLength: 8, placeholder: "e.g. AB3ZKB", className: "font-mono uppercase placeholder:normal-case" }),
                    { required: true, hint: "5 to 8 letters and numbers." },
                  )}
                  <TripFields
                    values={component}
                    id={id}
                    within={label}
                    error={err}
                    hint={filledIn}
                    onChange={(changes) => updateTrip(index, changes)}
                  />
                  {field("vendor", "Vendor / processing agent", suggest("vendor", 150), { required: true })}
                </>
              ) : null}

              {component.kind === "hotel" ? (
                <>
                  {people("guests", "Guest")}
                  {field("check_in", "Check-in date", text("check_in", { type: "date" }), { required: true })}
                  {field("check_out", "Check-out date", text("check_out", { type: "date", min: component.check_in || undefined }), {
                    required: true,
                  })}
                  {field("hotel_name", "Hotel name", suggest("hotel_name", 150), { required: true })}
                  {field("location", "Location (city, country)", suggest("location", 150), { required: true })}
                  {field("room_type", "Room type", text("room_type", { maxLength: 150 }), { hint: "e.g. Deluxe double." })}
                  {field("vendor", "Vendor / booking platform", suggest("vendor", 150), { required: true })}
                </>
              ) : null}

              {component.kind === "visa" ? (
                <>
                  {people("applicants", "Applicant")}
                  {field("country", "Visa country", suggest("country", 100), { required: true })}
                  {field("visa_type", "Visa type", suggest("visa_type", 100), { required: true })}
                  {field("vendor", "Vendor / processing agent", suggest("vendor", 150), { required: true })}
                </>
              ) : null}

              {component.kind === "other_service" ? (
                <>
                  {people("beneficiaries", "Person", "People")}
                  {field("service_type", "Service type", suggest("service_type", 100), {
                    required: true,
                    hint: "Car hire, insurance, certificate and so on.",
                  })}
                  {field("provider", "Service provider / company", suggest("provider", 150), { required: true })}
                  {field("service_date", "Service date", text("service_date", { type: "date" }), { required: true })}
                  {field("duration", "Duration", text("duration", { maxLength: 100 }), { required: true, hint: "e.g. 30 days." })}
                  {field("vendor", "Vendor / supplier", suggest("vendor", 150), { required: true })}
                </>
              ) : null}
            </div>

            <div className="space-y-4 border-t border-border p-4">
              {component.kind === "ticket" ? (
                <div className="space-y-4">
                  <Toggle
                    checked={component.discount}
                    onChange={(value) => update(index, "discount", value)}
                    label="Airline commission"
                  />
                  {component.discount ? (
                    <div className="space-y-4">
                      <Toggle
                        checked={component.discount_fx}
                        onChange={(value) => update(index, "discount_fx", value)}
                        label="Discount in another currency"
                      />
                      {f.discountFx ? (
                        <CurrencyFields
                          id={id("discount")}
                          fx={f.discountFx}
                          currency={component.discount_currency}
                          rate={component.discount_rate}
                          onCurrency={(value) => update(index, "discount_currency", value)}
                          onRate={(value) => update(index, "discount_rate", value)}
                          currencyError={err("discount_currency")}
                          rateError={err("discount_rate")}
                        />
                      ) : null}
                      <p className="text-sm text-muted-foreground">
                        Each passenger&apos;s published fare and commissions are entered with their prices below.
                      </p>
                    </div>
                  ) : null}
                </div>
              ) : null}
              <PersonPrices
                people={pricedPeople(component[COMPONENT_PEOPLE[component.kind].field], component.prices)}
                figures={f.people}
                discount={component.kind === "ticket" && component.discount}
                discountFx={f.discountFx}
                pricingFx={pricingFx}
                idPrefix={id("prices")}
                noun={COMPONENT_PEOPLE[component.kind].one.toLowerCase()}
                error={(row, name) => err(`prices.${row}.${name}`)}
                onChange={(row, name, value) => setPrice(index, row, name, value)}
                onCopyFirst={() => copyFirst(index)}
              />
              {pricedPeople(component[COMPONENT_PEOPLE[component.kind].field], component.prices).length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  Add the {COMPONENT_PEOPLE[component.kind].many.toLowerCase()} above to enter their prices.
                </p>
              ) : null}
              {err("prices") ? <p className="text-sm text-destructive-text">{err("prices")}</p> : null}
            </div>
          </section>
        );
      })}

      <div>
        <p className="mb-2 text-xs font-medium text-muted-foreground">Add to the package</p>
        <div className="flex flex-wrap gap-2">
          {KINDS.map((kind) => {
            const Icon = ICONS[kind];
            return (
              <Button key={kind} type="button" variant="outline" size="sm" onClick={() => onChange([...components, newComponent(kind, values)])}>
                <Icon className="mr-1.5 size-4" aria-hidden="true" />
                {COMPONENT_LABEL[kind]}
              </Button>
            );
          })}
        </div>
        <p className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground">
          <Wand2 className="size-3.5" aria-hidden="true" />
          Travellers, travel dates and the primary vendor are filled in for you.
        </p>
      </div>
      {errors.components ? <p className="text-sm text-destructive-text">{errors.components}</p> : null}
    </div>
  );
}
