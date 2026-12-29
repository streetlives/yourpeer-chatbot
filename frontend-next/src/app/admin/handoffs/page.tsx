// Copyright (c) 2024 Streetlives, Inc.
//
// Use of this source code is governed by an MIT-style
// license that can be found in the LICENSE file or at
// https://opensource.org/licenses/MIT.

"use client";

import { useCallback, useEffect, useState } from "react";
import { useStaff } from "@/components/admin/admin-auth-guard";
import { HANDOFF_DAYS } from "@/lib/retention";

interface Handoff {
  id: string;
  created_at: string;
  status: "open" | "claimed" | "closed";
  assigned_to: string | null;
  need: string | null;
  location: string | null;
  age: number | null;
  gender: string | null;
  urgency: string | null;
  /** Present only for the navigator who took the case. */
  name?: string;
  contact?: string;
  background?: string[];
}

type Action = "claim" | "release" | "close";

const BUTTON =
  "px-3 py-1.5 rounded-lg text-sm font-medium border border-neutral-300 dark:border-neutral-700 " +
  "hover:bg-neutral-50 dark:hover:bg-neutral-800 disabled:opacity-50";
const STATUS_ORDER = { claimed: 0, open: 1, closed: 2 };

async function request(path: string, method = "GET") {
  const res = await fetch(`/api/admin/handoffs${path}`, { method, cache: "no-store" });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(body?.detail || "Couldn't load requests. Try again.");
  return body;
}

export default function HandoffsPage() {
  const staff = useStaff();
  const [handoffs, setHandoffs] = useState<Handoff[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setHandoffs(await request(""));
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch on mount
    load();
    const timer = setInterval(load, 60_000);
    return () => clearInterval(timer);
  }, [load]);

  async function act(handoff: Handoff, action: Action) {
    if (
      action === "close" &&
      !window.confirm("Close this request? The contact details will be deleted and can't be recovered.")
    )
      return;
    setBusy(true);
    setError("");
    try {
      await request(`/${handoff.id}/${action}`, "POST");
    } catch (e) {
      setError((e as Error).message);
    }
    await load();
    setBusy(false);
  }

  const sorted = [...(handoffs ?? [])].sort(
    (a, b) => STATUS_ORDER[a.status] - STATUS_ORDER[b.status],
  );

  return (
    <section>
      <h2 className="text-lg font-semibold mb-1">Requests for a peer navigator</h2>
      <p className="text-sm text-neutral-500 dark:text-neutral-400 mb-5">
        Take a request to see contact details. Requests are deleted {HANDOFF_DAYS} days after they
        were sent.
      </p>
      {error && (
        <p role="alert" className="mb-4 text-sm text-red-600 dark:text-red-400">
          {error}
        </p>
      )}
      {handoffs === null && !error && <p className="text-sm text-neutral-500">Loading…</p>}
      {handoffs?.length === 0 && <p className="text-sm text-neutral-500">No requests right now.</p>}
      <ul className="flex flex-col gap-3">
        {sorted.map((h) => {
          const mine = h.assigned_to === staff.name;
          const details = [h.location, h.age && `age ${h.age}`, h.gender, h.urgency].filter(Boolean);
          return (
            <li
              key={h.id}
              className="p-4 rounded-xl bg-white dark:bg-neutral-900 border border-neutral-200 dark:border-neutral-800"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <p className="font-medium">{h.need?.replaceAll("_", " ") || "Need not stated"}</p>
                  <p className="text-sm text-neutral-600 dark:text-neutral-300">
                    {details.join(" · ") || "No other details"}
                  </p>
                  <p className="text-xs text-neutral-500 mt-1">
                    Sent {new Date(h.created_at).toLocaleString()} ·{" "}
                    {h.status === "open"
                      ? "Waiting"
                      : `${h.status === "closed" ? "Closed by" : "Taken by"} ${mine ? "you" : h.assigned_to}`}
                  </p>
                </div>
                <div className="flex gap-2">
                  {h.status === "open" && (
                    <button className={BUTTON} disabled={busy} onClick={() => act(h, "claim")}>
                      Take request
                    </button>
                  )}
                  {h.status === "claimed" && (mine || staff.role === "admin") && (
                    <button className={BUTTON} disabled={busy} onClick={() => act(h, "release")}>
                      Put back
                    </button>
                  )}
                  {h.status === "claimed" && mine && (
                    <button className={BUTTON} disabled={busy} onClick={() => act(h, "close")}>
                      Close and delete contact details
                    </button>
                  )}
                </div>
              </div>
              {h.status === "claimed" && mine && (
                <p className="mt-3 pt-3 border-t border-neutral-200 dark:border-neutral-800">
                  <strong>{h.name || "No name given"}</strong> · {h.contact}
                  {!!h.background?.length && <> · {h.background.join(", ").replaceAll("_", " ")}</>}
                </p>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
