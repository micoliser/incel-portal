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
