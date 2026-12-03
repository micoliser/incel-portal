/**
 * The request wizard's data (tickets, visas, hotel bookings, other services): the steps, the form values, the live
 * figures, and the checks each step runs before you can continue. The checks
 * mirror the API's (service_requests/validation.py); the API stays the judge
 * and its messages win when they differ.
 */
import type { CreditClient } from "@/lib/api/clients";
import {
  parseAmount,
  type Evidence,
  type PartyType,
  type ComponentKind,
  type PaymentType,
  type ServiceKind,
  type ServiceRequestDetail,
} from "@/lib/api/service-requests";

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
const DETAILS_STEP: Record<ServiceKind, { label: string; short: string }> = {
  ticket: { label: "Passengers & flight", short: "Flight" },
  visa: { label: "Applicants & visa", short: "Visa" },
  hotel: { label: "Guests & hotel", short: "Hotel" },
  other_service: { label: "Service details", short: "Service" },
  travel_package: { label: "Package", short: "Package" },
};

export function stepsFor(service: ServiceKind): Step[] {
  return STEPS.map((step) => {
    if (step.id === "details") return { id: step.id, ...DETAILS_STEP[service] };
    // A package's prices are its components', so its pricing step is where they are added.
    if (step.id === "pricing" && service === "travel_package") return { id: step.id, label: "Components", short: "Components" };
    return { ...step };
  });
}

/** The services to choose from on the first step, with a line each. */
export const SERVICE_CHOICES: Array<{ service: ServiceKind; text: string }> = [
  { service: "ticket", text: "A flight ticket for a client or an affiliate." },
  { service: "visa", text: "A visa application for one or more applicants." },
  { service: "hotel", text: "A hotel stay for one or more guests." },
  { service: "other_service", text: "Car hire, insurance, certificates and other services." },
  { service: "travel_package", text: "Flights, hotels, visas and other services together, as one package." },
];

/** The list of people each service names, one per line. */
export const PEOPLE: Partial<
  Record<ServiceKind, { field: "passengers" | "applicants" | "guests" | "travellers"; one: string; many: string }>
> = {
  ticket: { field: "passengers", one: "Passenger", many: "Passengers" },
  visa: { field: "applicants", one: "Applicant", many: "Applicants" },
  hotel: { field: "guests", one: "Guest", many: "Guests" },
  travel_package: { field: "travellers", one: "Traveller", many: "Travellers" },
};

export type TicketValues = {
  service: ServiceKind;
  payment_type: PaymentType | null;
  client: CreditClient | null;
  party_type: PartyType;
  client_name: string;
  passengers: string[];
  airline: string;
  pnr: string;
  departure_date: string;
  return_date: string;
  route: string;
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
  published_fare: string;
  net_commission: string;
  commission_given: string;
  selling_price: string;
  cost_price: string;
  foreign: boolean;
  foreign_currency: string;
  foreign_amount: string;
  exchange_rate: string;
  amount_paid: string;
  /** Evidence already in storage (kept from an earlier request, or uploaded by a submit that then failed). */
  evidence: Evidence | null;
  /** A file chosen now. It stays in the browser and is uploaded only when the request is submitted. */
  evidence_file: File | null;
  confirm_zero_revenue: boolean;
};

export const EMPTY_VALUES: TicketValues = {
  service: "ticket",
  payment_type: null,
  client: null,
  party_type: "client",
  client_name: "",
  passengers: [""],
  airline: "",
  pnr: "",
  departure_date: "",
  return_date: "",
  route: "",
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
  published_fare: "",
  net_commission: "",
  commission_given: "",
  selling_price: "",
  cost_price: "",
  foreign: false,
  foreign_currency: "",
  foreign_amount: "",
  exchange_rate: "",
  amount_paid: "",
  evidence: null,
  evidence_file: null,
  confirm_zero_revenue: false,
};

export function emptyValues(service: ServiceKind): TicketValues {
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
  return {
    ...EMPTY_VALUES,
    service: request.service,
    payment_type: request.payment_type,
    client,
    party_type: request.party_type,
    client_name: request.payment_type === "cash" ? request.client_name : "",
    passengers: people(ticket?.passengers),
    airline: text(ticket?.airline),
    pnr: text(ticket?.pnr),
    departure_date: text(ticket?.departure_date),
    return_date: text(ticket?.return_date),
    route: text(ticket?.route),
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
    components: request.components.map((component) => componentFrom(component)),
    discount,
    published_fare: text(ticket?.published_fare),
    net_commission: text(ticket?.net_commission),
    commission_given: text(ticket?.commission_given),
    selling_price: request.selling_price,
    cost_price: discount ? "" : request.cost_price,
    foreign: request.foreign_amount !== null,
    foreign_currency: request.foreign_currency,
    foreign_amount: text(request.foreign_amount),
    exchange_rate: text(request.exchange_rate),
    amount_paid: text(request.amount_paid),
    evidence: request.evidence,
  };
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
  departure_date: string;
  return_date: string;
  route: string;
  applicants: string[];
  country: string;
  visa_type: string;
  guests: string[];
  check_in: string;
  check_out: string;
  hotel_name: string;
  location: string;
  room_type: string;
  service_type: string;
  provider: string;
  service_date: string;
  duration: string;
  vendor: string;
  discount: boolean;
  published_fare: string;
  net_commission: string;
  commission_given: string;
  selling_price: string;
  cost_price: string;
  foreign_amount: string;
};

type PackageSource = "travellers" | "travel_start" | "travel_end" | "primary_vendor";

/** Which component fields are filled in from the package (and follow it until edited). */
export const PREFILLS: Record<ComponentKind, Partial<Record<keyof ComponentValues, PackageSource>>> = {
  ticket: { passengers: "travellers", departure_date: "travel_start", return_date: "travel_end", vendor: "primary_vendor" },
  hotel: { guests: "travellers", check_in: "travel_start", check_out: "travel_end", vendor: "primary_vendor" },
  visa: { applicants: "travellers", vendor: "primary_vendor" },
  other_service: { vendor: "primary_vendor" },
};

const BLANK_COMPONENT: Omit<ComponentValues, "key" | "kind"> = {
  edited: [],
  passengers: [""],
  airline: "",
  pnr: "",
  departure_date: "",
  return_date: "",
  route: "",
  applicants: [""],
  country: "",
  visa_type: "",
  guests: [""],
  check_in: "",
  check_out: "",
  hotel_name: "",
  location: "",
  room_type: "",
  service_type: "",
  provider: "",
  service_date: "",
  duration: "",
  vendor: "",
  discount: false,
  published_fare: "",
  net_commission: "",
  commission_given: "",
  selling_price: "",
  cost_price: "",
  foreign_amount: "",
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
  return next as ComponentValues;
}

export function newComponent(kind: ComponentKind, values: TicketValues): ComponentValues {
  return withPrefills({ ...BLANK_COMPONENT, key: nextKey(), kind }, values);
}

/** A saved component, for "New request from this one". */
function componentFrom(component: ServiceRequestDetail["components"][number]): ComponentValues {
  const details = component.details;
  const textOf = (name: string) => {
    const value = details[name];
    return typeof value === "string" ? value : "";
  };
  const listOf = (name: string) => {
    const value = details[name];
    return Array.isArray(value) && value.length ? [...value] : [""];
  };
  const discount = component.kind === "ticket" && Boolean(textOf("published_fare"));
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
    route: textOf("route"),
    applicants: listOf("applicants"),
    country: textOf("country"),
    visa_type: textOf("visa_type"),
    guests: listOf("guests"),
    check_in: textOf("check_in"),
    check_out: textOf("check_out"),
    hotel_name: textOf("hotel_name"),
    location: textOf("location"),
    room_type: textOf("room_type"),
    service_type: textOf("service_type"),
    provider: textOf("provider"),
    service_date: textOf("service_date"),
    duration: textOf("duration"),
    vendor: textOf("vendor"),
    discount,
    published_fare: textOf("published_fare"),
    net_commission: textOf("net_commission"),
    commission_given: textOf("commission_given"),
    selling_price: component.selling_price,
    cost_price: discount ? "" : component.cost_price,
    foreign_amount: component.foreign_amount ?? "",
  };
}

export type ComponentFigures = {
  selling: number | null;
  cost: number | null;
  costFromDiscount: number | null;
  balanceCommission: number | null;
  amount: number | null;
  converted: number | null;
  coverageShort: boolean;
  coverageHigh: boolean;
};

/** Amount × rate above this many times the selling price is probably a typo
 *  (USD 150,000 for 1,500). A warning only: a big amount can be right. */
export const FAR_ABOVE_SELLING = 1.5;

const farAbove = (converted: number | null, selling: number | null) =>
  converted !== null && selling !== null && selling > 0 && converted > selling * FAR_ABOVE_SELLING;

// Money maths ----------------------------------------------------------------
//
// The API works in exact decimals. Plain JavaScript numbers do not
// (100.1 + 34000.2 - 50 - 34050.3 is -7e-12, not 0), so sums and differences
// are done in whole kobo, and amount × rate is rounded to kobo the way the API
// rounds it (half to even). Amounts have at most 2 decimals and rates 6, as
// the API accepts.

const kobo = (naira: number) => Math.round(naira * 100);
const fromKobo = (value: number | bigint) => Number(value) / 100;

/** The exact sum of Naira amounts. */
export function moneySum(amounts: number[]): number {
  return fromKobo(amounts.reduce((total, amount) => total + kobo(amount), 0));
}

/** a − b, exactly. */
export function moneyMinus(a: number, b: number): number {
  return fromKobo(kobo(a) - kobo(b));
}

/** amount × rate in Naira, rounded to kobo half to even, as the API does. */
export function moneyTimesRate(amount: number, rate: number): number {
  const product = BigInt(kobo(amount)) * BigInt(Math.round(rate * 1_000_000));
  const scale = BigInt(1_000_000);
  let whole = product / scale;
  const twice = (product % scale) * BigInt(2);
  if (twice > scale || (twice === scale && whole % BigInt(2) === BigInt(1))) whole += BigInt(1);
  return fromKobo(whole);
}

/** A component's own numbers, worked out like a standalone request's. */
export function componentFigures(component: ComponentValues, rate: number | null): ComponentFigures {
  const discount = component.kind === "ticket" && component.discount;
  const fare = parseAmount(component.published_fare);
  const net = parseAmount(component.net_commission);
  const given = parseAmount(component.commission_given);
  const complete = discount && fare !== null && net !== null && given !== null;
  const costFromDiscount = complete ? moneyMinus(fare, given) : null;
  const selling = parseAmount(component.selling_price);
  const amount = parseAmount(component.foreign_amount);
  const converted = amount !== null && rate !== null ? moneyTimesRate(amount, rate) : null;
  return {
    selling,
    cost: discount ? costFromDiscount : parseAmount(component.cost_price),
    costFromDiscount,
    balanceCommission: complete ? moneyMinus(net, given) : null,
    amount,
    converted,
    coverageShort: converted !== null && selling !== null && converted < selling,
    coverageHigh: farAbove(converted, selling),
  };
}

export type Figures = {
  credit: boolean;
  foreignClient: boolean;
  discountUsed: boolean;
  balanceCommission: number | null;
  costFromDiscount: number | null;
  selling: number | null;
  cost: number | null;
  revenue: number | null;
  foreignCurrency: string;
  foreignAmount: number | null;
  rate: number | null;
  converted: number | null;
  coverageShort: boolean;
  /** Amount × rate is far above the selling price (the package's totals for a package). */
  coverageHigh: boolean;
  requested: number | null;
  available: number | null;
  balanceAfter: number | null;
  needsApproval: boolean;
};

/** Every number the wizard shows, worked out the way the API does. */
export function figures(values: TicketValues): Figures {
  const client = values.client;
  const credit = values.payment_type === "credit" && client !== null;
  const foreignClient = credit && client.currency !== "NGN";
  // Only tickets have the affiliate version and the airline discount section.
  const discountUsed = values.service === "ticket" && (values.party_type === "affiliate" || values.discount);
  const fare = parseAmount(values.published_fare);
  const net = parseAmount(values.net_commission);
  const given = parseAmount(values.commission_given);
  const complete = discountUsed && fare !== null && net !== null && given !== null;
  // The formula Tourism uses (service_requests/validation.py: ticket_costs).
  const costFromDiscount = complete ? moneyMinus(fare, given) : null;
  const balanceCommission = complete ? moneyMinus(net, given) : null;
  const isPackage = values.service === "travel_package";
  const usesForeignSetting = foreignClient || values.foreign;
  const packageRate = isPackage && usesForeignSetting ? parseAmount(values.exchange_rate) : null;
  const parts = isPackage ? values.components.map((component) => componentFigures(component, packageRate)) : [];
  const sum = (list: Array<number | null>) => (list.length && list.every((n) => n !== null) ? moneySum(list as number[]) : null);
  const selling = isPackage ? sum(parts.map((p) => p.selling)) : parseAmount(values.selling_price);
  const cost = isPackage ? sum(parts.map((p) => p.cost)) : discountUsed ? costFromDiscount : parseAmount(values.cost_price);
  const revenue = selling !== null && cost !== null ? moneyMinus(selling, cost) : null;
  const usesForeign = foreignClient || values.foreign;
  // A package's amount in the other currency is the sum of its components' amounts.
  const foreignAmount = !usesForeign ? null : isPackage ? sum(parts.map((p) => p.amount)) : parseAmount(values.foreign_amount);
  const rate = usesForeign ? parseAmount(values.exchange_rate) : null;
  const converted = foreignAmount !== null && rate !== null ? moneyTimesRate(foreignAmount, rate) : null;
  const requested = credit ? (foreignClient ? foreignAmount : selling) : null;
  const available = credit ? Number(client.available_balance) : null;
  const balanceAfter = requested !== null && available !== null ? moneyMinus(available, requested) : null;
  return {
    credit,
    foreignClient,
    discountUsed,
    balanceCommission,
    costFromDiscount,
    selling,
    cost,
    revenue,
    foreignCurrency: foreignClient ? client.currency : values.foreign_currency,
    foreignAmount,
    rate,
    converted,
    // A package's amounts are checked on each component, not on the total.
    coverageShort: !isPackage && converted !== null && selling !== null && converted < selling,
    coverageHigh: farAbove(converted, selling),
    requested,
    available,
    balanceAfter,
    needsApproval: balanceAfter !== null && balanceAfter < 0,
  };
}

const PNR = /^[A-Z0-9]{5,8}$/;
const ROUTE = /^[A-Z]{3}(-[A-Z]{3})+$/;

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

  if (step === "payment" && !values.payment_type) errors.payment_type = "Choose cash or credit.";

  if (step === "client") {
    if (values.payment_type === "credit" && !values.client) errors.client_id = "Choose the credit client.";
    if (values.payment_type === "cash" && !values.client_name.trim()) {
      errors.client_name = values.party_type === "affiliate" ? "Affiliate name is required." : "Client name is required.";
    }
  }

  if (step === "details" && values.service !== "travel_package") {
    checkDetails(values.service, values, (field, message) => {
      errors[field] = message;
    });
  }

  if (step === "details" && values.service === "travel_package") {
    if (!values.travellers.some((name) => name.trim())) errors.travellers = "Add at least one traveller.";
    if (!values.travel_start) errors.travel_start = "Travel start date is required.";
    if (values.travel_end && values.travel_start && values.travel_end < values.travel_start) {
      errors.travel_end = "The travel end date cannot be before the start date.";
    }
    if (!values.package_name.trim()) errors.package_name = "Package name / description is required.";
    if (!values.primary_vendor.trim()) errors.primary_vendor = "Primary vendor / coordinator is required.";
    if (f.foreignClient || values.foreign) {
      if (!f.foreignCurrency) errors.foreign_currency = "Choose the other currency.";
      const rate = amount("exchange_rate", "Exchange rate");
      if (rate !== null && rate <= 0) errors.exchange_rate = "Exchange rate must be more than 0.";
      else if (rate !== null && rate > MAX_EXCHANGE_RATE) errors.exchange_rate = "Exchange rate must be at most 1,000,000.";
    }
  }

  if (step === "pricing" && values.service === "travel_package") {
    if (!values.components.length) errors.components = "Add at least one flight, hotel, visa or other service.";
    const rate = f.foreignClient || values.foreign ? parseAmount(values.exchange_rate) : null;
    const pnrs = new Map<string, number>();
    values.components.forEach((component, index) => {
      const put = (field: string, message: string) => {
        errors[`components.${index}.${field}`] = message;
      };
      checkDetails(component.kind, component, put);
      checkComponentPricing(component, index, rate, f.foreignClient || values.foreign, f.foreignCurrency, put, pnrs);
    });
    if (!Object.keys(errors).length && f.revenue !== null && f.revenue < 0) {
      errors.components = "The package's total selling price is below its total cost.";
    }
  }

  if (step === "pricing" && values.service !== "travel_package") {
    if (f.discountUsed) {
      const fare = amount("published_fare", "Published fare");
      const net = amount("net_commission", "Net commission");
      const given = amount("commission_given", "Commission given to the customer");
      if (fare !== null && net !== null && net > fare) errors.net_commission = "Net commission cannot be more than the published fare.";
      if (net !== null && given !== null && given > net) {
        errors.commission_given = "Commission given to the customer cannot be more than the net commission.";
      }
    } else {
      amount("cost_price", "Cost price");
    }
    const selling = amount("selling_price", "Selling price");
    if (selling !== null && selling <= 0) errors.selling_price = "Selling price must be more than 0.";
    if (!errors.selling_price && f.revenue !== null && f.revenue < 0) {
      errors.selling_price = "Selling price is below the cost price.";
    }
    if (f.foreignClient || values.foreign) {
      const currency = f.foreignCurrency;
      if (!currency) errors.foreign_currency = "Choose the other currency.";
      const foreign = amount("foreign_amount", `Amount in ${currency || "the other currency"}`);
      const rate = amount("exchange_rate", "Exchange rate");
      if (foreign !== null && foreign <= 0) errors.foreign_amount = "Amount must be more than 0.";
      if (rate !== null && rate <= 0) errors.exchange_rate = "Exchange rate must be more than 0.";
      else if (rate !== null && rate > MAX_EXCHANGE_RATE) errors.exchange_rate = "Exchange rate must be at most 1,000,000.";
      if (!errors.foreign_amount && !errors.exchange_rate && f.coverageShort) {
        errors.foreign_amount = "Amount × rate is less than the selling price.";
      }
    }
  }

  if (step === "settlement" && values.payment_type === "cash") {
    const paid = amount("amount_paid", "Amount received");
    if (paid !== null && f.selling !== null && paid < f.selling) {
      errors.amount_paid = "Cash requests must be paid in full: this is less than the selling price.";
    }
    if (!values.evidence && !values.evidence_file) errors.evidence = "Attach the payment evidence (an image or a PDF).";
  }

  if (step === "review" && f.revenue === 0 && !values.confirm_zero_revenue) {
    errors.confirm_zero_revenue = "Confirm that there is no profit on this transaction.";
  }
  return errors;
}

type Put = (field: string, message: string) => void;
type DetailSource = Pick<
  ComponentValues,
  | "passengers" | "airline" | "pnr" | "departure_date" | "return_date" | "route" | "applicants" | "country"
  | "visa_type" | "guests" | "check_in" | "check_out" | "hotel_name" | "location" | "service_type" | "provider"
  | "service_date" | "duration" | "vendor"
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
    if (!src.departure_date) put("departure_date", "Departure date is required.");
    if (src.return_date && src.departure_date && src.return_date < src.departure_date) {
      put("return_date", "Return date cannot be before the departure date.");
    }
    const route = src.route.replace(/\s/g, "").toUpperCase();
    if (!route) put("route", "Route is required.");
    else if (!ROUTE.test(route)) put("route", "Route must be airport codes separated by hyphens, e.g. LOS-ABV.");
    required("vendor", "Vendor");
  }
}

function checkComponentPricing(
  component: ComponentValues,
  index: number,
  rate: number | null,
  usesForeign: boolean,
  currency: string,
  put: Put,
  pnrs: Map<string, number>,
) {
  const value = (field: keyof ComponentValues, label: string) => {
    const raw = String(component[field] ?? "").trim();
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
  if (component.kind === "ticket" && component.discount) {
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
  if (usesForeign) {
    const amount = value("foreign_amount", `Amount in ${currency || "the other currency"}`);
    if (amount !== null && amount <= 0) put("foreign_amount", "Amount must be more than 0.");
    else if (amount !== null && rate !== null && selling !== null && moneyTimesRate(amount, rate) < selling) {
      put("foreign_amount", "Amount × the package's rate is less than its selling price.");
    }
  }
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
  party_type: "client",
  passengers: "details",
  airline: "details",
  pnr: "details",
  departure_date: "details",
  return_date: "details",
  route: "details",
  vendor: "details",
  applicants: "details",
  country: "details",
  visa_type: "details",
  guests: "details",
  check_in: "details",
  check_out: "details",
  hotel_name: "details",
  location: "details",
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
  published_fare: "pricing",
  net_commission: "pricing",
  commission_given: "pricing",
  selling_price: "pricing",
  cost_price: "pricing",
  foreign_currency: "pricing",
  foreign_amount: "pricing",
  exchange_rate: "pricing",
  amount_paid: "settlement",
  evidence: "settlement",
  confirm_zero_revenue: "review",
};
