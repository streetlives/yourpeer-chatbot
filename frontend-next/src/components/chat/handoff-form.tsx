// Copyright (c) 2024 Streetlives, Inc.
//
// Use of this source code is governed by an MIT-style
// license that can be found in the LICENSE file or at
// https://opensource.org/licenses/MIT.

"use client";

import { useState } from "react";
import { requestHandoff } from "@/lib/chat/api";
import { useChatStore } from "@/lib/chat/store";
import { HANDOFF_DAYS } from "@/lib/retention";

const INPUT =
  "w-full px-3 py-2 rounded-lg text-base border border-neutral-300 bg-white text-neutral-900 " +
  "focus:outline-none focus:ring-2 focus:ring-amber-400 " +
  "dark:border-neutral-600 dark:bg-neutral-800 dark:text-neutral-100";

/** Contact details go straight to the navigator queue, never into the chat or the AI. */
export function HandoffForm() {
  const [name, setName] = useState("");
  const [contact, setContact] = useState("");
  const [shareBackground, setShareBackground] = useState(false);
  const [state, setState] = useState<"editing" | "sending" | "sent" | "failed">("editing");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const sessionId = useChatStore.getState().sessionId;
    if (!sessionId) return setState("failed");
    setState("sending");
    try {
      await requestHandoff({
        session_id: sessionId,
        consent: true,
        contact,
        name,
        share_background: shareBackground,
      });
      setName("");
      setContact("");
      setState("sent");
    } catch {
      setState("failed");
    }
  }

  const box =
    "self-start w-full max-w-[82%] p-4 rounded-2xl border border-neutral-200 dark:border-neutral-700 text-sm " +
    "text-neutral-800 dark:text-neutral-200";

  if (state === "sent") {
    return (
      <p role="status" className={box}>
        Sent. A peer navigator will contact you as soon as they can.
      </p>
    );
  }

  return (
    <form onSubmit={submit} className={`${box} flex flex-col gap-3`}>
      <label className="flex flex-col gap-1">
        Phone or email
        <input
          className={INPUT}
          value={contact}
          onChange={(e) => setContact(e.target.value)}
          required
          minLength={5}
          maxLength={120}
          autoComplete="off"
        />
      </label>
      <label className="flex flex-col gap-1">
        Name (optional)
        <input
          className={INPUT}
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={80}
          autoComplete="off"
        />
      </label>
      <label className="flex items-start gap-2">
        <input
          type="checkbox"
          className="mt-1"
          checked={shareBackground}
          onChange={(e) => setShareBackground(e.target.checked)}
        />
        Also share background I mentioned, such as being LGBTQ+, a veteran or disabled
      </label>
      <p className="text-neutral-600 dark:text-neutral-400">
        If you send this, a navigator will see what you need, your area, and your age and gender if
        you gave them. Only the navigator who helps you sees your contact details. The request is
        deleted after {HANDOFF_DAYS} days.
      </p>
      {state === "failed" && (
        <p role="alert" className="text-red-700 dark:text-red-400">
          That didn&apos;t send. Please try again, or call 311 for help now.
        </p>
      )}
      <button
        type="submit"
        disabled={state === "sending"}
        className="self-start px-4 py-2 rounded-lg font-medium bg-amber-300 text-neutral-900 hover:bg-amber-400 disabled:opacity-50"
      >
        {state === "sending" ? "Sending…" : "Share and ask for contact"}
      </button>
    </form>
  );
}
