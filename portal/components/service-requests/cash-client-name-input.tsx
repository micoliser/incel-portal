"use client";

import { useEffect, useId, useRef, useState } from "react";
import { BookUser, X } from "lucide-react";

import { Input } from "@/components/ui/input";
import { fetchCashClients, type CashClient } from "@/lib/api/clients";
import { cn } from "@/lib/utils";

/** The cash client a request is linked to. */
export type CashClientLink = { id: string; name: string };

/**
 * The client name on a cash request: type any name, or pick a matching active
 * cash client from the list. Picking links the request to that client; typing
 * again removes the link.
 */
export function CashClientNameInput({
  id,
  value,
  linked,
  onType,
  onPick,
  invalid,
  describedBy,
}: {
  id: string;
  value: string;
  linked: CashClientLink | null;
  onType: (name: string) => void;
  onPick: (client: CashClient) => void;
  invalid?: boolean;
  describedBy?: string;
}) {
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [matches, setMatches] = useState<CashClient[]>([]);
  const [active, setActive] = useState(-1);
  const [typed, setTyped] = useState(false);
  const blurTimer = useRef<number | undefined>(undefined);

  // Look up matches a moment after typing stops (only while typing: a picked name doesn't search again).
  useEffect(() => {
    const term = value.trim();
    if (!typed || term.length < 2) return;
    let cancelled = false;
    const timeout = window.setTimeout(() => {
      fetchCashClients({ search: term, status: "active", page_size: 8 })
        .then((data) => {
          if (cancelled) return;
          setMatches(data.results);
          setActive(-1);
        })
        .catch(() => !cancelled && setMatches([])); // Suggestions are a help; a typed name still works.
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timeout);
    };
  }, [value, typed]);

  useEffect(() => () => window.clearTimeout(blurTimer.current), []);

  // Matches show only for what is being typed now (two letters or more).
  const showList = open && typed && value.trim().length >= 2 && matches.length > 0;

  function pick(client: CashClient) {
    onPick(client);
    setTyped(false);
    setOpen(false);
    setMatches([]);
  }

  return (
    <div className="relative">
      <Input
        id={id}
        role="combobox"
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={showList && active >= 0 ? `${listId}-${active}` : undefined}
        aria-invalid={invalid}
        aria-describedby={describedBy}
        autoComplete="off"
        maxLength={200}
        value={value}
        className={cn(invalid && "border-destructive")}
        onChange={(event) => {
          setTyped(true);
          setOpen(true);
          onType(event.target.value);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => {
          blurTimer.current = window.setTimeout(() => setOpen(false), 150);
        }}
        onKeyDown={(event) => {
          if (!showList) return;
          if (event.key === "ArrowDown") {
            event.preventDefault();
            setActive((current) => (current + 1) % matches.length);
          } else if (event.key === "ArrowUp") {
            event.preventDefault();
            setActive((current) => (current <= 0 ? matches.length - 1 : current - 1));
          } else if (event.key === "Enter" && active >= 0) {
            event.preventDefault();
            pick(matches[active]);
          } else if (event.key === "Escape") {
            setOpen(false);
          }
        }}
      />
      {showList ? (
        <ul
          id={listId}
          role="listbox"
          aria-label="Cash clients"
          className="absolute z-20 mt-1 max-h-64 w-full overflow-y-auto rounded-lg border border-border bg-popover p-1 shadow-md"
        >
          {matches.map((client, index) => (
            <li
              key={client.id}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={index === active}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => pick(client)}
              className={cn(
                "cursor-pointer rounded-md px-3 py-2 text-sm",
                index === active ? "bg-accent text-accent-foreground" : "hover:bg-muted",
              )}
            >
              <span className="block font-medium text-foreground">{client.name}</span>
              {client.contact_person || client.phone ? (
                <span className="block text-xs text-muted-foreground">
                  {[client.contact_person, client.phone].filter(Boolean).join(" · ")}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {linked ? (
        <p className="mt-1.5 flex items-center gap-1.5 text-xs text-success-text">
          <BookUser className="size-3.5" aria-hidden="true" />
          On the cash client list
          <button
            type="button"
            onClick={() => onType(value)}
            className="ml-1 inline-flex items-center gap-0.5 text-muted-foreground hover:text-foreground"
            aria-label="Unlink from the cash client list"
          >
            <X className="size-3" aria-hidden="true" />
            Unlink
          </button>
        </p>
      ) : null}
    </div>
  );
}
