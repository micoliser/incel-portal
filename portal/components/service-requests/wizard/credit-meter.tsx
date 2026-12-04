import { formatMoney } from "@/lib/api/clients";
import { cn } from "@/lib/utils";

type Props = {
  currency: string;
  limit: number;
  utilization: number;
  requested: number | null;
  /** Two columns of figures instead of four, for a narrow side panel. */
  compact?: boolean;
};

/**
 * The client's credit as one bar: what is already used, what this request
 * adds, and how far past the limit it would go. The numbers are written out
 * beside it, so the bar is never the only way to read them.
 */
export function CreditMeter({ currency, limit, utilization, requested, compact = false }: Props) {
  const asked = Math.max(0, requested ?? 0);
  const total = Math.max(limit, utilization + asked, 1);
  const used = Math.min(utilization, total);
  const within = Math.max(0, Math.min(asked, limit - utilization));
  const over = Math.max(0, utilization + asked - limit);
  const pct = (value: number) => `${(value / total) * 100}%`;
  const after = limit - utilization - asked;

  return (
    <div>
      <div className="relative h-3 overflow-hidden rounded-full bg-muted" aria-hidden="true">
        <div className="absolute inset-y-0 left-0 bg-foreground/25" style={{ width: pct(Math.min(used, limit)) }} />
        <div
          className="absolute inset-y-0 bg-[#0d47a1] transition-[width] duration-300 ease-out dark:bg-[#38bdf8]"
          style={{ left: pct(Math.min(used, limit)), width: pct(within) }}
        />
        {over > 0 ? (
          <div
            className="absolute inset-y-0 bg-[repeating-linear-gradient(135deg,#dc2626_0_6px,#ef4444_6px_12px)]"
            style={{ left: pct(limit), width: pct(over) }}
          />
        ) : null}
        {total > limit ? <div className="absolute inset-y-0 w-0.5 bg-foreground" style={{ left: pct(limit) }} /> : null}
      </div>
      <dl className={cn("mt-3 grid grid-cols-2 gap-x-4 gap-y-3 text-sm", !compact && "sm:grid-cols-4")}>
        <div>
          <dt className="text-xs text-muted-foreground">Credit limit</dt>
          <dd className="tabular-nums font-medium">{formatMoney(limit, currency)}</dd>
        </div>
        <div>
          <dt className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <span className="size-2 rounded-full bg-foreground/25" aria-hidden="true" />
            Already used
          </dt>
          <dd className="tabular-nums font-medium">{formatMoney(utilization, currency)}</dd>
        </div>
        <div>
          <dt className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <span className="size-2 rounded-full bg-[#0d47a1] dark:bg-[#38bdf8]" aria-hidden="true" />
            This request
          </dt>
          <dd className="tabular-nums font-medium">{requested === null ? "—" : formatMoney(asked, currency)}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Balance after</dt>
          <dd className={cn("tabular-nums font-semibold", after < 0 ? "text-destructive-text" : "text-foreground")}>
            {requested === null ? "—" : formatMoney(after, currency)}
          </dd>
        </div>
      </dl>
    </div>
  );
}
