import { Badge } from "@/components/ui/badge";
import {
  EDIT_LABELS,
  REFUND_STATUS_LABELS,
  REVIEW_LABELS,
  STATUS_LABELS,
  type EditStatus,
  type RefundStatus,
  type RequestStatus,
  type ReviewStatus,
} from "@/lib/api/service-requests";

const VARIANTS: Record<
  RequestStatus,
  "default" | "success" | "warning" | "destructive" | "secondary"
> = {
  submitted: "default",
  pending_approval: "warning",
  approved: "default",
  rejected: "destructive",
  cancelled: "secondary",
  voided: "secondary",
  sent_back: "warning",
};

const REVIEW_VARIANTS: Record<
  Exclude<ReviewStatus, "">,
  "outline" | "success" | "warning"
> = {
  awaiting: "outline",
  reviewed: "success",
  changes_requested: "warning",
};

/** The daily review mark; nothing for a request that is not a transaction. */
export function ReviewBadge({ status }: { status: ReviewStatus }) {
  if (!status) return null;
  return (
    <Badge variant={REVIEW_VARIANTS[status]}>{REVIEW_LABELS[status]}</Badge>
  );
}

/** An edit after review asked for or granted, or one already made. */
export function EditBadge({
  status,
  edited,
}: {
  status: EditStatus;
  edited?: boolean;
}) {
  if (status)
    return (
      <Badge variant={status === "requested" ? "warning" : "outline"}>
        {EDIT_LABELS[status]}
      </Badge>
    );
  return edited ? <Badge variant="outline">Edited after review</Badge> : null;
}

export function RequestStatusBadge({
  status,
  stage,
}: {
  status: RequestStatus;
  stage?: "" | "review" | "first" | "recommend" | "final";
}) {
  const label =
    status === "pending_approval" && stage === "review"
      ? "Pending head of Operations review"
      : status === "pending_approval" && stage === "final"
        ? "Pending final approval"
        : status === "pending_approval" && stage === "first"
          ? "Pending first approval"
          : status === "pending_approval" && stage === "recommend"
            ? "With Internal Control"
            : (status === "submitted" || status === "approved") &&
                (stage === "review" || stage === "first" || stage === "final")
              ? // A change to a transaction that went through, held for approval.
                `${STATUS_LABELS[status]} · change to approve`
              : STATUS_LABELS[status];
  return <Badge variant={VARIANTS[status]}>{label}</Badge>;
}

/** A transaction's approved refunds against what the client paid; nothing when none. */
export function RefundBadge({ status }: { status: RefundStatus }) {
  if (!status) return null;
  return <Badge variant="outline">{REFUND_STATUS_LABELS[status]}</Badge>;
}
