/**
 * The ticket request wizard's data: the steps, the form values, the live
 * figures, and the checks each step runs before you can continue. The checks
 * mirror the API's (service_requests/validation.py); the API stays the judge
 * and its messages win when they differ.
 */
import type { CreditClient } from "@/lib/api/clients";
import {
  parseAmount,
  type Evidence,
  type PartyType,
  type PaymentType,
  type ServiceRequestDetail,
} from "@/lib/api/service-requests";

export const STEPS = [
  { id: "payment", label: "Payment type", short: "Type" },
  { id: "client", label: "Client", short: "Client" },
  { id: "flight", label: "Passengers & flight", short: "Flight" },
  { id: "pricing", label: "Pricing", short: "Pricing" },
  { id: "settlement", label: "Payment", short: "Payment" },
  { id: "review", label: "Review & submit", short: "Review" },
] as const;
export type StepId = (typeof STEPS)[number]["id"];

export type TicketValues = {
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

/** The values from an earlier request, for "New request from this one". */
export function valuesFrom(request: ServiceRequestDetail, client: CreditClient | null): TicketValues {
  const ticket = request.ticket;
  const text = (value: string | null | undefined) => value ?? "";
  const discount = ticket.published_fare !== null;
  return {
    ...EMPTY_VALUES,
    payment_type: request.payment_type,
    client,
    party_type: request.party_type,
    client_name: request.payment_type === "cash" ? request.client_name : "",
    passengers: ticket.passengers.length ? [...ticket.passengers] : [""],
    airline: ticket.airline,
    pnr: ticket.pnr,
    departure_date: ticket.departure_date,
    return_date: text(ticket.return_date),
    route: ticket.route,
    vendor: ticket.vendor,
    discount,
    published_fare: text(ticket.published_fare),
    net_commission: text(ticket.net_commission),
    commission_given: text(ticket.commission_given),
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
  const discountUsed = values.party_type === "affiliate" || values.discount;
  const fare = parseAmount(values.published_fare);
  const net = parseAmount(values.net_commission);
  const given = parseAmount(values.commission_given);
  const complete = discountUsed && fare !== null && net !== null && given !== null;
  // The formula Tourism uses (service_requests/validation.py: ticket_costs).
  const costFromDiscount = complete ? fare - given : null;
  const balanceCommission = complete ? net - given : null;
  const selling = parseAmount(values.selling_price);
  const cost = discountUsed ? costFromDiscount : parseAmount(values.cost_price);
  const revenue = selling !== null && cost !== null ? selling - cost : null;
  const usesForeign = foreignClient || values.foreign;
  const foreignAmount = usesForeign ? parseAmount(values.foreign_amount) : null;
  const rate = usesForeign ? parseAmount(values.exchange_rate) : null;
  const converted = foreignAmount !== null && rate !== null ? foreignAmount * rate : null;
  const requested = credit ? (foreignClient ? foreignAmount : selling) : null;
  const available = credit ? Number(client.available_balance) : null;
  const balanceAfter = requested !== null && available !== null ? available - requested : null;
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
    coverageShort: converted !== null && selling !== null && converted < selling,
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

  if (step === "flight") {
    if (!values.passengers.some((name) => name.trim())) errors.passengers = "Add at least one passenger.";
    if (!values.airline.trim()) errors.airline = "Airline is required.";
    const pnr = values.pnr.replace(/\s/g, "").toUpperCase();
    if (!pnr) errors.pnr = "PNR is required.";
    else if (!PNR.test(pnr)) errors.pnr = "PNR must be 5 to 8 letters and numbers, e.g. AB3ZKB.";
    if (!values.departure_date) errors.departure_date = "Departure date is required.";
    if (values.return_date && values.departure_date && values.return_date < values.departure_date) {
      errors.return_date = "Return date cannot be before the departure date.";
    }
    const route = values.route.replace(/\s/g, "").toUpperCase();
    if (!route) errors.route = "Route is required.";
    else if (!ROUTE.test(route)) errors.route = "Route must be airport codes separated by hyphens, e.g. LOS-ABV.";
    if (!values.vendor.trim()) errors.vendor = "Vendor is required.";
  }

  if (step === "pricing") {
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

/** The step an API field belongs to, so a server error can send you back there. */
export const FIELD_STEP: Record<string, StepId> = {
  payment_type: "payment",
  client_id: "client",
  client_name: "client",
  party_type: "client",
  passengers: "flight",
  airline: "flight",
  pnr: "flight",
  departure_date: "flight",
  return_date: "flight",
  route: "flight",
  vendor: "flight",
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
