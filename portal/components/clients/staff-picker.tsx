"use client";

import { X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { UserCombobox, type UserOption } from "@/components/ui/user-combobox";
import { PEOPLE_ENDPOINT, PERSON_LABELS, type PersonKind } from "@/lib/api/clients";
import type { UserSummary } from "@/lib/api/types";

const PLACEHOLDERS: Record<PersonKind, string> = {
  relationship_manager: "Choose from Sales",
  referrer: "Choose a member of staff",
};

/** An optional relationship manager or referrer, searched from the staff who can be one. */
export function StaffPicker({
  kind,
  id,
  value,
  onChange,
  error,
  label = PERSON_LABELS[kind],
}: {
  kind: PersonKind;
  id: string;
  value: UserSummary | null;
  onChange: (person: UserSummary | null) => void;
  error?: string;
  label?: string;
}) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{label}</Label>
      <div className="flex items-center gap-1.5">
        <div className="min-w-0 flex-1">
          <UserCombobox
            id={id}
            value={value ? String(value.id) : ""}
            defaultUser={value}
            apiEndpoint={PEOPLE_ENDPOINT}
            additionalParams={{ kind }}
            placeholder={PLACEHOLDERS[kind]}
            onChange={(_id, user) => onChange(user ? (user as UserOption as UserSummary) : null)}
          />
        </div>
        {value ? (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={`Clear ${label.toLowerCase()}`}
            onClick={() => onChange(null)}
          >
            <X className="size-4" />
          </Button>
        ) : null}
      </div>
      {error ? <p className="text-xs text-destructive-text">{error}</p> : null}
    </div>
  );
}

/** A person's name as the portal shows it, or a dash. */
export function personName(person: UserSummary | null | undefined) {
  if (!person) return "—";
  return person.full_name || `${person.first_name} ${person.last_name}`.trim() || person.email;
}
