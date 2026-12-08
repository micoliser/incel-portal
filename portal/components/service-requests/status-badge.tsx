import { Badge } from "@/components/ui/badge";
import { REVIEW_LABELS, STATUS_LABELS, type RequestStatus, type ReviewStatus } from "@/lib/api/service-requests";

const VARIANTS: Record<RequestStatus, "default" | "success" | "warning" | "destructive" | "secondary"> = {
  submitted: "default",
  pending_approval: "warning",
  approved: "default",
  rejected: "destructive",
  cancelled: "secondary",
  voided: "secondary",
};

const REVIEW_VARIANTS: Record<Exclude<ReviewStatus, "">, "outline" | "success" | "warning"> = {
  awaiting: "outline",
  reviewed: "success",
  changes_requested: "warning",
};

/** The daily review mark; nothing for a request that is not a transaction. */
export function ReviewBadge({ status }: { status: ReviewStatus }) {
  if (!status) return null;
  return <Badge variant={REVIEW_VARIANTS[status]}>{REVIEW_LABELS[status]}</Badge>;
}

export function RequestStatusBadge({ status, stage }: { status: RequestStatus; stage?: "" | "first" | "final" }) {
  const label =
    status === "pending_approval" && stage === "final"
      ? "Pending final approval"
      : status === "pending_approval" && stage === "first"
        ? "Pending first approval"
        : STATUS_LABELS[status];
  return <Badge variant={VARIANTS[status]}>{label}</Badge>;
}
