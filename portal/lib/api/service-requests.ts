import { apiClient } from "@/lib/api-client";
import type { Paginated, UserSummary } from "@/lib/api/types";

export type ServiceKind = "ticket" | "visa" | "hotel" | "other_service" | "travel_package";
/** What a travel package can contain: the other four services. */
export type ComponentKind = Exclude<ServiceKind, "travel_package">;

export const SERVICES: Record<ServiceKind, { label: string; noun: string; endpoint: string }> = {
  ticket: { label: "Ticket", noun: "ticket", endpoint: "tickets" },
  visa: { label: "Visa", noun: "visa", endpoint: "visas" },
  hotel: { label: "Hotel booking", noun: "hotel booking", endpoint: "hotels" },
  other_service: { label: "Other service", noun: "service", endpoint: "other-services" },
  travel_package: { label: "Travel package", noun: "travel package", endpoint: "travel-packages" },
};

/** Submitted is done: there is no "completed" step (removed 2026-12-07). */
/** Voided: undone by its submitter on the day it was submitted, with no charge (not a cancel). */
export type RequestStatus = "submitted" | "pending_approval" | "approved" | "rejected" | "cancelled" | "voided";
/** The daily review mark, separate from the status ("" = not a transaction yet, or no longer). */
export type ReviewStatus = "" | "awaiting" | "reviewed" | "changes_requested";

export const REVIEW_LABELS: Record<Exclude<ReviewStatus, "">, string> = {
  awaiting: "Awaiting review",
  reviewed: "Reviewed",
  changes_requested: "Changes requested",
};
export type PaymentType = "cash" | "credit";
export type PartyType = "client" | "affiliate";

export const STATUS_LABELS: Record<RequestStatus, string> = {
  submitted: "Submitted",
  pending_approval: "Pending approval",
  approved: "Approved",
  rejected: "Rejected",
  cancelled: "Cancelled",
  voided: "Voided",
};

export const FOREIGN_CURRENCIES = ["USD", "AED", "GBP", "EUR"] as const;

/** Payment evidence: images and PDFs, at most 5 MB. */
export const EVIDENCE_TYPES = [
  "image/jpeg",
  "image/png",
  "image/webp",
  "image/gif",
  "image/heic",
  "image/heif",
  "application/pdf",
];
export const EVIDENCE_ACCEPT = ".jpg,.jpeg,.png,.webp,.gif,.heic,.heif,.pdf," + EVIDENCE_TYPES.join(",");
export const EVIDENCE_MAX_BYTES = 5 * 1024 * 1024;

export type Evidence = { object_key: string; file_name: string; content_type: string; size: number };

export type ServiceRequestSummary = {
  id: string;
  service: ServiceKind;
  reference: string;
  title: string;
  status: RequestStatus;
  approval_stage: "" | "first" | "final";
  payment_type: PaymentType;
  party_type: PartyType;
  client_name: string;
  selling_price: string;
  /** The people it is for: passengers, applicants or guests (empty for other services). */
  passengers: string[];
  pnr: string;
  submitted_by: UserSummary;
  created_at: string;
  updated_at: string;
  review_status: ReviewStatus;
  /** YYYY-MM-DD: the Lagos day it went through, whose review it belongs to. */
  review_day: string | null;
  /** Cash received above the selling price: in the pricing currency when paid in it, otherwise in Naira ("NGN"). */
  excess_received: { amount: string; currency: string } | null;
};

export type TicketDetails = {
  passengers: string[];
  airline: string;
  pnr: string;
  departure_date: string;
  return_date: string | null;
  route: string;
  vendor: string;
  /** The discount in Naira (worked out when it was typed in another currency). */
  published_fare: string | null;
  net_commission: string | null;
  commission_given: string | null;
  balance_commission: string | null;
  /** "" when the discount was in Naira; otherwise its currency, rate and the amounts as typed. */
  discount_currency: string;
  discount_rate: string | null;
  foreign_published_fare: string | null;
  foreign_net_commission: string | null;
  foreign_commission_given: string | null;
  foreign_balance_commission: string | null;
};

export type VisaDetails = { applicants: string[]; country: string; visa_type: string; vendor: string };
export type HotelDetails = {
  guests: string[];
  check_in: string;
  check_out: string;
  hotel_name: string;
  location: string;
  room_type: string;
  vendor: string;
};
export type OtherServiceDetails = {
  service_type: string;
  provider: string;
  service_date: string;
  duration: string;
  vendor: string;
};

export type PackageDetails = {
  travellers: string[];
  travel_start: string;
  travel_end: string | null;
  package_name: string;
  primary_vendor: string;
};

export type PackageComponent = {
  id: string;
  position: number;
  kind: ComponentKind;
  /** That service's own fields, as on a standalone request of it. */
  details: Record<string, string | string[] | null>;
  /** In Naira. */
  selling_price: string;
  cost_price: string;
  /** As typed, when the package is priced in another currency. */
  foreign_selling_price: string | null;
  foreign_cost_price: string | null;
};

export type ServiceRequestDetail = ServiceRequestSummary & {
  ticket: TicketDetails | null;
  visa: VisaDetails | null;
  hotel: HotelDetails | null;
  other_service: OtherServiceDetails | null;
  package: PackageDetails | null;
  components: PackageComponent[];
  client_id: string | null;
  cost_price: string;
  revenue: string;
  /** "" for Naira; otherwise the currency the prices were typed in, its rate and the prices as typed. */
  pricing_currency: string;
  pricing_rate: string | null;
  foreign_selling_price: string | null;
  foreign_cost_price: string | null;
  foreign_revenue: string | null;
  /** Cash: in Naira. */
  amount_paid: string | null;
  /** "" for Naira; otherwise the currency the client paid in, its rate and the amount as typed. */
  payment_currency: string;
  payment_rate: string | null;
  foreign_amount_paid: string | null;
  evidence: Evidence | null;
  credit: {
    currency: string;
    credit_limit: string;
    utilization: string;
    available_balance: string;
    requested_amount: string;
    balance_after_request: string;
  } | null;
  decisions: {
    id: string;
    stage: "first" | "final";
    decision: "approved" | "rejected";
    decided_by: UserSummary;
    reason: string;
    created_at: string;
  }[];
  closed_reason: string;
  created_from: string | null;
  /** Why the reviewer asked for changes, while they are pending. */
  review_note: string;
  reviewed_at: string | null;
  reviewed_by: UserSummary | null;
  /** Tourism Accounts closed its day: nothing can change any more. */
  day_closed: boolean;
  /** Optional. A credit request has its client's, copied when it was submitted. */
  relationship_manager: UserSummary | null;
  referrer: UserSummary | null;
  allowed: {
    approve: boolean;
    reject: boolean;
    cancel: boolean;
    /** The submitter, on the day it was submitted, once it went through. */
    void: boolean;
    copy: boolean;
    review: boolean;
    request_change: boolean;
    resubmit: boolean;
  };
};

export type RequestEvent = {
  id: string;
  action:
    | "submitted"
    | "sent_for_approval"
    | "first_approved"
    | "approved"
    | "rejected"
    | "completed"
    | "cancelled"
    | "reviewed"
    | "changes_requested"
    | "reopened"
    | "resubmitted"
    | "voided"
    /** The comment is the note. */
    | "commented";
  /** A resubmission's changes: [label, old, new] as text. */
  changes: [string, string, string][] | null;
  actor: UserSummary | null;
  note: string;
  created_at: string;
};

/** What a request form sends. Amounts are text, as typed (commas removed). */
export type RequestPayload = {
  payment_type: PaymentType;
  party_type?: PartyType;
  client_id?: string | null;
  client_name?: string;
  /** Cash only: a credit request takes its client's. */
  relationship_manager_id?: number | null;
  referrer_id?: number | null;
  // Ticket
  passengers?: string[];
  airline?: string;
  pnr?: string;
  departure_date?: string;
  return_date?: string | null;
  route?: string;
  // Visa
  applicants?: string[];
  country?: string;
  visa_type?: string;
  // Hotel
  guests?: string[];
  check_in?: string;
  check_out?: string;
  hotel_name?: string;
  location?: string;
  room_type?: string;
  // Other service
  service_type?: string;
  provider?: string;
  service_date?: string;
  duration?: string;
  // Travel package
  travellers?: string[];
  travel_start?: string;
  travel_end?: string | null;
  package_name?: string;
  primary_vendor?: string;
  components?: Array<Record<string, unknown>>;
  vendor?: string;
  published_fare?: string | null;
  net_commission?: string | null;
  commission_given?: string | null;
  selling_price?: string;
  cost_price?: string | null;
  confirm_zero_revenue?: boolean;
  // Each section's amounts are typed in its currency ("" for Naira) at its rate.
  discount_currency?: string;
  discount_rate?: string | null;
  pricing_currency?: string;
  pricing_rate?: string | null;
  amount_paid?: string | null;
  payment_currency?: string;
  payment_rate?: string | null;
  evidence?: Evidence | null;
  created_from?: string | null;
  /** Check the form without saving it (done before the evidence is uploaded). */
  check_only?: boolean;
  /** Made once per form and sent with every attempt: a retry returns the request already made. */
  client_token?: string;
};

export async function fetchRequests(params: Record<string, string | number | boolean>) {
  const response = await apiClient.get<Paginated<ServiceRequestSummary>>("/service-requests", { params });
  return response.data;
}

export async function fetchRequest(id: string) {
  const response = await apiClient.get<ServiceRequestDetail>(`/service-requests/${id}`);
  return response.data;
}

export async function fetchRequestHistory(id: string, page = 1) {
  const response = await apiClient.get<Paginated<RequestEvent>>(`/service-requests/${id}/history`, { params: { page } });
  return response.data;
}

export async function fetchAwaitingCount() {
  const response = await apiClient.get<{ count: number }>("/service-requests/awaiting-count");
  return response.data.count;
}

export async function submitRequest(service: ServiceKind, payload: RequestPayload) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${SERVICES[service].endpoint}`, payload);
  return response.data;
}

/** The check before submitting: {ok: true}, or the request itself when this form
 *  was already submitted (an earlier attempt's response was lost). */
export async function checkRequest(service: ServiceKind, payload: RequestPayload) {
  const response = await apiClient.post<{ ok: true } | ServiceRequestDetail>(
    `/service-requests/${SERVICES[service].endpoint}`,
    { ...payload, check_only: true },
  );
  return response.data;
}

export async function approveRequest(id: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/approve`, {});
  return response.data;
}

export async function rejectRequest(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/reject`, { reason });
  return response.data;
}

export async function reviewRequest(id: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/review`, {});
  return response.data;
}

export async function requestChange(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/request-change`, { reason });
  return response.data;
}

/** The changed form after the reviewer asked for changes. */
export async function resubmitRequest(id: string, payload: RequestPayload) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/resubmit`, payload);
  return response.data;
}

export async function checkResubmit(id: string, payload: RequestPayload) {
  const response = await apiClient.post<{ ok: true }>(`/service-requests/${id}/resubmit`, { ...payload, check_only: true });
  return response.data;
}

export type ReviewDay = {
  day: string;
  total: number;
  awaiting: number;
  reviewed: number;
  changes_requested: number;
  /** Waiting for approval again after a change. */
  pending_approval: number;
  closed_at: string | null;
  closed_by: UserSummary | null;
  /** How many of the day's transactions this user can review now (for "Review all"). */
  can_review_all: number;
  can_close: boolean;
};

export async function fetchReviewDays(params: Record<string, string | number> = {}) {
  const response = await apiClient.get<Paginated<ReviewDay>>("/service-requests/review-days", { params });
  return response.data;
}

/** `count` is the number the reviewer confirmed; the API refuses if it has changed. */
export async function reviewDay(day: string, count: number) {
  const response = await apiClient.post<{ reviewed: number }>(`/service-requests/review-days/${day}/review`, { count });
  return response.data.reviewed;
}

export async function closeDay(day: string) {
  const response = await apiClient.post<ReviewDay>(`/service-requests/review-days/${day}/close`, {});
  return response.data;
}

/** The export holds at most this many days (the API checks it too). */
export const EXPORT_MAX_DAYS = 31;

/** What is wrong with an export range, by field (empty when it is fine). Days are YYYY-MM-DD. */
export function checkExportRange(start: string, end: string, today: string): { start?: string; end?: string } {
  if (!start) return { start: "Choose the first day." };
  const last = end || start;
  if (last < start) return { end: "The last day cannot be before the first." };
  if (last > today) return { end: "The last day cannot be after today." };
  const days = Math.round((Date.parse(`${last}T00:00:00Z`) - Date.parse(`${start}T00:00:00Z`)) / 86_400_000) + 1;
  if (days > EXPORT_MAX_DAYS) return { end: `Export at most ${EXPORT_MAX_DAYS} days at a time.` };
  return {};
}

/** The export's file name, as the API names it (its header is not readable across origins). */
export function exportFileName(start: string, end: string) {
  const last = end || start;
  return last === start ? `service-requests-${start}.xlsx` : `service-requests-${start}-to-${last}.xlsx`;
}

/**
 * The reviewed transactions of the days as an .xlsx file, and its name. Errors
 * come back as a Blob; they are read as JSON so the usual messages apply.
 */
export async function exportTransactions(start: string, end: string) {
  try {
    const response = await apiClient.get<Blob>("/service-requests/export", {
      params: { start, end: end || start },
      responseType: "blob",
    });
    return { blob: response.data, name: exportFileName(start, end) };
  } catch (error) {
    const response = (error as { response?: { data?: unknown } }).response;
    if (response?.data instanceof Blob) {
      try {
        response.data = JSON.parse(await response.data.text());
      } catch {
        // Not JSON: leave it for the generic message.
      }
    }
    throw error;
  }
}

export async function cancelRequest(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/cancel`, { reason });
  return response.data;
}

export async function voidRequest(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/void`, { reason });
  return response.data;
}

/** Comments go in the request's history. At most 2,000 characters. */
export const MAX_COMMENT = 2000;

export async function addComment(id: string, text: string) {
  const response = await apiClient.post<RequestEvent>(`/service-requests/${id}/comments`, { text });
  return response.data;
}

export async function evidenceLink(id: string) {
  const response = await apiClient.get<{ url: string }>(`/service-requests/${id}/evidence`);
  return response.data.url;
}

export type SuggestedField =
  | "airline"
  | "vendor"
  | "country"
  | "visa_type"
  | "hotel_name"
  | "location"
  | "service_type"
  | "provider";

export async function fetchSuggestions(service: ServiceKind, field: SuggestedField, search: string, page = 1) {
  const response = await apiClient.get<Paginated<string>>("/service-requests/suggestions", {
    params: { service, field, search, page },
  });
  return response.data;
}

/** Uploads the file straight to private storage and returns what the request records. */
export async function uploadEvidence(file: File): Promise<Evidence> {
  const contentType = file.type || "application/octet-stream";
  const { data } = await apiClient.post<{ upload_url: string; object_key: string; content_type: string }>(
    "/service-requests/evidence-upload-url",
    { file_name: file.name, content_type: contentType, size: file.size },
  );
  const uploaded = await fetch(data.upload_url, {
    method: "PUT",
    body: file,
    headers: { "Content-Type": data.content_type },
  });
  if (!uploaded.ok) throw new Error(`The upload failed (status ${uploaded.status}). Try again.`);
  return { object_key: data.object_key, file_name: file.name, content_type: data.content_type, size: file.size };
}

/** Amounts as the API wants them: commas removed, empty as null. */
export function amountOrNull(value: string): string | null {
  const text = value.replace(/,/g, "").trim();
  return text ? text : null;
}

export function parseAmount(value: string | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const text = String(value).replace(/,/g, "").trim();
  if (!text) return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : null;
}
