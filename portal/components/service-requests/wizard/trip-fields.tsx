"use client";

import { Plus, Trash2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { MAX_FLIGHTS, MIN_FLIGHTS, TRIPS, changeTrip, type Flight, type TripValues } from "@/lib/flights";
import { cn } from "@/lib/utils";

import { Field, Segmented } from "./parts";

const ROUTE_INPUT = "font-mono uppercase placeholder:normal-case";

/**
 * A ticket's trip type, then its route and dates, or a row for each flight.
 * Used by the ticket form and by a package's flights; sits in a two-column grid.
 */
export function TripFields({
  values,
  id,
  within = "",
  error,
  hint,
  onChange,
}: {
  values: TripValues;
  id: (field: string) => string;
  /** Which part of a package it is ("Flight 2"), for the labels of its rows. */
  within?: string;
  error: (field: string) => string | undefined;
  hint?: (field: "departure_date" | "return_date") => string | undefined;
  /** The fields that changed, and the field whose message is out of date (all of them when not given). */
  onChange: (changes: Partial<TripValues>, field?: string) => void;
}) {
  const input = (field: string, value: string, change: (value: string) => void, props: React.ComponentProps<typeof Input>) => (
    <Input
      id={id(field)}
      value={value}
      onChange={(event) => change(event.target.value)}
      aria-invalid={Boolean(error(field))}
      aria-describedby={error(field) ? `${id(field)}-error` : undefined}
      {...props}
      className={cn(error(field) && "border-destructive", props.className)}
    />
  );
  const setFlight = (index: number, field: keyof Flight, value: string) =>
    onChange(
      { flights: values.flights.map((flight, i) => (i === index ? { ...flight, [field]: value } : flight)) },
      `flights.${index}.${field}`,
    );

  return (
    <>
      <div className="space-y-1.5 sm:col-span-2">
        <span className="block text-sm font-medium">Trip type</span>
        <Segmented
          name={within ? `${within} trip type` : "Trip type"}
          value={values.trip}
          options={TRIPS}
          onChange={(trip) => {
            if (trip !== values.trip) onChange(changeTrip(values, trip));
          }}
        />
      </div>

      {values.trip !== "multiple" ? (
        <>
          <Field id={id("departure_date")} label="Departure date" required error={error("departure_date")} hint={hint?.("departure_date")}>
            {input("departure_date", values.departure_date, (value) => onChange({ departure_date: value }, "departure_date"), { type: "date" })}
          </Field>
          {values.trip === "return" ? (
            <Field id={id("return_date")} label="Return date" required error={error("return_date")} hint={hint?.("return_date")}>
              {input("return_date", values.return_date, (value) => onChange({ return_date: value }, "return_date"), {
                type: "date",
                min: values.departure_date || undefined,
              })}
            </Field>
          ) : null}
          <Field id={id("route")} label="Route" required error={error("route")} hint="Airport codes joined by hyphens.">
            {input("route", values.route, (value) => onChange({ route: value }, "route"), {
              maxLength: 100,
              placeholder: values.trip === "return" ? "e.g. LOS-ABV-LOS" : "e.g. LOS-ABV or LOS-ABV-DXB",
              className: ROUTE_INPUT,
            })}
          </Field>
        </>
      ) : (
        <div className="sm:col-span-2">
          <span className="text-sm font-medium">
            Flights<span className="text-destructive-text"> *</span>
          </span>
          <p className="mt-0.5 text-xs text-muted-foreground">In travel order. A flight&apos;s route can have stops, e.g. LOS-DOH-JFK.</p>
          <ol className="mt-2 space-y-3">
            {values.flights.map((flight, index) => {
              const name = `${within ? `${within} flight` : "Flight"} ${index + 1}`;
              const problems = [`flights.${index}.route`, `flights.${index}.date`].filter((field) => error(field));
              return (
                <li key={index}>
                  <div className="flex items-start gap-2">
                    <span className="w-5 shrink-0 pt-2 text-sm text-muted-foreground tabular-nums">{index + 1}.</span>
                    <div className="grid min-w-0 flex-1 gap-2 sm:grid-cols-2">
                      {input(`flights.${index}.route`, flight.route, (value) => setFlight(index, "route", value), {
                        "aria-label": `${name} route`,
                        maxLength: 100,
                        placeholder: "e.g. LOS-DXB",
                        className: ROUTE_INPUT,
                      })}
                      {input(`flights.${index}.date`, flight.date, (value) => setFlight(index, "date", value), {
                        "aria-label": `${name} date`,
                        type: "date",
                        min: values.flights[index - 1]?.date || undefined,
                      })}
                    </div>
                    {values.flights.length > MIN_FLIGHTS ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={`Remove ${name.charAt(0).toLowerCase()}${name.slice(1)}`}
                        onClick={() => onChange({ flights: values.flights.filter((_, i) => i !== index) })}
                      >
                        <Trash2 className="size-4" />
                      </Button>
                    ) : null}
                  </div>
                  {problems.map((field) => (
                    <p key={field} id={`${id(field)}-error`} className="mt-1 ml-7 text-xs text-destructive-text">
                      {error(field)}
                    </p>
                  ))}
                </li>
              );
            })}
          </ol>
          {values.flights.length < MAX_FLIGHTS ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="mt-2 ml-5 text-[#0d47a1] dark:text-[#38bdf8]"
              onClick={() => onChange({ flights: [...values.flights, { route: "", date: "" }] }, "flights")}
            >
              <Plus className="mr-1.5 size-3.5" />
              Add flight
            </Button>
          ) : null}
          {error("flights") ? <p className="mt-1 ml-7 text-xs text-destructive-text">{error("flights")}</p> : null}
        </div>
      )}
    </>
  );
}
