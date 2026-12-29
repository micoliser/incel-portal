"use client";

import { useEffect, useState } from "react";
import { toast } from "sonner";

import { PageErrorCard } from "@/components/page-error-card";
import { ClientsAndSalesSetup, EmailsSetup, WiderAccessSetup } from "@/components/service-requests/setup-access";
import {
  AddBackupDialog,
  AddGroupDialog,
  RemoveBackupDialog,
  RemoveGroupDialog,
} from "@/components/service-requests/setup-dialogs";
import { Setting, SettingRow, SettingsGroup } from "@/components/service-requests/setup-parts";
import { Skeleton } from "@/components/ui/skeleton";
import {
  fetchRequestSetup,
  otherServicesWith,
  setGroupMain,
  type RequestSetup,
  type SetupBackup,
  type SetupStage,
  type StageGroup,
} from "@/lib/api/request-setup";
import type { ServiceKind } from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

type Open =
  | { what: "add"; stage: SetupStage }
  | { what: "remove"; stage: SetupStage; group: StageGroup }
  | { what: "add_backup" }
  | { what: "remove_backup"; backup: SetupBackup }
  | null;

const SECTIONS = [
  { key: "requests", label: "Requests", about: "Who submits, reviews, approves, pays out, exports and views, for each service." },
  { key: "clients", label: "Clients and Sales", about: "Who sees and edits clients, and who can be a relationship manager." },
  { key: "emails", label: "Emails", about: "The shared email addresses that units are emailed at." },
  { key: "access", label: "Who sees everything", about: "Executive roles, superusers, and who the supervisors and line managers are." },
] as const;

type Section = (typeof SECTIONS)[number]["key"];

/** A request's stages, in the order it meets them; the rest take part beside them. */
const STEPS = ["submit", "review", "first_approval", "recommend", "final_approval"];

/** One of a few, side by side. */
function Choices<Key extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: { key: Key; label: string }[];
  value: Key;
  onChange: (key: Key) => void;
}) {
  return (
    <div role="group" aria-label={label} className="flex">
      <div className="inline-flex max-w-full items-center gap-1 overflow-x-auto rounded-lg border border-border bg-muted/60 p-1">
        {options.map((option) => (
          <button
            key={option.key}
            type="button"
            aria-pressed={option.key === value}
            onClick={() => onChange(option.key)}
            className={cn(
              "shrink-0 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              option.key === value
                ? "bg-background text-foreground shadow-xs"
                : "text-muted-foreground hover:bg-background/60 hover:text-foreground",
            )}
          >
            {option.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/** Superusers: every setting of the service request module, by topic (2026-12-21). */
export default function RequestSetupPage() {
  const [setup, setSetup] = useState<RequestSetup | null>(null);
  const [error, setError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const [selected, setSelected] = useState<ServiceKind>("ticket");
  const [open, setOpen] = useState<Open>(null);
  const [section, setSection] = useState<Section>("requests");
  const [savingMain, setSavingMain] = useState("");

  useEffect(() => {
    let cancelled = false;
    fetchRequestSetup()
      .then((data) => !cancelled && (setSetup(data), setError("")))
      .catch((err) => !cancelled && setError(extractApiErrorMessage(err, "The approval setup could not be loaded.")));
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);

  if (error && !setup) {
    return <PageErrorCard title="Approval setup not available" message={error} onRetry={() => setReloadKey((key) => key + 1)} />;
  }

  const service = setup?.services.find((item) => item.service === selected);
  const close = () => setOpen(null);
  async function markMain(group: StageGroup, isMain: boolean) {
    setSavingMain(group.id);
    try {
      setSetup(await setGroupMain(group.id, isMain));
    } catch (err) {
      toast.error(extractApiErrorMessage(err, "It was not saved. Try again."));
    } finally {
      setSavingMain("");
    }
  }
  const renderStage = (stage: SetupStage) => (
    <Setting
      key={stage.purpose}
      title={stage.label}
      description={
        stage.can_mark_main
          ? `${stage.description} Only the ticked groups are emailed when it is this step's turn; everyone here can still act. With none ticked, or none of them able to act on a request, everyone here who can is emailed.`
          : stage.description
      }
      required={stage.required}
      onAdd={stage.can_add ? () => setOpen({ what: "add", stage }) : undefined}
    >
      {stage.groups.map((group) => (
        <SettingRow
          key={group.id}
          title={group.label}
          // One person's row is their name already.
          detail={group.kind === "person" && group.people.length ? "Named on their own" : undefined}
          people={group.kind === "person" && group.people.length ? undefined : group.people}
          removeLabel={`Remove ${group.label} from ${stage.label}`}
          onRemove={() => setOpen({ what: "remove", stage, group })}
          toggle={
            stage.can_mark_main
              ? {
                  label: "Main: emailed at its turn (every service)",
                  checked: group.is_main,
                  busy: savingMain === group.id,
                  onChange: (checked) => markMain(group, checked),
                }
              : undefined
          }
        />
      ))}
    </Setting>
  );

  return (
    <div className="space-y-6 max-w-full">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">Approval setup</h1>
        <p className="mt-1 max-w-3xl text-sm text-muted-foreground">
          Every setting for service requests and clients, in one place. A change applies at once, to requests already
          waiting too, and is recorded in the audit log.
        </p>
      </div>

      {!setup || !service ? (
        <div className="space-y-4">
          <Skeleton className="h-10 w-full max-w-xl rounded-lg" />
          <Skeleton className="h-96 rounded-xl" />
        </div>
      ) : (
        <>
          <div role="group" aria-label="Settings" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {SECTIONS.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-pressed={item.key === section}
                onClick={() => setSection(item.key)}
                className={cn(
                  "flex flex-col rounded-xl border bg-card p-4 text-left transition-colors",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  item.key === section ? "border-[#0d47a1] ring-1 ring-[#0d47a1]" : "border-border hover:bg-muted/50",
                )}
              >
                <span className="block text-sm font-semibold text-foreground">{item.label}</span>
                <span className="mt-1 block text-xs text-muted-foreground">{item.about}</span>
              </button>
            ))}
          </div>

          {section === "clients" ? <ClientsAndSalesSetup setup={setup} onSaved={setSetup} /> : null}
          {section === "emails" ? <EmailsSetup setup={setup} onSaved={setSetup} /> : null}
          {section === "access" ? <WiderAccessSetup setup={setup} onSaved={setSetup} /> : null}
          {section === "requests" ? (
            <>
              <Choices
                label="Service"
                options={setup.services.map((item) => ({ key: item.service, label: item.label }))}
                value={selected}
                onChange={setSelected}
              />
              <SettingsGroup
                title="The steps of a request"
                description="In the order a request meets them. Only requests that need approval go through the approvals. Nobody decides on their own request, and whoever reviews one cannot also give its first approval."
              >
                {service.stages.filter((stage) => STEPS.includes(stage.purpose)).sort((a, b) => STEPS.indexOf(a.purpose) - STEPS.indexOf(b.purpose)).map(renderStage)}
              </SettingsGroup>
              <SettingsGroup
                title="Others who take part"
                description="They do not hold a request up. Everyone named for a service, here or in its steps, can view its requests."
              >
                {service.stages.filter((stage) => !STEPS.includes(stage.purpose)).map(renderStage)}
              </SettingsGroup>
              <SettingsGroup title="Cover for the head of Operations" description="The same for every service.">
                <Setting
                  title="Backups"
                  description="Stands in wherever the supervisor is named, at any time."
                  empty="Nobody. The head of Operations' own requests wait for a backup to review them."
                  addLabel="Add a backup"
                  onAdd={setup.options.backup_units.length ? () => setOpen({ what: "add_backup" }) : undefined}
                >
                  {setup.backups.map((backup) => (
                    <SettingRow
                      key={backup.id}
                      title={backup.person.full_name}
                      detail={`For ${backup.supervisor || "the supervisor"}, ${backup.unit.label}`}
                      removeLabel={`Remove the backup ${backup.person.full_name}`}
                      onRemove={() => setOpen({ what: "remove_backup", backup })}
                    />
                  ))}
                </Setting>
              </SettingsGroup>
            </>
          ) : null}

          {open?.what === "add" ? (
            <AddGroupDialog setup={setup} service={service} stage={open.stage} onClose={close} onSaved={setSetup} />
          ) : null}
          {open?.what === "remove" ? (
            <RemoveGroupDialog
              service={service}
              stage={open.stage}
              group={open.group}
              others={otherServicesWith(setup, service.service, open.stage.purpose, open.group)}
              onClose={close}
              onSaved={setSetup}
            />
          ) : null}
          {open?.what === "add_backup" ? (
            <AddBackupDialog units={setup.options.backup_units} onClose={close} onSaved={setSetup} />
          ) : null}
          {open?.what === "remove_backup" ? (
            <RemoveBackupDialog backup={open.backup} onClose={close} onSaved={setSetup} />
          ) : null}
        </>
      )}
    </div>
  );
}
