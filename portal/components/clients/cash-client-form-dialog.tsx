"use client";

import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { StaffPicker } from "@/components/clients/staff-picker";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import {
  createCashClient,
  fieldErrors,
  updateCashClient,
  type CashClient,
  type CashClientFormValues,
  type CashClientPayload,
  type ClientPeople,
  type PersonKind,
} from "@/lib/api/clients";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

const EMPTY: CashClientFormValues = {
  name: "",
  tin: "",
  contact_person: "",
  phone: "",
  email: "",
  address: "",
  status: "active",
  notes: "",
};
const NO_PEOPLE: ClientPeople = { relationship_manager: null, referrer: null };
const PERSON_KINDS: PersonKind[] = ["relationship_manager", "referrer"];

function valuesFrom(client: CashClient | null): CashClientFormValues {
  if (!client) return EMPTY;
  const { name, tin, contact_person, phone, email, address, status, notes } = client;
  return { name, tin, contact_person, phone, email, address, status, notes };
}

function peopleFrom(client: CashClient | null): ClientPeople {
  return client ? { relationship_manager: client.relationship_manager, referrer: client.referrer } : NO_PEOPLE;
}

/** Quick checks before sending; the server applies the full rules and its messages win. */
function checkLocally(values: CashClientFormValues) {
  const errors: Record<string, string> = {};
  if (!values.name.trim()) errors.name = "Name is required.";
  if (values.email.trim() && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(values.email.trim())) {
    errors.email = "Email must be a valid email address.";
  }
  return errors;
}

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The client to edit, or null to add one. */
  client: CashClient | null;
  onSaved: (client: CashClient) => void;
};

/** Add or edit a cash client: only the name is required. */
export function CashClientFormDialog({ open, onOpenChange, client, onSaved }: Props) {
  const [values, setValues] = useState<CashClientFormValues>(EMPTY);
  const [people, setPeople] = useState<ClientPeople>(NO_PEOPLE);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open) {
      setValues(valuesFrom(client));
      setPeople(peopleFrom(client));
      setErrors({});
    }
  }, [open, client]);

  const clearError = (key: string) =>
    setErrors((current) => {
      if (!current[key]) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });

  const set = (field: keyof CashClientFormValues) => (value: string) => {
    setValues((current) => ({ ...current, [field]: value }));
    clearError(field);
  };

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    const local = checkLocally(values);
    if (Object.keys(local).length) {
      setErrors(local);
      return;
    }
    setSaving(true);
    try {
      let payload: CashClientPayload = { ...values };
      for (const kind of PERSON_KINDS) payload[`${kind}_id`] = people[kind]?.id ?? null;
      if (client) {
        // Only what changed, so the history shows exactly that.
        const before = valuesFrom(client);
        const beforePeople = peopleFrom(client);
        payload = Object.fromEntries(
          Object.entries(values).filter(([key, value]) => before[key as keyof CashClientFormValues] !== value),
        );
        for (const kind of PERSON_KINDS) {
          const id = people[kind]?.id ?? null;
          if (id !== (beforePeople[kind]?.id ?? null)) payload[`${kind}_id`] = id;
        }
        if (!Object.keys(payload).length) {
          onOpenChange(false);
          return;
        }
      }
      const saved = client ? await updateCashClient(client.id, payload) : await createCashClient(payload);
      toast.success(client ? "Cash client updated." : "Cash client added.");
      onSaved(saved);
      onOpenChange(false);
    } catch (error) {
      const byField = fieldErrors(error);
      if (Object.keys(byField).length) setErrors(byField);
      else toast.error(extractApiErrorMessage(error, "The cash client could not be saved."));
    } finally {
      setSaving(false);
    }
  }

  const field = (
    name: keyof CashClientFormValues,
    label: string,
    props: React.ComponentProps<typeof Input> = {},
    required = false,
  ) => (
    <div className="space-y-1.5">
      <Label htmlFor={`cash-client-${name}`}>
        <span>
          {label}
          {required ? <span className="text-destructive-text"> *</span> : null}
        </span>
      </Label>
      <Input
        id={`cash-client-${name}`}
        value={values[name]}
        onChange={(event) => set(name)(event.target.value)}
        aria-invalid={Boolean(errors[name])}
        aria-describedby={errors[name] ? `cash-client-${name}-error` : undefined}
        className={cn(errors[name] && "border-destructive")}
        {...props}
      />
      {errors[name] ? (
        <p id={`cash-client-${name}-error`} className="text-xs text-destructive-text">
          {errors[name]}
        </p>
      ) : null}
    </div>
  );

  return (
    <Dialog open={open} onOpenChange={(next) => !saving && onOpenChange(next)}>
      <DialogContent className="sm:max-w-2xl max-h-[90vh] overflow-y-auto">
        <form onSubmit={handleSubmit} noValidate>
          <DialogHeader>
            <DialogTitle>{client ? `Edit ${client.name}` : "Add cash client"}</DialogTitle>
            <DialogDescription>
              {client
                ? "Changes are recorded in the client's history with your name."
                : "Only the name is required. The same company can also be a credit client."}
            </DialogDescription>
          </DialogHeader>

          <div className="mt-5 grid gap-4 sm:grid-cols-2">
            <div className="sm:col-span-2">{field("name", "Name", { maxLength: 200, autoFocus: true }, true)}</div>
            {field("tin", "TIN", { maxLength: 20, inputMode: "numeric", placeholder: "Optional, e.g. 12345678-0001" })}
            {field("contact_person", "Contact person", { maxLength: 150 })}
            {field("phone", "Phone", { maxLength: 30, type: "tel", placeholder: "+234 803 123 4567" })}
            {field("email", "Email", { maxLength: 254, type: "email" })}
            <div className="sm:col-span-2 space-y-1.5">
              <Label htmlFor="cash-client-address">Address</Label>
              <Textarea
                id="cash-client-address"
                value={values.address}
                maxLength={500}
                rows={2}
                onChange={(event) => set("address")(event.target.value)}
                aria-invalid={Boolean(errors.address)}
              />
              {errors.address ? <p className="text-xs text-destructive-text">{errors.address}</p> : null}
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="cash-client-status">Status</Label>
              <Select value={values.status} onValueChange={set("status")}>
                <SelectTrigger id="cash-client-status" className="w-full">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="active">Active</SelectItem>
                  <SelectItem value="inactive">Inactive</SelectItem>
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground">Inactive clients are not offered on new requests.</p>
            </div>
            <div className="hidden sm:block" />

            {PERSON_KINDS.map((kind) => (
              <StaffPicker
                key={kind}
                kind={kind}
                id={`cash-client-${kind}`}
                value={people[kind]}
                onChange={(person) => {
                  setPeople((current) => ({ ...current, [kind]: person }));
                  clearError(`${kind}_id`);
                }}
                error={errors[`${kind}_id`]}
              />
            ))}

            <div className="sm:col-span-2 space-y-1.5">
              <Label htmlFor="cash-client-notes">Notes</Label>
              <Textarea
                id="cash-client-notes"
                value={values.notes}
                maxLength={2000}
                rows={3}
                onChange={(event) => set("notes")(event.target.value)}
              />
              {errors.notes ? <p className="text-xs text-destructive-text">{errors.notes}</p> : null}
            </div>
          </div>

          <DialogFooter className="mt-6">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={saving}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving} className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
              {saving ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
              {client ? "Save changes" : "Add client"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
