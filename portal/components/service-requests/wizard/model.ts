/**
 * The request wizard's data (tickets, visas, hotel bookings, other services): the steps, the form values, the live
 * figures, and the checks each step runs before you can continue. The checks
 * mirror the API's (service_requests/validation.py); the API stays the judge
 * and its messages win when they differ.
 */
import { formatMoney, type CreditClient } from "@/lib/api/clients";
import type { UserSummary } from "@/lib/api/types";
import {
  parseAmount,
  proofsOf,
  type PartyType,
  type ComponentKind,
  type PaymentType,
  type PersonPrices,
  type ProofFile,
  type WizardService,
  type ServiceRequestDetail,
} from "@/lib/api/service-requests";
import { EMPTY_TRIP, checkTrip, savedTrip, type Flight, type Trip } from "@/lib/flights";

/** The API refuses a bigger rate (no currency is worth more Naira than this). */
const MAX_EXCHANGE_RATE = 1_000_000;

export const STEPS = [
  { id: "service", label: "Service", short: "Service" },
  { id: "payment", label: "Payment type", short: "Type" },
  { id: "client", label: "Client", short: "Client" },
  { id: "details", label: "Details", short: "Details" },
  { id: "pricing", label: "Pricing", short: "Pricing" },
  { id: "settlement", label: "Payment", short: "Payment" },
  { id: "review", label: "Review & submit", short: "Review" },
] as const;
export type StepId = (typeof STEPS)[number]["id"];
export type Step = { id: StepId; label: string; short: string };

/** The third step is the service's own: its name follows the service. */
const DETAILS_STEP: Record<WizardService, { label: string; short: string }> = {
  ticket: { label: "Passengers & flight", short: "Flight" },
  visa: { label: "Applicants & visa", short: "Visa" },
  hotel: { label: "Guests & hotel", short: "Hotel" },
  other_service: { label: "Service details", short: "Service" },
  travel_package: { label: "Package", short: "Package" },
};

export function stepsFor(service: WizardService): Step[] {
  return STEPS.map((step) => {
    if (step.id === "details") return { id: step.id, ...DETAILS_STEP[service] };
    // A package's prices are its components', so its pricing step is where they are added.
    if (step.id === "pricing" && service === "travel_package") return { id: step.id, label: "Components", short: "Components" };
    return { ...step };
  });
}

/** The services to choose from on the first step, with a line each. */
export const SERVICE_CHOICES: Array<{ service: WizardService; text: string }> = [
  { service: "ticket", text: "A flight ticket for a client or an affiliate." },
  { service: "visa", text: "A visa application for one or more applicants." },
  { service: "hotel", text: "A hotel stay for one or more guests." },
  { service: "other_service", text: "Car hire, insurance, certificates and other services." },
  { service: "travel_package", text: "Flights, hotels, visas and other services together, as one package." },
];

export type PeopleField = "passengers" | "applicants" | "guests" | "beneficiaries";

/** The list of people each service names, one per line. */
export const PEOPLE: Record<WizardService, { field: PeopleField | "travellers"; one: string; many: string }> = {
  ticket: { field: "passengers", one: "Passenger", many: "Passengers" },
  visa: { field: "applicants", one: "Applicant", many: "Applicants" },
  hotel: { field: "guests", one: "Guest", many: "Guests" },
  other_service: { field: "beneficiaries", one: "Person", many: "People" },
  travel_package: { field: "travellers", one: "Traveller", many: "Travellers" },
};

/** The people a package component names: each is priced on their own. */
export const COMPONENT_PEOPLE: Record<ComponentKind, { field: PeopleField; one: string; many: string }> = {
  ticket: { field: "passengers", one: "Passenger", many: "Passengers" },
  visa: { field: "applicants", one: "Applicant", many: "Applicants" },
  hotel: { field: "guests", one: "Guest", many: "Guests" },
  other_service: { field: "beneficiaries", one: "Person", many: "People" },
};

/**
 * One person's prices (2026-12-09): the price fields a whole booking had, typed
 * in the pricing currency (a ticket's discount in the discount currency).
 */
export type PersonPrice = {
  selling_price: string;
  cost_price: string;
  published_fare: string;
  net_commission: string;
  commission_given: string;
};

export const EMPTY_PRICE: PersonPrice = {
  selling_price: "",
  cost_price: "",
  published_fare: "",
  net_commission: "",
  commission_given: "",
};

/** The people of a list who have a name, each with the row of their prices. */
export function pricedPeople(names: string[], prices: PersonPrice[]): Array<{ index: number; name: string; price: PersonPrice }> {
  return names
    .map((name, index) => ({ index, name: name.trim(), price: prices[index] ?? EMPTY_PRICE }))
    .filter((person) => person.name);
}

/**
 * Prices that follow their people when the list changes: a person keeps their
 * row, found by place, then by name (a removed or moved person), and a
 * renamed person (typing) keeps the row in their place.
 */
export function realign(before: string[], after: string[], prices: PersonPrice[]): PersonPrice[] {
  const used = new Set<number>();
  const result: Array<PersonPrice | null> = after.map((name, index) => {
    if (before[index] !== undefined && before[index].trim() === name.trim() && prices[index]) {
      used.add(index);
      return prices[index];
    }
    return null;
  });
  after.forEach((name, index) => {
    if (result[index] || !name.trim()) return;
    const from = before.findIndex((old, j) => !used.has(j) && old.trim() === name.trim() && prices[j]);
    if (from >= 0) {
      used.add(from);
      result[index] = prices[from];
    }
  });
  // Typed over (one list the same length): the row in their place.
  if (before.length === after.length) {
    after.forEach((_name, index) => {
      if (!result[index] && !used.has(index) && prices[index]) {
        used.add(index);
        result[index] = prices[index];
      }
    });
  }
  return result.map((price) => price ?? { ...EMPTY_PRICE });
}

export type TicketValues = {
  service: WizardService;
  payment_type: PaymentType | null;
  client: CreditClient | null;
  party_type: PartyType;
  client_name: string;
  /** Cash, for a client: the cash client picked for the name, or null for a typed name. */
  cash_client: { id: string; name: string } | null;
  /** Cash only (optional); a credit request takes its client's. */
  relationship_manager: UserSummary | null;
  referrer: UserSummary | null;
  passengers: string[];
  airline: string;
  pnr: string;
  trip: Trip;
  departure_date: string;
  return_date: string;
  route: string;
  /** Multiple flights only, each with its route and date. */
  flights: Flight[];
  vendor: string;
  // Visa
  applicants: string[];
  country: string;
  visa_type: string;
  // Hotel
  guests: string[];
  check_in: string;
  check_out: string;
  hotel_name: string;
  location: string;
  room_type: string;
  // Other service
  /** The people using the service. */
  beneficiaries: string[];
  service_type: string;
  provider: string;
  service_date: string;
  duration: string;
  // Travel package
  travellers: string[];
  travel_start: string;
  travel_end: string;
  package_name: string;
  primary_vendor: string;
  components: ComponentValues[];
  discount: boolean;
  /** The discount in another currency: its amounts are typed in it. */
  discount_fx: boolean;
  discount_currency: string;
  discount_rate: string;
  /** Prices in another currency (always a credit client's own; packages: every component). */
  pricing_fx: boolean;
  pricing_currency: string;
  pricing_rate: string;
  /** The pricing currency was set by hand, so it no longer follows the discount's. */
  pricing_edited: boolean;
  /** Each person's prices, in the rows of the service's people list (PEOPLE). */
  prices: PersonPrice[];
  /** Cash paid in another currency. */
  payment_fx: boolean;
  payment_currency: string;
  payment_rate: string;
  amount_paid: string;
  /**
   * The payment evidence, up to five files: chosen now (kept in the browser and
   * uploaded only when the request is submitted) or already in storage (kept
   * from an earlier request, or uploaded by a submit that then failed).
   */
  proofs: ProofFile[];
  /** Cash received below the selling price (nothing included): why. It then needs the approvals. */
  part_payment_reason: string;
  /** ...and the day the client will pay the rest (YYYY-MM-DD, 2026-12-18). */
  pay_by: string;
  confirm_zero_revenue: boolean;
};

export const EMPTY_VALUES: TicketValues = {
  service: "ticket",
  payment_type: null,
  client: null,
  party_type: "client",
  client_name: "",
  cash_client: null,
  relationship_manager: null,
  referrer: null,
  passengers: [""],
  airline: "",
  pnr: "",
  ...EMPTY_TRIP,
  vendor: "",
  applicants: [""],
  country: "",
  visa_type: "",
  guests: [""],
  check_in: "",
  check_out: "",
  hotel_name: "",
  location: "",
  room_type: "",
  beneficiaries: [""],
  service_type: "",
  provider: "",
  service_date: "",
  duration: "",
  travellers: [""],
  travel_start: "",
  travel_end: "",
  package_name: "",
  primary_vendor: "",
  components: [],
  discount: false,
  discount_fx: false,
  discount_currency: "",
  discount_rate: "",
  pricing_fx: false,
  pricing_currency: "",
  pricing_rate: "",
  pricing_edited: false,
  prices: [{ ...EMPTY_PRICE }],
  payment_fx: false,
  payment_currency: "",
  payment_rate: "",
  amount_paid: "",
  proofs: [],
  part_payment_reason: "",
  pay_by: "",
  confirm_zero_revenue: false,
};

export function emptyValues(service: WizardService): TicketValues {
  return { ...EMPTY_VALUES, service };
}

/** The values from an earlier request, for "New request from this one". */
export function valuesFrom(request: ServiceRequestDetail, client: CreditClient | null): TicketValues {
  const text = (value: string | null | undefined) => value ?? "";
  const people = (names: string[] | undefined) => (names && names.length ? [...names] : [""]);
  const ticket = request.ticket;
  const visa = request.visa;
  const hotel = request.hotel;
  const other = request.other_service;
  const discount = Boolean(ticket && ticket.published_fare !== null);
  const discountFx = Boolean(ticket?.discount_currency);
  const pricingFx = Boolean(request.pricing_currency);
  const paymentFx = Boolean(request.payment_currency);
  // Amounts as they were typed: in their section's currency when it had one.
  const typed = (fx: boolean, foreign: string | null | undefined, local: string | null | undefined) => text(fx ? foreign : local);
  const service: WizardService = request.service === "refund" ? "ticket" : request.service;
  const names = people(
    service === "ticket"
      ? ticket?.passengers
      : service === "visa"
        ? visa?.applicants
        : service === "hotel"
          ? hotel?.guests
          : service === "other_service"
            ? (other?.beneficiaries ?? undefined)
            : undefined,
  );
  // Priced as a whole before 2026-12-09: one person takes the whole price; several start empty.
  const whole: PersonPrice = {
    selling_price: typed(pricingFx, request.foreign_selling_price, request.selling_price),
    cost_price: discount ? "" : typed(pricingFx, request.foreign_cost_price, request.cost_price),
    published_fare: typed(discountFx, ticket?.foreign_published_fare, ticket?.published_fare),
    net_commission: typed(discountFx, ticket?.foreign_net_commission, ticket?.net_commission),
    commission_given: typed(discountFx, ticket?.foreign_commission_given, ticket?.commission_given),
  };
  const prices = request.participant_prices
    ? pricesFrom(request.participant_prices, pricingFx, discount, discountFx)
    : names.length === 1
      ? [whole]
      : names.map(() => ({ ...EMPTY_PRICE }));
  return {
    ...EMPTY_VALUES,
    // Refunds have their own form and never reach the wizard.
    service,
    payment_type: request.payment_type,
    client,
    party_type: request.party_type,
    client_name: request.payment_type === "cash" ? request.client_name : "",
    cash_client: request.payment_type === "cash" && request.cash_client ? request.cash_client : null,
    relationship_manager: request.payment_type === "cash" ? request.relationship_manager : null,
    referrer: request.payment_type === "cash" ? request.referrer : null,
    passengers: people(ticket?.passengers),
    airline: text(ticket?.airline),
    pnr: text(ticket?.pnr),
    departure_date: text(ticket?.departure_date),
    return_date: text(ticket?.return_date),
    route: ticket?.flights ? "" : text(ticket?.route),
    ...savedTrip(ticket?.flights, ticket?.return_date),
    vendor: text(ticket?.vendor ?? visa?.vendor ?? hotel?.vendor ?? other?.vendor),
    applicants: people(visa?.applicants),
    country: text(visa?.country),
    visa_type: text(visa?.visa_type),
    guests: people(hotel?.guests),
    check_in: text(hotel?.check_in),
    check_out: text(hotel?.check_out),
    hotel_name: text(hotel?.hotel_name),
    location: text(hotel?.location),
    room_type: text(hotel?.room_type),
    beneficiaries: people(other?.beneficiaries ?? undefined),
    service_type: text(other?.service_type),
    provider: text(other?.provider),
    service_date: text(other?.service_date),
    duration: text(other?.duration),
    travellers: people(request.package?.travellers),
    travel_start: text(request.package?.travel_start),
    travel_end: text(request.package?.travel_end),
    package_name: text(request.package?.package_name),
    primary_vendor: text(request.package?.primary_vendor),
    // Copied components keep what they had; nothing is pre-filled over them.
    components: request.components.map((component) => componentFrom(component, pricingFx)),
    discount,
    discount_fx: discountFx,
    discount_currency: text(ticket?.discount_currency),
    discount_rate: text(ticket?.discount_rate),
    pricing_fx: pricingFx,
    pricing_currency: request.pricing_currency,
    pricing_rate: text(request.pricing_rate),
    pricing_edited: true,
    prices,
    payment_fx: paymentFx,
    payment_currency: request.payment_currency,
    payment_rate: text(request.payment_rate),
    amount_paid: typed(paymentFx, request.foreign_amount_paid, request.amount_paid),
    proofs: proofsOf(request.evidence, request.evidence_files),
    part_payment_reason: request.part_payment_reason,
    pay_by: request.pay_by ?? "",
  };
}

/** Saved per-person prices, as typed: in their section's currency when it had one. */
function pricesFrom(people: PersonPrices[], pricingFx: boolean, discount: boolean, discountFx: boolean): PersonPrice[] {
  const pick = (fx: boolean, foreign: string | null | undefined, local: string | null | undefined) => (fx ? foreign : local) ?? "";
  return people.map((person) => ({
    selling_price: pick(pricingFx, person.foreign_selling_price, person.selling_price),
    cost_price: discount ? "" : pick(pricingFx, person.foreign_cost_price, person.cost_price),
    published_fare: discount ? pick(discountFx, person.foreign_published_fare, person.published_fare) : "",
    net_commission: discount ? pick(discountFx, person.foreign_net_commission, person.net_commission) : "",
    commission_given: discount ? pick(discountFx, person.foreign_commission_given, person.commission_given) : "",
  }));
}

// Travel package components ---------------------------------------------------

export const COMPONENT_LABEL: Record<ComponentKind, string> = {
  ticket: "Flight",
  hotel: "Hotel",
  visa: "Visa",
  other_service: "Other service",
};

/** One flight, hotel, visa or other service in a package: that service's own fields and its prices. */
export type ComponentValues = {
  key: string;
  kind: ComponentKind;
  /** Pre-filled fields the user has changed: they no longer follow the package. */
  edited: string[];
  passengers: string[];
  airline: string;
  pnr: string;
  trip: Trip;
  departure_date: string;
  return_date: string;
  route: string;
  flights: Flight[];
  applicants: string[];
  country: string;
  visa_type: string;
  guests: string[];
  check_in: string;
  check_out: string;
  hotel_name: string;
  location: string;
  room_type: string;
  beneficiaries: string[];
  service_type: string;
  provider: string;
  service_date: string;
  duration: string;
  vendor: string;
  discount: boolean;
  /** A flight's discount in another currency (its own, separate from the package's). */
  discount_fx: boolean;
  discount_currency: string;
  discount_rate: string;
  /** Each person's prices (in the package's pricing currency), in the rows of its people (COMPONENT_PEOPLE). */
  prices: PersonPrice[];
};

type PackageSource = "travellers" | "travel_start" | "travel_end" | "primary_vendor";

/** Which component fields are filled in from the package (and follow it until edited). */
export const PREFILLS: Record<ComponentKind, Partial<Record<keyof ComponentValues, PackageSource>>> = {
  ticket: { passengers: "travellers", departure_date: "travel_start", return_date: "travel_end", vendor: "primary_vendor" },
  hotel: { guests: "travellers", check_in: "travel_start", check_out: "travel_end", vendor: "primary_vendor" },
  visa: { applicants: "travellers", vendor: "primary_vendor" },
  other_service: { beneficiaries: "travellers", vendor: "primary_vendor" },
};

const BLANK_COMPONENT: Omit<ComponentValues, "key" | "kind"> = {
  edited: [],
  passengers: [""],
  airline: "",
  pnr: "",
  ...EMPTY_TRIP,
  applicants: [""],
  country: "",
  visa_type: "",
  guests: [""],
  check_in: "",
  check_out: "",
  hotel_name: "",
  location: "",
  room_type: "",
  beneficiaries: [""],
  service_type: "",
  provider: "",
  service_date: "",
  duration: "",
  vendor: "",
  discount: false,
  discount_fx: false,
  discount_currency: "",
  discount_rate: "",
  prices: [{ ...EMPTY_PRICE }],
};

let componentKey = 0;
const nextKey = () => `c${Date.now().toString(36)}${(componentKey += 1)}`;

function fromPackage(values: TicketValues, source: PackageSource): string | string[] {
  const value = values[source];
  return Array.isArray(value) ? (value.some((name) => name.trim()) ? [...value] : [""]) : value;
}

/** Fill the component's untouched pre-filled fields from the package. */
export function withPrefills(component: ComponentValues, values: TicketValues): ComponentValues {
  const next = { ...component } as Record<string, unknown>;
  for (const [field, source] of Object.entries(PREFILLS[component.kind])) {
    if (source && !component.edited.includes(field)) next[field] = fromPackage(values, source);
  }
  // A flight is a return when the package has an end date, until its trip type or return date is changed.
  if (component.kind === "ticket" && !component.edited.includes("trip") && !component.edited.includes("return_date")) {
    next.trip = next.return_date ? "return" : "one_way";
  }
  return withComponentPeople(component, next as ComponentValues);
}

/** A component whose people changed: their prices follow them. */
export function withComponentPeople(before: ComponentValues, after: ComponentValues): ComponentValues {
  const field = COMPONENT_PEOPLE[after.kind].field;
  if (before[field] === after[field]) return after;
  return { ...after, prices: realign(before[field], after[field], before.prices) };
}

/** The request's people list, for the service it is now. */
export function peopleOf(values: TicketValues): string[] {
  const field = PEOPLE[values.service].field;
  return field === "travellers" ? [] : values[field];
}

export function newComponent(kind: ComponentKind, values: TicketValues): ComponentValues {
  return withPrefills({ ...BLANK_COMPONENT, key: nextKey(), kind }, values);
}

/** A saved component, for "New request from this one". */
function componentFrom(component: ServiceRequestDetail["components"][number], pricingFx: boolean): ComponentValues {
  const details = component.details;
  const textOf = (name: string) => {
    const value = details[name];
    return typeof value === "string" ? value : "";
  };
  const listOf = (name: string) => {
    const value = details[name];
    return Array.isArray(value) && value.length ? (value as string[]).slice() : [""];
  };
  const flights = component.kind === "ticket" ? (details.flights as Flight[] | null | undefined) : null;
  const discount = component.kind === "ticket" && Boolean(textOf("published_fare"));
  const discountFx = discount && Boolean(textOf("discount_currency"));
  const discountAmount = (name: string) => textOf(discountFx ? `foreign_${name}` : name);
  const price = (foreign: string | null, local: string) => (pricingFx ? (foreign ?? "") : local);
  const names = listOf(COMPONENT_PEOPLE[component.kind].field);
  const whole: PersonPrice = {
    selling_price: price(component.foreign_selling_price, component.selling_price),
    cost_price: discount ? "" : price(component.foreign_cost_price, component.cost_price),
    published_fare: discountAmount("published_fare"),
    net_commission: discountAmount("net_commission"),
    commission_given: discountAmount("commission_given"),
  };
  const prices = component.participant_prices
    ? pricesFrom(component.participant_prices, pricingFx, discount, discountFx)
    : names.length === 1
      ? [whole]
      : names.map(() => ({ ...EMPTY_PRICE }));
  return {
    ...BLANK_COMPONENT,
    key: nextKey(),
    kind: component.kind,
    // A copy keeps its own values: they do not follow the package.
    edited: Object.keys(PREFILLS[component.kind]),
    passengers: listOf("passengers"),
    airline: textOf("airline"),
    pnr: textOf("pnr"),
    departure_date: textOf("departure_date"),
    return_date: textOf("return_date"),
    route: flights ? "" : textOf("route"),
    ...savedTrip(flights, textOf("return_date")),
    applicants: listOf("applicants"),
    country: textOf("country"),
    visa_type: textOf("visa_type"),
    guests: listOf("guests"),
    check_in: textOf("check_in"),
    check_out: textOf("check_out"),
    hotel_name: textOf("hotel_name"),
    location: textOf("location"),
    room_type: textOf("room_type"),
    beneficiaries: listOf("beneficiaries"),
    service_type: textOf("service_type"),
    provider: textOf("provider"),
    service_date: textOf("service_date"),
    duration: textOf("duration"),
    vendor: textOf("vendor"),
    discount,
    discount_fx: discountFx,
    discount_currency: discountFx ? textOf("discount_currency") : "",
    discount_rate: discountFx ? textOf("discount_rate") : "",
    prices,
  };
}

// Money maths ----------------------------------------------------------------
//
// The API works in exact decimals. Plain JavaScript numbers do not
// (100.1 + 34000.2 - 50 - 34050.3 is -7e-12, not 0), so sums and differences
// are done in whole kobo (cents), and conversions are rounded to 2 decimals
// the way the API rounds them (half to even). Amounts have at most 2 decimals
// and rates 6, as the API accepts.

const kobo = (amount: number) => Math.round(amount * 100);
const fromKobo = (value: number | bigint) => Number(value) / 100;
const MICRO = BigInt(1_000_000);

/** The exact sum of amounts. */
export function moneySum(amounts: number[]): number {
  return fromKobo(amounts.reduce((total, amount) => total + kobo(amount), 0));
}

/** a − b, exactly. */
export function moneyMinus(a: number, b: number): number {
  return fromKobo(kobo(a) - kobo(b));
}

/** numerator / denominator, rounded half to even (both whole numbers). */
function divideHalfEven(numerator: bigint, denominator: bigint): bigint {
  const negative = numerator < BigInt(0);
  const n = negative ? -numerator : numerator;
  let whole = n / denominator;
  const twice = (n % denominator) * BigInt(2);
  if (twice > denominator || (twice === denominator && whole % BigInt(2) === BigInt(1))) whole += BigInt(1);
  return negative ? -whole : whole;
}

/** amount × rate in Naira, rounded to kobo half to even, as the API does. */
export function moneyTimesRate(amount: number, rate: number): number {
  return fromKobo(divideHalfEven(BigInt(kobo(amount)) * BigInt(Math.round(rate * 1_000_000)), MICRO));
}

// Currencies -------------------------------------------------------------------

/** A section's currency: null for Naira. `locked`: the rate is another section's (one rate per currency). */
export type Fx = { currency: string; rate: number | null; locked: boolean } | null;

/** The currency an Fx stands for. */
export const currencyOf = (fx: Fx) => (fx && fx.currency ? fx.currency : "NGN");

/**
 * A section's currency. A currency already used by an earlier section of the
 * transaction keeps that section's rate (the API refuses two rates for one currency).
 */
export function sectionFx(on: boolean, currency: string, rate: string, earlier: Fx[]): Fx {
  if (!on) return null;
  const same = currency ? earlier.find((fx) => fx && fx.currency === currency && !fx.locked) : undefined;
  if (same) return { currency, rate: same.rate, locked: true };
  return { currency, rate: parseAmount(rate), locked: false };
}

/** An amount typed in a section's currency, in Naira (null until its rate is known). */
export function toNaira(amount: number | null, fx: Fx): number | null {
  if (amount === null) return null;
  if (!fx) return amount;
  return fx.rate === null || fx.rate <= 0 ? null : moneyTimesRate(amount, fx.rate);
}

/**
 * An amount from one section's currency into another's, through Naira:
 * amount × source rate ÷ target rate, rounded to 2 decimals. The same currency
 * keeps the amount. As the API does (validation.py: between).
 */
export function between(amount: number | null, source: Fx, target: Fx): number | null {
  if (amount === null) return null;
  if (currencyOf(source) === currencyOf(target)) return amount;
  const micro = (fx: Fx) => (fx ? (fx.rate && fx.rate > 0 ? BigInt(Math.round(fx.rate * 1_000_000)) : null) : MICRO);
  const from = micro(source);
  const to = micro(target);
  if (from === null || to === null) return null;
  return fromKobo(divideHalfEven(BigInt(kobo(amount)) * from, to));
}

/** An amount in its currency: "₦150,000.00" or "USD 100.00". */
export function inCurrency(amount: number | null, fx: Fx | string): string {
  if (amount === null) return "—";
  const currency = typeof fx === "string" ? fx : currencyOf(fx);
  return formatMoney(amount, currency);
}

// Figures -----------------------------------------------------------------------

/** One person's numbers: as a whole booking's, worked out the way the API does. */
export type PersonFigures = {
  /** Their row in the people list. */
  index: number;
  name: string;
  /** In the discount's currency. */
  balanceCommission: number | null;
  /** In the pricing currency. */
  costFromDiscount: number | null;
  selling: number | null;
  cost: number | null;
  revenue: number | null;
  sellingNaira: number | null;
  costNaira: number | null;
  revenueNaira: number | null;
};

export function personFigures(
  person: { index: number; name: string; price: PersonPrice },
  discount: boolean,
  discountFx: Fx,
  pricingFx: Fx,
): PersonFigures {
  const fare = parseAmount(person.price.published_fare);
  const net = parseAmount(person.price.net_commission);
  const given = parseAmount(person.price.commission_given);
  const complete = discount && fare !== null && net !== null && given !== null;
  // The formula Tourism uses (service_requests/validation.py: ticket_costs):
  // cost = published fare − net commission, then into the pricing currency.
  const costFromDiscount = complete ? between(moneyMinus(fare, net), discountFx, pricingFx) : null;
  const selling = parseAmount(person.price.selling_price);
  const cost = discount ? costFromDiscount : parseAmount(person.price.cost_price);
  const sellingNaira = toNaira(selling, pricingFx);
  const costNaira = toNaira(cost, pricingFx);
  return {
    index: person.index,
    name: person.name,
    balanceCommission: complete ? moneyMinus(net, given) : null,
    costFromDiscount,
    selling,
    cost,
    revenue: selling !== null && cost !== null ? moneyMinus(selling, cost) : null,
    sellingNaira,
    costNaira,
    revenueNaira: sellingNaira !== null && costNaira !== null ? moneyMinus(sellingNaira, costNaira) : null,
  };
}

/** The exact sum, or null while any is unknown (or there is nothing to add). */
const total = (list: Array<number | null>) => (list.length && list.every((n) => n !== null) ? moneySum(list as number[]) : null);

export type ComponentFigures = {
  /** The flight discount's currency. */
  discountFx: Fx;
  /** Each named person's numbers. */
  people: PersonFigures[];
  /** In the discount's currency. */
  balanceCommission: number | null;
  /** In the package's pricing currency: the people's totals. */
  selling: number | null;
  cost: number | null;
  costFromDiscount: number | null;
  sellingNaira: number | null;
  costNaira: number | null;
};

/** A component's numbers: each person's prices in the package's pricing currency, a flight's discount in its own. */
export function componentFigures(component: ComponentValues, pricingFx: Fx, earlier: Fx[]): ComponentFigures {
  const discount = component.kind === "ticket" && component.discount;
  const discountFx = discount ? sectionFx(component.discount_fx, component.discount_currency, component.discount_rate, earlier) : null;
  const people = pricedPeople(component[COMPONENT_PEOPLE[component.kind].field], component.prices).map((person) =>
    personFigures(person, discount, discountFx, pricingFx),
  );
  return {
    discountFx,
    people,
    balanceCommission: total(people.map((p) => p.balanceCommission)),
    selling: total(people.map((p) => p.selling)),
    cost: total(people.map((p) => p.cost)),
    costFromDiscount: total(people.map((p) => p.costFromDiscount)),
    sellingNaira: total(people.map((p) => p.sellingNaira)),
    costNaira: total(people.map((p) => p.costNaira)),
  };
}

/** Every component's figures, each flight's discount currency knowing the ones before it. */
export function packageParts(values: TicketValues, pricingFx: Fx): ComponentFigures[] {
  const earlier: Fx[] = [pricingFx];
  return values.components.map((component) => {
    const part = componentFigures(component, pricingFx, earlier);
    earlier.push(part.discountFx);
    return part;
  });
}

export type Figures = {
  isPackage: boolean;
  /** Each named person's numbers (not a package's: its components have them). */
  people: PersonFigures[];
  credit: boolean;
  /** A credit client billed in another currency: the pricing currency is its, fixed. */
  foreignClient: boolean;
  discountUsed: boolean;
  discountFx: Fx;
  pricingFx: Fx;
  paymentFx: Fx;
  /** In the discount's currency. */
  balanceCommission: number | null;
  /** In the pricing currency. */
  costFromDiscount: number | null;
  selling: number | null;
  cost: number | null;
  revenue: number | null;
  /** The same in Naira (what the title, totals and exports use). */
  sellingNaira: number | null;
  costNaira: number | null;
  revenueNaira: number | null;
  /** Cash: as typed in the payment currency, and in Naira. */
  paid: number | null;
  paidNaira: number | null;
  /** The amount received is less than the selling price. */
  paidShort: boolean;
  /** Cash: less than the selling price received, nothing included (a part payment needing approval). */
  partPaid: boolean;
  /** Cash: nothing received (no evidence needed). */
  nothingPaid: boolean;
  /** What is still owed once submitted, in the payment's currency when it is the pricing's, else in Naira. */
  owed: number | null;
  requested: number | null;
  available: number | null;
  balanceAfter: number | null;
  needsApproval: boolean;
};

/** The pricing currency: a credit client's own (fixed), otherwise as chosen. */
function pricingFxOf(values: TicketValues, earlier: Fx[]): Fx {
  const client = values.payment_type === "credit" ? values.client : null;
  if (client) {
    if (client.currency === "NGN") return null;
    return sectionFx(true, client.currency, values.pricing_rate, earlier);
  }
  return sectionFx(values.pricing_fx, values.pricing_currency, values.pricing_rate, earlier);
}

/** Every number the wizard shows, worked out the way the API does. */
export function figures(values: TicketValues): Figures {
  const client = values.client;
  const credit = values.payment_type === "credit" && client !== null;
  const foreignClient = credit && client.currency !== "NGN";
  const isPackage = values.service === "travel_package";
  // Only tickets have the affiliate version and the airline discount section.
  const discountUsed = values.service === "ticket" && (values.party_type === "affiliate" || values.discount);
  const discountFx = discountUsed ? sectionFx(values.discount_fx, values.discount_currency, values.discount_rate, []) : null;
  // A package's pricing is set before its components (and their discounts).
  const pricingFx = pricingFxOf(values, isPackage ? [] : [discountFx]);
  // Each person priced on their own; the request's prices are their totals.
  const people = isPackage
    ? []
    : pricedPeople(peopleOf(values), values.prices).map((person) => personFigures(person, discountUsed, discountFx, pricingFx));
  const costFromDiscount = total(people.map((p) => p.costFromDiscount));
  const balanceCommission = total(people.map((p) => p.balanceCommission));
  const parts = isPackage ? packageParts(values, pricingFx) : [];
  const priced: Array<{ selling: number | null; cost: number | null; sellingNaira: number | null; costNaira: number | null }> =
    isPackage ? parts : people;
  const selling = total(priced.map((p) => p.selling));
  const cost = total(priced.map((p) => p.cost));
  const revenue = selling !== null && cost !== null ? moneyMinus(selling, cost) : null;
  const sellingNaira = total(priced.map((p) => p.sellingNaira));
  const costNaira = total(priced.map((p) => p.costNaira));
  const revenueNaira = sellingNaira !== null && costNaira !== null ? moneyMinus(sellingNaira, costNaira) : null;

  const earlierForPayment: Fx[] = [discountFx, pricingFx, ...parts.map((p) => p.discountFx)];
  const paymentFx = values.payment_type === "cash" ? sectionFx(values.payment_fx, values.payment_currency, values.payment_rate, earlierForPayment) : null;
  const paid = values.payment_type === "cash" ? parseAmount(values.amount_paid) : null;
  const paidNaira = toNaira(paid, paymentFx);
  // The same currency is compared as typed, different ones in Naira.
  const paidShort =
    currencyOf(paymentFx) === currencyOf(pricingFx)
      ? paid !== null && selling !== null && paid < selling
      : paidNaira !== null && sellingNaira !== null && paidNaira < sellingNaira;

  // A credit client is charged the selling price as typed: it is in its currency.
  const requested = credit ? selling : null;
  const available = credit ? Number(client.available_balance) : null;
  const balanceAfter = requested !== null && available !== null ? moneyMinus(available, requested) : null;
  return {
    isPackage,
    people,
    credit,
    foreignClient,
    discountUsed,
    discountFx,
    pricingFx,
    paymentFx,
    balanceCommission,
    costFromDiscount,
    selling,
    cost,
    revenue,
    sellingNaira,
    costNaira,
    revenueNaira,
    paid,
    paidNaira,
    paidShort,
    partPaid: values.payment_type === "cash" && paidShort,
    nothingPaid: values.payment_type === "cash" && paid === 0,
    owed: !paidShort
      ? null
      : currencyOf(paymentFx) === currencyOf(pricingFx) && paid !== null && selling !== null
        ? moneyMinus(selling, paid)
        : sellingNaira !== null && paidNaira !== null
          ? moneyMinus(sellingNaira, paidNaira)
          : null,
    requested,
    available,
    balanceAfter,
    needsApproval: balanceAfter !== null && balanceAfter < 0,
  };
}

const isZero = (p: { revenue: number | null; revenueNaira: number | null }) => p.revenue === 0 || p.revenueNaira === 0;
const isNegative = (p: { revenue: number | null; revenueNaira: number | null }) =>
  (p.revenue !== null && p.revenue < 0) || (p.revenueNaira !== null && p.revenueNaira < 0);

/** The people with no profit (in either currency): confirmed once, by name. */
export const zeroPeople = (f: Figures) => f.people.filter((p) => isZero(p) && !isNegative(p)).map((p) => p.name);
/** No profit somewhere (a package: on its total): it must be confirmed. */
export const zeroRevenue = (f: Figures) => (f.isPackage ? isZero(f) : zeroPeople(f).length > 0);
/** Revenue below zero for someone (a package: on its total). */
export const negativeRevenue = (f: Figures) => (f.isPackage ? isNegative(f) : f.people.some(isNegative));
/** One person's revenue, in either currency. */
export const personTone = (p: PersonFigures): "bad" | "warn" | undefined => (isNegative(p) ? "bad" : isZero(p) ? "warn" : undefined);

/**
 * The pricing currency follows the discount's until it is set by hand (team
 * review of 2026-12-07). Call after a field changes; returns the values to keep.
 */
export function followDiscount(next: TicketValues, field: keyof TicketValues): TicketValues {
  if (field === "pricing_fx" || field === "pricing_currency" || field === "pricing_rate") {
    return { ...next, pricing_edited: true };
  }
  const discountFields: Array<keyof TicketValues> = ["discount", "party_type", "discount_fx", "discount_currency", "discount_rate"];
  if (next.pricing_edited || next.service !== "ticket" || !discountFields.includes(field)) return next;
  const used = next.party_type === "affiliate" || next.discount;
  const on = used && next.discount_fx;
  return { ...next, pricing_fx: on, pricing_currency: on ? next.discount_currency : "", pricing_rate: on ? next.discount_rate : "" };
}

const PNR = /^[A-Z0-9]{5,8}$/;

export type Errors = Record<string, string>;

/** What blocks a step, field by field. */
export function checkStep(step: StepId, values: TicketValues): Errors {
  const errors: Errors = {};
  const f = figures(values);
  const amount = (field: keyof TicketValues, label: string, required = true) => {
    const raw = String(values[field] ?? "").trim();
    if (!raw) {
      if (required) errors[field] = `${label} is required.`;
      return null;
    }
    const number = parseAmount(raw);
    if (number === null || number < 0) {
      errors[field] = `${label} must be an amount, e.g. 150000.`;
      return null;
    }
    return number;
  };
  const put: Put = (field, message) => {
    errors[field] = message;
  };

  if (step === "payment" && !values.payment_type) errors.payment_type = "Choose cash or credit.";

  if (step === "client") {
    if (values.payment_type === "credit" && !values.client) errors.client_id = "Choose the credit client.";
    if (values.payment_type === "cash" && !values.client_name.trim()) {
      errors.client_name = values.party_type === "affiliate" ? "Affiliate name is required." : "Client name is required.";
    }
  }

  if (step === "details" && values.service !== "travel_package") {
    checkDetails(values.service, values, put);
  }

  if (step === "details" && values.service === "travel_package") {
    if (!values.travellers.some((name) => name.trim())) errors.travellers = "Add at least one traveller.";
    if (!values.travel_start) errors.travel_start = "Travel start date is required.";
    if (values.travel_end && values.travel_start && values.travel_end < values.travel_start) {
      errors.travel_end = "The travel end date cannot be before the start date.";
    }
    if (!values.package_name.trim()) errors.package_name = "Package name / description is required.";
    if (!values.primary_vendor.trim()) errors.primary_vendor = "Primary vendor / coordinator is required.";
    checkFx(f.pricingFx, values.pricing_rate, "pricing", put);
  }

  if (step === "pricing" && values.service === "travel_package") {
    if (!values.components.length) errors.components = "Add at least one flight, hotel, visa or other service.";
    const parts = packageParts(values, f.pricingFx);
    const pnrs = new Map<string, number>();
    values.components.forEach((component, index) => {
      const putOn = (field: string, message: string) => {
        errors[`components.${index}.${field}`] = message;
      };
      checkDetails(component.kind, component, putOn);
      checkComponentPricing(component, index, parts[index], putOn, pnrs);
    });
    if (!Object.keys(errors).length && negativeRevenue(f)) {
      errors.components = "The package's total selling price is below its total cost.";
    }
  }

  if (step === "pricing" && values.service !== "travel_package") {
    if (f.discountUsed) checkFx(f.discountFx, values.discount_rate, "discount", put);
    checkFx(f.pricingFx, values.pricing_rate, "pricing", put);
    const people = pricedPeople(peopleOf(values), values.prices);
    if (!people.length) errors.prices = `Add the ${PEOPLE[values.service].many.toLowerCase()} on the previous step first.`;
    people.forEach((person, n) => {
      const putOn = (field: string, message: string) => {
        errors[`prices.${person.index}.${field}`] = message;
      };
      checkPersonPrice(person.price, f.discountUsed, putOn, f.people[n]);
    });
  }

  if (step === "settlement" && values.payment_type === "cash") {
    checkFx(f.paymentFx, values.payment_rate, "payment", put);
    const paid = amount("amount_paid", "Amount received");
    if (paid !== null && paid < 0) errors.amount_paid = "Amount received cannot be negative.";
    else if (paid !== null && f.partPaid && !values.part_payment_reason.trim()) {
      errors.part_payment_reason = "Say why the client paid less than the selling price.";
    }
    if (paid !== null && paid >= 0 && f.partPaid && !values.pay_by) {
      errors.pay_by = "Enter the day the client will pay the rest.";
    }
    if (paid !== 0 && !values.proofs.length) {
      errors.evidence = "Attach the payment evidence (an image or a PDF).";
    }
  }

  if (step === "review" && zeroRevenue(f) && !values.confirm_zero_revenue) {
    errors.confirm_zero_revenue = f.isPackage
      ? "Confirm that there is no profit on this transaction."
      : `Confirm that there is no profit on ${zeroPeople(f).join(", ")}.`;
  }
  return errors;
}

/** A section in another currency needs the currency and a usable rate (unless it takes another section's). */
function checkFx(fx: Fx, rate: string, section: "discount" | "pricing" | "payment", put: Put) {
  if (!fx) return;
  if (!fx.currency) put(`${section}_currency`, "Choose the currency.");
  if (fx.locked) return;
  if (!rate.trim()) {
    put(`${section}_rate`, "Exchange rate is required.");
    return;
  }
  const value = parseAmount(rate);
  if (value === null || value <= 0) put(`${section}_rate`, "Exchange rate must be more than 0.");
  else if (value > MAX_EXCHANGE_RATE) put(`${section}_rate`, "Exchange rate must be at most 1,000,000.");
}

type Put = (field: string, message: string) => void;

/**
 * One person's prices, by the rules a whole booking has. Nobody is priced at a
 * loss, on a package's items too.
 */
function checkPersonPrice(price: PersonPrice, discount: boolean, put: Put, figures: PersonFigures | undefined) {
  const value = (field: keyof PersonPrice, label: string) => {
    const raw = price[field].trim();
    if (!raw) {
      put(field, `${label} is required.`);
      return null;
    }
    const number = parseAmount(raw);
    if (number === null || number < 0) {
      put(field, `${label} must be an amount, e.g. 150000.`);
      return null;
    }
    return number;
  };
  if (discount) {
    const fare = value("published_fare", "Published fare");
    const net = value("net_commission", "Net commission");
    const given = value("commission_given", "Commission given to the customer");
    if (fare !== null && net !== null && net > fare) put("net_commission", "Net commission cannot be more than the published fare.");
    if (net !== null && given !== null && given > net) {
      put("commission_given", "Commission given to the customer cannot be more than the net commission.");
    }
  } else {
    value("cost_price", "Cost price");
  }
  const selling = value("selling_price", "Selling price");
  if (selling !== null && selling <= 0) put("selling_price", "Selling price must be more than 0.");
  else if (selling !== null && figures && isNegative(figures)) put("selling_price", "Selling price is below the cost price.");
}
type DetailSource = Pick<
  ComponentValues,
  | "passengers" | "airline" | "pnr" | "departure_date" | "return_date" | "route" | "trip" | "flights" | "applicants" | "country"
  | "visa_type" | "guests" | "check_in" | "check_out" | "hotel_name" | "location" | "service_type" | "provider"
  | "service_date" | "duration" | "vendor" | "beneficiaries"
>;

/** A service's own fields, for a standalone request or a package component (the same rules). */
export function checkDetails(kind: ComponentKind, src: DetailSource, put: Put) {
  const required = (field: keyof DetailSource, label: string) => {
    if (!String(src[field] ?? "").trim()) put(field, `${label} is required.`);
  };
  const people = (list: string[]) => list.some((name) => name.trim());
  if (kind === "visa") {
    if (!people(src.applicants)) put("applicants", "Add at least one applicant.");
    required("country", "Visa country");
    required("visa_type", "Visa type");
    required("vendor", "Vendor");
  } else if (kind === "hotel") {
    if (!people(src.guests)) put("guests", "Add at least one guest.");
    required("check_in", "Check-in date");
    required("check_out", "Check-out date");
    if (src.check_in && src.check_out && src.check_out <= src.check_in) put("check_out", "Check-out must be after check-in.");
    required("hotel_name", "Hotel name");
    required("location", "Location");
    required("vendor", "Vendor");
  } else if (kind === "other_service") {
    if (!people(src.beneficiaries)) put("beneficiaries", "Add at least one person.");
    required("service_type", "Service type");
    required("provider", "Service provider");
    required("service_date", "Service date");
    required("duration", "Duration");
    required("vendor", "Vendor");
  } else {
    if (!people(src.passengers)) put("passengers", "Add at least one passenger.");
    required("airline", "Airline");
    const pnr = src.pnr.replace(/\s/g, "").toUpperCase();
    if (!pnr) put("pnr", "PNR is required.");
    else if (!PNR.test(pnr)) put("pnr", "PNR must be 5 to 8 letters and numbers, e.g. AB3ZKB.");
    checkTrip(src, put);
    required("vendor", "Vendor");
  }
}

function checkComponentPricing(
  component: ComponentValues,
  index: number,
  part: ComponentFigures,
  put: Put,
  pnrs: Map<string, number>,
) {
  const discount = component.kind === "ticket" && component.discount;
  if (discount) checkFx(part.discountFx, component.discount_rate, "discount", put);
  pricedPeople(component[COMPONENT_PEOPLE[component.kind].field], component.prices).forEach((person, n) => {
    checkPersonPrice(person.price, discount, (field, message) => put(`prices.${person.index}.${field}`, message), part.people[n]);
  });
  if (component.kind === "ticket") {
    const pnr = component.pnr.replace(/\s/g, "").toUpperCase();
    if (pnr && pnrs.has(pnr)) put("pnr", `Flight ${(pnrs.get(pnr) ?? 0) + 1} in this package already uses this PNR.`);
    else if (pnr) pnrs.set(pnr, index);
  }
}

/** The step an API field belongs to, so a server error can send you back there. */
export const FIELD_STEP: Record<string, StepId> = {
  payment_type: "payment",
  client_id: "client",
  client_name: "client",
  cash_client_id: "client",
  relationship_manager_id: "client",
  referrer_id: "client",
  party_type: "client",
  passengers: "details",
  airline: "details",
  pnr: "details",
  departure_date: "details",
  return_date: "details",
  route: "details",
  flights: "details",
  vendor: "details",
  applicants: "details",
  country: "details",
  visa_type: "details",
  guests: "details",
  check_in: "details",
  check_out: "details",
  hotel_name: "details",
  location: "details",
  beneficiaries: "details",
  service_type: "details",
  provider: "details",
  service_date: "details",
  duration: "details",
  room_type: "details",
  travellers: "details",
  travel_start: "details",
  travel_end: "details",
  package_name: "details",
  primary_vendor: "details",
  components: "pricing",
  prices: "pricing",
  participant_prices: "pricing",
  published_fare: "pricing",
  net_commission: "pricing",
  commission_given: "pricing",
  selling_price: "pricing",
  cost_price: "pricing",
  discount_currency: "pricing",
  discount_rate: "pricing",
  pricing_currency: "pricing",
  pricing_rate: "pricing",
  amount_paid: "settlement",
  payment_currency: "settlement",
  payment_rate: "settlement",
  evidence: "settlement",
  part_payment_reason: "settlement",
  pay_by: "settlement",
  confirm_zero_revenue: "review",
};
