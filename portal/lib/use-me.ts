"use client";

import { useEffect, useState } from "react";

import { apiClient } from "@/lib/api-client";

/** The signed-in user's rights that pages need to decide what to show. */
export type Me = {
  id: number;
  can_view_clients?: boolean;
  can_manage_clients?: boolean;
  can_view_cash_clients?: boolean;
  can_manage_cash_clients?: boolean;
  can_view_requests?: boolean;
  can_submit_requests?: boolean;
  can_approve_requests?: boolean;
  /** The services whose requests the user sees (their own are always shown too). */
  request_services?: string[];
  /** The services the user may submit. */
  submit_services?: string[];
  /** The daily review page: reviewers, Tourism Accounts and executives. */
  can_see_review?: boolean;
  can_review_requests?: boolean;
  can_export_requests?: boolean;
  /** Tourism Accounts: records credit client repayments (2026-12-18). */
  can_record_repayments?: boolean;
  /** Salespeople: the requests and clients pages hold only their own clients' (2026-12-21). */
  own_clients_only?: boolean;
  /** Tourism Accounts: the review page is their Reviewed tab, reviewed requests only (2026-12-21). */
  reviewed_tab_only?: boolean;
  /** Salespeople: they export the requests of their own clients, and nothing else (2026-12-21). */
  can_export_own_clients?: boolean;
  /** Tourism Accounts: confirms that cash payments arrived (2026-12-21). */
  can_confirm_payments?: boolean;
  /** Superusers: the Approval setup page (2026-12-21). */
  can_set_up_requests?: boolean;
};

/** GET /me once per page; null until it has loaded (or if it fails). */
export function useMe(): Me | null {
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => {
    let cancelled = false;
    apiClient
      .get<Me>("/me")
      .then((response) => !cancelled && setMe(response.data))
      .catch(() => !cancelled && setMe(null));
    return () => {
      cancelled = true;
    };
  }, []);
  return me;
}
