"use client";

import Link from "next/link";
import { useState } from "react";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { RemoveDialog } from "@/components/service-requests/setup-dialogs";
import { Setting, SettingRow, SettingsGroup } from "@/components/service-requests/setup-parts";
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
import {
  changeSetting,
  removeEmailGroup,
  saveEmailGroup,
  type ClientAccess,
  type ClientAccessRow,
  type EmailGroup,
  type RequestSetup,
  type SettingChange,
  type SetupOption,
} from "@/lib/api/request-setup";
import { extractApiErrorMessage } from "@/lib/api-errors";

type SectionProps = { setup: RequestSetup; onSaved: (setup: RequestSetup) => void };

/** Picks a unit, department or role (and a level, for client access) and switches the setting on. */
function SettingDialog({
  title,
  description,
  noun,
  options,
  levels,
  current,
  change,
  onClose,
  onSaved,
}: {
  title: string;
  description: string;
  noun: string;
  options: SetupOption[];
  levels?: RequestSetup["options"]["access_levels"];
  /** Set when changing the level of one that has it already. */
  current?: ClientAccessRow;
  change: (id: string, level: ClientAccess) => SettingChange;
  onClose: () => void;
  onSaved: (setup: RequestSetup) => void;
}) {
  const [target, setTarget] = useState(current?.id ?? "");
  const [level, setLevel] = useState<ClientAccess>(current?.access ?? "view");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!target) {
      setError(`Choose a ${noun}.`);
      return;
    }
    setBusy(true);
    try {
      onSaved(await changeSetting(change(target, level)));
      toast.success("Saved.");
      onClose();
    } catch (err) {
      setError(extractApiErrorMessage(err, "It was not saved. Try again."));
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !busy && !open && onClose()}>
      <DialogContent>
        <form onSubmit={save} noValidate className="min-w-0 space-y-5">
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription>{description}</DialogDescription>
          </DialogHeader>
          {current ? null : (
            <div className="space-y-1.5">
              <Label htmlFor="setting-target">{noun[0].toUpperCase() + noun.slice(1)}</Label>
              <Select
                value={target}
                onValueChange={(value) => {
                  setTarget(value);
                  setError("");
                }}
              >
                <SelectTrigger id="setting-target">
                  <SelectValue placeholder={`Choose a ${noun}`} />
                </SelectTrigger>
                <SelectContent>
                  {options.map((option) => (
                    <SelectItem key={option.id} value={option.id}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}
          {levels ? (
            <fieldset>
              <legend className="mb-2 text-sm font-medium">What they can do</legend>
              <div className="space-y-1.5">
                {levels.map((item) => (
                  <label key={item.value} className="flex cursor-pointer items-center gap-2 text-sm">
                    <input
                      type="radio"
                      name="access-level"
                      checked={level === item.value}
                      onChange={() => {
                        setLevel(item.value);
                        setError("");
                      }}
                      className="size-4 shrink-0 accent-[#0d47a1]"
                    />
                    {item.label}
                  </label>
                ))}
              </div>
            </fieldset>
          ) : null}
          <FormFooter error={error} busy={busy} label={current ? "Save" : "Add"} onClose={onClose} />
        </form>
      </DialogContent>
    </Dialog>
  );
}

function FormFooter({ error, busy, label, onClose }: { error: string; busy: boolean; label: string; onClose: () => void }) {
  return (
    <>
      {error ? (
        <p role="alert" className="text-sm text-destructive-text">
          {error}
        </p>
      ) : null}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy} className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
          {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
          {label}
        </Button>
      </DialogFooter>
    </>
  );
}

/** Those not in the list already. */
function without(options: SetupOption[], rows: { id: string }[]) {
  return options.filter((option) => !rows.some((row) => row.id === option.id));
}

type Removal = { title: string; description: string; change: SettingChange };

function RemoveSetting({ removal, onClose, onSaved }: { removal: Removal; onClose: () => void; onSaved: SectionProps["onSaved"] }) {
  return (
    <RemoveDialog
      title={removal.title}
      description={removal.description}
      onClose={onClose}
      run={async () => {
        onSaved(await changeSetting(removal.change));
        toast.success("Removed.");
      }}
    />
  );
}

const CLIENT_KINDS = {
  credit: {
    field: "credit_client_access",
    title: "Credit clients",
    description:
      "Units that can see credit clients, or add, edit and import them. Whatever a unit has here it also has for cash clients.",
  },
  cash: {
    field: "cash_client_access",
    title: "Cash clients",
    description: "Access to cash clients on top of what a unit has for credit clients. Anyone who submits requests can already pick a cash client on one.",
  },
} as const;

type ClientKind = keyof typeof CLIENT_KINDS;

/** Who works with clients, and who Sales are. */
export function ClientsAndSalesSetup({ setup, onSaved }: SectionProps) {
  const [open, setOpen] = useState<
    | { what: "access"; kind: ClientKind; current?: ClientAccessRow }
    | { what: "department" }
    | { what: "sales" }
    | { what: "remove"; removal: Removal }
    | null
  >(null);
  const close = () => setOpen(null);
  const rows = { credit: setup.credit_client_units, cash: setup.cash_client_units };

  return (
    <>
      <SettingsGroup
        title="Client records"
        description="Who can open every client, and who can add and edit them. Executives can always view them. Recording repayments belongs to Tourism Accounts, under Requests."
      >
        {(Object.keys(CLIENT_KINDS) as ClientKind[]).map((kind) => {
          const { field, title, description } = CLIENT_KINDS[kind];
          return (
            <Setting
              key={kind}
              title={title}
              description={description}
              empty="No unit."
              onAdd={() => setOpen({ what: "access", kind })}
            >
              {rows[kind].map((row) => (
                <SettingRow
                  key={row.id}
                  title={row.label}
                  detail={`${row.access_label}${row.access.startsWith("supervisor") ? ` (${row.supervisor || "no supervisor now"})` : ""}`}
                  people={row.people}
                  changeLabel={`Change ${row.label} for ${title}`}
                  onChange={() => setOpen({ what: "access", kind, current: row })}
                  removeLabel={`Remove ${row.label} from ${title}`}
                  onRemove={() =>
                    setOpen({
                      what: "remove",
                      removal: {
                        title: `Remove from ${title}`,
                        description: `${row.label} no longer has its own access to ${title.toLowerCase()}. It applies at once.`,
                        change: { on: "units", id: row.id, set: { [field]: "" } },
                      },
                    })
                  }
                />
              ))}
            </Setting>
          );
        })}
        <Setting
          title="Line managers who view clients"
          description="The line managers of these departments can view every credit and cash client, and not change them."
          empty="No department."
          onAdd={() => setOpen({ what: "department" })}
        >
          {setup.client_departments.map((row) => (
            <SettingRow
              key={row.id}
              title={`The line manager of ${row.label}`}
              people={row.people}
              removeLabel={`Remove ${row.label} from Line managers who view clients`}
              onRemove={() =>
                setOpen({
                  what: "remove",
                  removal: {
                    title: "Remove from Line managers who view clients",
                    description: `The line manager of ${row.label} can no longer view clients, unless something else lets them. It applies at once.`,
                    change: { on: "departments", id: row.id, set: { manager_views_credit_clients: false } },
                  },
                })
              }
            />
          ))}
        </Setting>
      </SettingsGroup>

      <SettingsGroup title="Sales" description="Salespeople each look after their own clients.">
        <Setting
          title="Sales units"
          description="People in these units can be chosen as a client's relationship manager. They see only their own clients and those clients' requests, and can comment on them and download them as an Excel file."
          empty="No unit, so nobody can be chosen as a relationship manager."
          onAdd={() => setOpen({ what: "sales" })}
        >
          {setup.sales_units.map((row) => (
            <SettingRow
              key={row.id}
              title={row.label}
              people={row.people}
              removeLabel={`Remove ${row.label} from Sales units`}
              onRemove={() =>
                setOpen({
                  what: "remove",
                  removal: {
                    title: "Remove from Sales units",
                    description: `People in ${row.label} can no longer be chosen as a relationship manager, and stop seeing their clients and those clients' requests unless something else lets them. Clients keep the relationship manager they have. It applies at once.`,
                    change: { on: "units", id: row.id, set: { provides_relationship_managers: false } },
                  },
                })
              }
            />
          ))}
        </Setting>
      </SettingsGroup>

      {open?.what === "access" ? (
        <SettingDialog
          title={open.current ? `${open.current.label}: ${CLIENT_KINDS[open.kind].title.toLowerCase()}` : `Add to ${CLIENT_KINDS[open.kind].title}`}
          description="It applies at once."
          noun="unit"
          options={without(setup.options.units, rows[open.kind])}
          levels={setup.options.access_levels}
          current={open.current}
          change={(id, level) => ({ on: "units", id, set: { [CLIENT_KINDS[open.kind].field]: level } })}
          onClose={close}
          onSaved={onSaved}
        />
      ) : null}
      {open?.what === "department" ? (
        <SettingDialog
          title="Add to Line managers who view clients"
          description="The department's line manager can view every client at once."
          noun="department"
          options={without(setup.options.departments, setup.client_departments)}
          change={(id) => ({ on: "departments", id, set: { manager_views_credit_clients: true } })}
          onClose={close}
          onSaved={onSaved}
        />
      ) : null}
      {open?.what === "sales" ? (
        <SettingDialog
          title="Add to Sales units"
          description="Everyone in the unit, and its supervisor, can then be a relationship manager."
          noun="unit"
          options={without(setup.options.units, setup.sales_units)}
          change={(id) => ({ on: "units", id, set: { provides_relationship_managers: true } })}
          onClose={close}
          onSaved={onSaved}
        />
      ) : null}
      {open?.what === "remove" ? <RemoveSetting removal={open.removal} onClose={close} onSaved={onSaved} /> : null}
    </>
  );
}

function EmailGroupDialog({
  setup,
  group,
  onClose,
  onSaved,
}: SectionProps & { group?: EmailGroup; onClose: () => void }) {
  const [name, setName] = useState(group?.name ?? "");
  const [address, setAddress] = useState(group?.address ?? "");
  const [unit, setUnit] = useState(group?.unit.id ?? "");
  const [everyRequest, setEveryRequest] = useState(group?.every_request ?? false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const units = setup.options.units.filter(
    (option) => option.id === group?.unit.id || !setup.email_groups.some((other) => other.unit.id === option.id),
  );

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!unit || !address.trim() || !name.trim()) {
      setError(!unit ? "Choose a unit." : !address.trim() ? "Enter the email address." : "Enter a name.");
      return;
    }
    setBusy(true);
    try {
      onSaved(await saveEmailGroup({ name: name.trim(), address: address.trim(), unit_id: unit, every_request: everyRequest }, group?.id));
      toast.success("Saved.");
      onClose();
    } catch (err) {
      setError(extractApiErrorMessage(err, "It was not saved. Try again."));
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !busy && !open && onClose()}>
      <DialogContent>
        <form onSubmit={save} noValidate className="min-w-0 space-y-5">
          <DialogHeader>
            <DialogTitle>{group ? "Change the shared address" : "Add a shared address"}</DialogTitle>
            <DialogDescription>
              Service request and client emails for the unit go here. Check the address: they contain client details.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="email-unit">Unit</Label>
            <Select value={unit} onValueChange={setUnit}>
              <SelectTrigger id="email-unit">
                <SelectValue placeholder="Choose a unit" />
              </SelectTrigger>
              <SelectContent>
                {units.map((option) => (
                  <SelectItem key={option.id} value={option.id}>
                    {option.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="email-address">Email address</Label>
            <Input id="email-address" type="email" value={address} onChange={(event) => setAddress(event.target.value)} />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="email-name">Name</Label>
            <Input id="email-name" value={name} maxLength={80} aria-describedby="email-name-help" onChange={(event) => setName(event.target.value)} />
            <p id="email-name-help" className="text-xs text-muted-foreground">
              Emails greet the address by this name.
            </p>
          </div>
          <label className="flex cursor-pointer items-start gap-2 text-sm">
            <input
              type="checkbox"
              checked={everyRequest}
              onChange={(event) => setEveryRequest(event.target.checked)}
              className="mt-0.5 size-4 shrink-0 accent-[#0d47a1]"
            />
            <span>Email it about every request, whoever it concerns</span>
          </label>
          <FormFooter error={error} busy={busy} label={group ? "Save" : "Add"} onClose={onClose} />
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** The shared mailboxes. */
export function EmailsSetup({ setup, onSaved }: SectionProps) {
  const [open, setOpen] = useState<{ what: "edit"; group?: EmailGroup } | { what: "remove"; group: EmailGroup } | null>(null);
  const close = () => setOpen(null);
  return (
    <>
      <SettingsGroup
        title="Where emails go"
        description="Everyone is always told in the portal one by one. Emails go to each person's own address, unless their unit has a shared address here."
      >
        <Setting
          title="Shared email addresses"
          description="When anyone in the unit is to be emailed about a request or a client, one email goes to the shared address instead of their own."
          empty="None. Everyone is emailed at their own address."
          addLabel="Add a shared address"
          onAdd={() => setOpen({ what: "edit" })}
        >
          {setup.email_groups.map((group) => (
            <SettingRow
              key={group.id}
              title={group.address}
              detail={`For ${group.unit.label}, greeted as "${group.name}". ${
                group.every_request
                  ? "Also emailed about every request, except when it is someone's turn to act."
                  : "Emailed only when someone in the unit is."
              }`}
              people={group.people}
              warning={group.unit_active ? undefined : "Not used now: the unit is inactive."}
              changeLabel={`Change ${group.address}`}
              onChange={() => setOpen({ what: "edit", group })}
              removeLabel={`Remove ${group.address}`}
              onRemove={() => setOpen({ what: "remove", group })}
            />
          ))}
        </Setting>
      </SettingsGroup>
      {open?.what === "edit" ? <EmailGroupDialog setup={setup} group={open.group} onClose={close} onSaved={onSaved} /> : null}
      {open?.what === "remove" ? (
        <RemoveDialog
          title="Remove the shared address"
          description={`${open.group.address} gets no more emails. People in ${open.group.unit.label} are emailed at their own address instead.`}
          onClose={close}
          run={async () => {
            onSaved(await removeEmailGroup(open.group.id));
            toast.success("Removed.");
          }}
        />
      ) : null}
    </>
  );
}

/** Access that reaches past service requests. */
export function WiderAccessSetup({ setup, onSaved }: SectionProps) {
  const [open, setOpen] = useState<{ what: "add" } | { what: "remove"; removal: Removal } | null>(null);
  const close = () => setOpen(null);
  return (
    <>
      <SettingsGroup
        title="Whole portal"
        description="These reach past service requests, to every part of the portal. Change them with care."
      >
        <Setting
          title="Executive roles"
          description="Everyone with these roles sees everything in the portal: every request and client, and every department's tasks, reports and staff."
          empty="No role."
          onAdd={() => setOpen({ what: "add" })}
        >
          {setup.global_roles.map((row) => (
            <SettingRow
              key={row.id}
              title={row.label}
              people={row.people}
              removeLabel={`Remove ${row.label} from Executive roles`}
              onRemove={() =>
                setOpen({
                  what: "remove",
                  removal: {
                    title: "Remove from Executive roles",
                    description: `Everyone with the role ${row.label} stops seeing everything, across the whole portal and not only here. It applies at once.`,
                    change: { on: "roles", id: row.id, set: { has_global_access: false } },
                  },
                })
              }
            />
          ))}
        </Setting>
        <Setting
          title="Superusers"
          description="The only people who can open this page. They can also see and change everything. Superusers are made in Django admin, not here."
        >
          {setup.superusers.map((person) => (
            <SettingRow key={person.id} title={person.full_name} />
          ))}
        </Setting>
      </SettingsGroup>
      <SettingsGroup
        title="Supervisors and line managers"
        description={
          <>
            Many settings name a unit&apos;s supervisor or a department&apos;s line manager. Who holds those posts is set on
            the{" "}
            <Link href="/departments" className="font-medium text-[#0d47a1] underline underline-offset-2 dark:text-blue-300">
              Departments page
            </Link>
            , and changing one there changes it everywhere here.
          </>
        }
      >
        <Setting title="Unit supervisors" description="The supervisor of each unit now.">
          {setup.options.units.map((unit) => (
            <SettingRow key={unit.id} title={unit.label} detail={unit.supervisor || undefined} warning={unit.supervisor ? undefined : "No supervisor"} />
          ))}
        </Setting>
        <Setting title="Department line managers" description="The line manager of each department now.">
          {setup.options.departments.map((department) => (
            <SettingRow
              key={department.id}
              title={department.label}
              detail={department.manager || undefined}
              warning={department.manager ? undefined : "No line manager"}
            />
          ))}
        </Setting>
      </SettingsGroup>
      {open?.what === "add" ? (
        <SettingDialog
          title="Add to Executive roles"
          description="Everyone with the role will see everything in the whole portal at once, not only service requests."
          noun="role"
          options={without(setup.options.roles, setup.global_roles)}
          change={(id) => ({ on: "roles", id, set: { has_global_access: true } })}
          onClose={close}
          onSaved={onSaved}
        />
      ) : null}
      {open?.what === "remove" ? <RemoveSetting removal={open.removal} onClose={close} onSaved={onSaved} /> : null}
    </>
  );
}
