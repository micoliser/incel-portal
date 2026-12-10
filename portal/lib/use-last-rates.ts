"use client";

import { useEffect, useState } from "react";

import { fetchLastRates, type LastRates } from "@/lib/api/service-requests";

/** The last rate used for each foreign currency, for the forms' rate warning. */
export function useLastRates(): LastRates {
  const [rates, setRates] = useState<LastRates>({});
  useEffect(() => {
    let cancelled = false;
    void fetchLastRates().then((found) => !cancelled && setRates(found));
    return () => {
      cancelled = true;
    };
  }, []);
  return rates;
}
