import { apiClient } from "@/lib/api-client";
import type { Paginated, UserSummary } from "@/lib/api/types";

export type ServiceKind = "ticket" | "visa" | "hotel" | "other_service" | "travel_package";
/** What a travel package can contain: the other four services. */
export type ComponentKind = Exclude<ServiceKind, "travel_package">;

export const SERVICES: Record<ServiceKind, { label: string; noun: string; endpoint: string; done: string }> = {
  ticket: { label: "Ticket", noun: "ticket", endpoint: "tickets", done: "Ticket issued" },
  visa: { label: "Visa", noun: "visa", endpoint: "visas", done: "Visa issued" },
  hotel: { label: "Hotel booking", noun: "hotel booking", endpoint: "hotels", done: "Hotel booked" },
  other_service: { label: "Other service", noun: "service", endpoint: "other-services", done: "Service delivered" },
  travel_package: { label: "Travel package", noun: "travel package", endpoint: "travel-packages", done: "Completed" },
};

export type RequestStatus = "submitted" | "pending_approval" | "approved" | "rejected" | "completed" | "cancelled";
export type PaymentType = "cash" | "credit";
export type PartyType = "client" | "affiliate";

export const STATUS_LABELS: Record<RequestStatus, string> = {
  submitted: "Submitted",
  pending_approval: "Pending approval",
  approved: "Approved",
  rejected: "Rejected",
  completed: "Completed",
  cancelled: "Cancelled",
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
};

export type TicketDetails = {
  passengers: string[];
  airline: string;
  pnr: string;
  departure_date: string;
  return_date: string | null;
  route: string;
  vendor: string;
  published_fare: string | null;
  net_commission: string | null;
  commission_given: string | null;
  balance_commission: string | null;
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
  selling_price: string;
  cost_price: string;
  foreign_amount: string | null;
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
  foreign_currency: string;
  foreign_amount: string | null;
  exchange_rate: string | null;
  amount_paid: string | null;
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
  completed_at: string | null;
  created_from: string | null;
  allowed: { approve: boolean; reject: boolean; complete: boolean; cancel: boolean; copy: boolean };
};

export type RequestEvent = {
  id: string;
  action: "submitted" | "sent_for_approval" | "first_approved" | "approved" | "rejected" | "completed" | "cancelled";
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
  foreign_currency?: string;
  foreign_amount?: string | null;
  exchange_rate?: string | null;
  amount_paid?: string | null;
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

export async function completeRequest(id: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/complete`, {});
  return response.data;
}

export async function cancelRequest(id: string, reason: string) {
  const response = await apiClient.post<ServiceRequestDetail>(`/service-requests/${id}/cancel`, { reason });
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
