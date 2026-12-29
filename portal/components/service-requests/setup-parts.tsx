import { Plus } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";

/** Related settings together, under a heading that says what they are about. */
export function SettingsGroup({ title, description, children }: { title: string; description: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="space-y-3">
      <div>
        <h2 className="text-base font-semibold text-foreground">{title}</h2>
        <p className="mt-0.5 max-w-3xl text-sm text-muted-foreground">{description}</p>
      </div>
      <Card className="gap-0 divide-y divide-border overflow-hidden rounded-xl border border-border bg-card py-0 shadow-xs">{children}</Card>
    </div>
  );
}

/** One setting: what it does on the left, who has it on the right. */
export function Setting({
  title,
  description,
  required,
  empty,
  onAdd,
  addLabel,
  children,
}: {
  title: string;
  description: React.ReactNode;
  required?: boolean;
  /** Said when nobody has it. */
  empty?: string;
  onAdd?: () => void;
  addLabel?: string;
  children?: React.ReactNode[];
}) {
  return (
    <section aria-label={title} className="grid gap-4 p-5 md:grid-cols-[17rem_minmax(0,1fr)] md:gap-8">
      <div>
        <h3 className="text-sm font-semibold text-foreground">{title}</h3>
        <p className="mt-1 text-xs text-muted-foreground">{description}</p>
        {required ? (
          <Badge variant="secondary" className="mt-2">
            Needs at least one person
          </Badge>
        ) : null}
      </div>
      <div className="min-w-0">
        {children?.length ? <ul className="space-y-2">{children}</ul> : <p className="text-sm text-muted-foreground">{empty ?? "Nobody."}</p>}
        {onAdd ? (
          <Button variant="outline" size="sm" className="mt-3" aria-label={addLabel ?? `Add to ${title}`} onClick={onAdd}>
            <Plus className="mr-1.5 size-4" />
            Add
          </Button>
        ) : null}
      </div>
    </section>
  );
}

/** Whoever or whatever has the setting. */
export function SettingRow({
  title,
  detail,
  people,
  warning,
  changeLabel,
  onChange,
  removeLabel,
  onRemove,
  toggle,
}: {
  title: string;
  detail?: React.ReactNode;
  /** A checkbox under the title that saves at once. */
  toggle?: { label: string; checked: boolean; busy?: boolean; onChange: (checked: boolean) => void };
  /** The people it covers now; none is worth a warning. */
  people?: { id: number; full_name: string }[];
  warning?: string;
  changeLabel?: string;
  onChange?: () => void;
  removeLabel?: string;
  onRemove?: () => void;
}) {
  return (
    <li className="flex items-start justify-between gap-3 rounded-lg border border-border px-3 py-2.5">
      <div className="min-w-0">
        <p className="break-words text-sm font-medium text-foreground">{title}</p>
        {detail ? <p className="mt-0.5 break-words text-xs text-foreground/80">{detail}</p> : null}
        {people?.length ? (
          <p className="mt-0.5 break-words text-xs text-muted-foreground">{people.map((person) => person.full_name).join(", ")}</p>
        ) : null}
        {warning || (people && !people.length) ? (
          <p className="mt-0.5 text-xs text-amber-800 dark:text-amber-200">{warning || "Nobody active now"}</p>
        ) : null}
        {toggle ? (
          <label className="mt-1.5 flex w-fit cursor-pointer items-center gap-2 text-xs text-foreground">
            <input
              type="checkbox"
              checked={toggle.checked}
              disabled={toggle.busy}
              onChange={(event) => toggle.onChange(event.target.checked)}
              className="size-4 shrink-0 accent-[#0d47a1]"
            />
            {toggle.label}
          </label>
        ) : null}
      </div>
      {onChange || onRemove ? (
        <div className="flex shrink-0 flex-wrap justify-end gap-1">
          {onChange ? (
            <Button variant="ghost" size="sm" aria-label={changeLabel} onClick={onChange}>
              Change
            </Button>
          ) : null}
          {onRemove ? (
            <Button variant="ghost" size="sm" aria-label={removeLabel} onClick={onRemove}>
              Remove
            </Button>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}
