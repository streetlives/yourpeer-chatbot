// Copyright (c) 2024 Streetlives, Inc.
//
// Use of this source code is governed by an MIT-style
// license that can be found in the LICENSE file or at
// https://opensource.org/licenses/MIT.

import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { ChatMessage, QuickReply } from "./types";
import { clearQueue } from "./send-queue";
import { clearPending, markResetEpoch } from "./pending-responses";
import { clearCachedResults } from "./offline-cache";
import { ACTIVE_CHAT_MINUTES } from "@/lib/retention";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

interface ChatStore {
  sessionId: string | null;
  messages: ChatMessage[];
  lastActiveAt: number;
  isLoading: boolean;
  error: string | null;
  /**
   * Snapshot of the last bot message with service cards, saved
   * immediately before resetChat wipes the conversation (TTL expiry
   * or user-triggered reset). When present, the welcome UI offers a
   * "See your earlier results" link. Cleared after the user taps
   * the link (or starts typing something new that explicitly
   * supersedes the old context).
   */
  lastResultsBeforeReset: ChatMessage | null;

  setSessionId: (id: string | null) => void;
  addMessage: (msg: ChatMessage) => void;
  /**
   * Shallow-merge patch into an existing message by id. Silently
   * no-ops if the id isn't found (e.g. the message was removed by the
   * user cancelling). Used to transition message.status through its
   * lifecycle: pending → sending → sent / failed / cancelled.
   */
  updateMessage: (id: string, patch: Partial<ChatMessage>) => void;
  removeMessage: (id: string) => void;
  setLoading: (v: boolean) => void;
  setError: (msg: string | null) => void;
  markQuickRepliesUsed: () => void;
  resetChat: () => void;
  /**
   * Bring the lastResultsBeforeReset snapshot back into the chat
   * stream as a fresh bot message with a clarifying prefix. Clears
   * the snapshot so the link disappears once used. No-op when the
   * snapshot is empty.
   */
  restoreEarlierResults: () => void;
  /**
   * Discard the lastResultsBeforeReset snapshot without restoring it.
   * Called when the user takes an action that makes the old results
   * clearly irrelevant (e.g. searches for something else).
   */
  dismissEarlierResults: () => void;
}

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

/** Expire localStorage when the backend session expires. */
const SESSION_TTL_MS = ACTIVE_CHAT_MINUTES * 60 * 1000;

const WELCOME_MESSAGE =
  "Hi, welcome to YourPeer. I can help you find services like food, shelter, showers, and more in your area. You don't need to give your name. Streetlives staff may review chats to improve this service, so please share only what you need to. You can stop or start over anytime.\n\nWhat are you looking for today?";

const INITIAL_QUICK_REPLIES: QuickReply[] = [
  { label: "🍽️ Food", value: "I need food" },
  { label: "🏠 Shelter", value: "I need shelter" },
  { label: "🚿 Showers", value: "I need a shower" },
  { label: "👕 Clothing", value: "I need clothing" },
  { label: "🏥 Health Care", value: "I need health care" },
  { label: "💼 Jobs", value: "I need help finding a job" },
  { label: "⚖️ Legal Help", value: "I need legal help" },
  { label: "🧠 Mental Health", value: "I need mental health support" },
  // "📋 Other" intentionally removed — its destination wasn't clear
  // from the label, so users avoided it. Free-text entry already
  // handles "other" needs naturally.
];

// ---------------------------------------------------------------------------
// Restored-results message shape
// ---------------------------------------------------------------------------
// The pure helper that constructs the restored message (and the two
// constants it uses) lives in `./restored-message` so it can be
// verified in isolation by `scripts/verify/restore-earlier-results.mjs`
// without the verify script having to pull in zustand and the
// service-worker plumbing this file imports.

import {
  buildRestoredResultsMessage,
  RESTORED_RESULTS_PREFIX,
  RESTORED_RESULTS_QUICK_REPLIES,
} from "./restored-message";
// Re-export so external callers can keep importing from store.ts
// (the public surface of the chat state module). The store action
// below uses the imported binding directly.
export {
  buildRestoredResultsMessage,
  RESTORED_RESULTS_PREFIX,
  RESTORED_RESULTS_QUICK_REPLIES,
};

// ---------------------------------------------------------------------------
// Message IDs — monotonic counter that survives rehydration
// ---------------------------------------------------------------------------

let msgCounter = 0;

export function nextMsgId(): string {
  return `msg-${++msgCounter}-${Date.now()}`;
}

/**
 * After rehydrating from localStorage, bump the counter past any existing
 * message IDs so new messages don't collide.
 */
function syncMsgCounter(messages: ChatMessage[]): void {
  for (const m of messages) {
    const match = m.id.match(/^msg-(\d+)-/);
    if (match) {
      const n = parseInt(match[1], 10);
      if (n > msgCounter) msgCounter = n;
    }
  }
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function makeWelcomeMessage(): ChatMessage {
  return {
    id: nextMsgId(),
    role: "bot",
    text: WELCOME_MESSAGE,
    quick_replies: INITIAL_QUICK_REPLIES,
  };
}

// Persist-boundary PII redaction lives in chat-message-redaction.ts
// so the helpers can be unit-tested without the store's full
// dependency graph. Imported for use in partialize/migrate, and
// re-exported here for any external consumers that previously
// imported them from this module.
import {
  redactMessage,
  redactStoredMessage,
} from "./chat-message-redaction";
export { redactMessage, redactStoredMessage };

// ---------------------------------------------------------------------------
// Store
// ---------------------------------------------------------------------------

export const useChatStore = create<ChatStore>()(
  persist(
    (set, get) => ({
      sessionId: null,
      messages: [makeWelcomeMessage()],
      lastActiveAt: Date.now(),
      isLoading: false,
      error: null,
      lastResultsBeforeReset: null,

      setSessionId: (id) => set({ sessionId: id }),

      addMessage: (msg) =>
        set((state) => ({
          messages: [...state.messages, msg],
          lastActiveAt: Date.now(),
        })),

      updateMessage: (id, patch) =>
        set((state) => ({
          messages: state.messages.map((m) => {
            if (m.id !== id) return m;
            // Terminal-state guard: once a message is "cancelled"
            // (the user explicitly pulled it back), do NOT let any
            // subsequent patch change its status. This closes a
            // narrow race window in the queue flush loop where a
            // cancellation could happen between a cancel-check and
            // a status write. The caller can still patch non-status
            // fields, but we drop any status change in the patch.
            if (m.status === "cancelled" && "status" in patch) {
              const { status: _dropped, ...safePatch } = patch;
              void _dropped;
              return { ...m, ...safePatch };
            }
            return { ...m, ...patch };
          }),
        })),

      removeMessage: (id) =>
        set((state) => ({
          messages: state.messages.filter((m) => m.id !== id),
        })),

      setLoading: (v) => set(v ? { isLoading: true, error: null } : { isLoading: false }),

      setError: (msg) => set({ error: msg }),

      markQuickRepliesUsed: () =>
        set((state) => ({
          messages: state.messages.map((m) =>
            m.quick_replies ? { ...m, quick_replies: undefined } : m,
          ),
        })),

      resetChat: () => {
        // Before wiping, snapshot the most recent bot message that
        // showed service results. If the user was mid-search when the
        // session expired, this is the context they likely still care
        // about — losing it silently is a common UX failure mode.
        const prevState = get();
        const lastResults = [...prevState.messages]
          .reverse()
          .find((m) => m.role === "bot" && m.services && m.services.length > 0) || null;

        set({
          sessionId: null,
          messages: [makeWelcomeMessage()],
          lastActiveAt: Date.now(),
          isLoading: false,
          error: null,
          lastResultsBeforeReset: lastResults,
        });
        // Also clear offline state — otherwise queued messages from
        // a prior session will flush against the (now-reset) session
        // and show up as bot responses with no corresponding user
        // messages in the chat. Fire-and-forget — failures here don't
        // block the reset.
        //
        // Order matters: stamp the reset epoch FIRST so that any SW
        // drain finishing concurrently writes its response with a
        // receivedAt that's already past the epoch boundary (and thus
        // gets filtered out on next reconcile). clearPending then
        // drops everything that's already in the store at this moment.
        // Without the epoch stamp, a SW write landing in the gap
        // between clearPending() and next mount would slip through —
        // see pending-responses.ts::reconcilePending.
        //
        // clearPending drops any SW-delivered responses that came in
        // before reset: those responses are for the pre-reset session
        // and would be injected as orphaned bot messages otherwise.
        void markResetEpoch();
        void clearQueue();
        void clearPending();
        void clearCachedResults();
      },

      restoreEarlierResults: () => {
        const snapshot = get().lastResultsBeforeReset;
        if (!snapshot) return;
        // Single restored bot message — pairing the saved cards with
        // an orienting prefix and a fresh-conversation QR set. The
        // override rules are documented on `buildRestoredResultsMessage`
        // above; tests live in `scripts/verify/restore-earlier-results.mjs`.
        //
        // Earlier versions of this function emitted two messages — a
        // separate prefix bubble plus the restored snapshot — so the
        // user saw "Here are the services you were looking at before:"
        // followed by an awkward second bot bubble carrying the stale
        // "I found 6 option(s) for you:" text above the cards, with
        // no quick replies. The merge to a single message removes
        // that duplicate framing and gives the user actionable next
        // steps.
        const restored = buildRestoredResultsMessage(snapshot, nextMsgId());
        set((state) => ({
          messages: [...state.messages, restored],
          lastResultsBeforeReset: null,
          lastActiveAt: Date.now(),
        }));
      },

      dismissEarlierResults: () => set({ lastResultsBeforeReset: null }),
    }),
    {
      name: "yourpeer-chat",

      // Schema version — increment when the persisted shape changes.
      // The migrate function handles upgrading old data so users don't
      // lose their conversation or hit runtime errors after a deploy.
      // v2: added lastResultsBeforeReset (null-default is safe on legacy reads).
      // v3: introduced PII redaction at the persist boundary. v2 stores
      //     may contain unredacted PII in user messages; on first load
      //     after upgrade, migrate() runs the redactor over each
      //     message so existing data is brought up to current privacy
      //     posture before it's ever rehydrated into React state.
      version: 3,
      migrate: (persisted, version: number) => {
        const p = persisted as Record<string, unknown> | null | undefined;
        if (!p) return p;
        if (version < 1) {
          // v0 → v1: no structural changes, just establishing the baseline.
        }
        if (version < 2) {
          // v1 → v2: introduce lastResultsBeforeReset. Missing field
          // defaults to null — legacy users lose no data, they just
          // don't get a "your earlier results" link on first rehydrate
          // after upgrade. Acceptable: the feature is only meaningful
          // after a reset anyway.
          p.lastResultsBeforeReset = null;
        }
        if (version < 3) {
          // v2 → v3: redact PII from any pre-existing persisted
          // messages. Without this step, a user who upgrades to v3
          // would carry forward unredacted PII from their previous
          // session in localStorage — defeating the purpose of the
          // redaction. The migration is one-time per user; subsequent
          // writes go through partialize and are redacted at the
          // boundary.
          //
          // Mirrors the partialize-time logic exactly so post-upgrade
          // and post-migration state are byte-equivalent.
          if (Array.isArray(p.messages)) {
            p.messages = (p.messages as Array<Record<string, unknown>>).map(
              redactStoredMessage,
            );
          }
          if (p.lastResultsBeforeReset && typeof p.lastResultsBeforeReset === "object") {
            p.lastResultsBeforeReset = redactStoredMessage(
              p.lastResultsBeforeReset as Record<string, unknown>,
            );
          }
        }
        return p;
      },

      // Only persist conversation state — not transient UI flags.
      // Transient messages (e.g. "Getting your location…") are stripped
      // so they don't survive page refreshes.
      //
      // PII redaction at the persist boundary: every message written to
      // localStorage runs through the same redactor that the offline
      // queue uses (lib/chat/pii-redactor.ts). User-typed text and
      // retryMessage strings get scrubbed of phone numbers, SSNs,
      // addresses, names-on-introduction, etc.
      //
      // Why redact here and not at the source (handleSend, etc.):
      // localStorage is the durable storage layer. There are multiple
      // code paths that can put text into the messages array — direct
      // sends, retries, error-message construction with retryMessage,
      // queue flushes. Redacting at the partialize chokepoint
      // guarantees that no path can leak unredacted text to disk,
      // regardless of how it got into the in-memory store. This is
      // the same defense-in-depth pattern that the offline queue
      // uses (which also redacts on enqueue rather than at every
      // possible call site).
      //
      // Trade-off accepted: the user types "my number is 555-1234"
      // and sees that exact text in the chat WHILE THE TAB IS OPEN
      // (it lives in volatile React state). On refresh or rehydrate
      // they will see "my number is [PHONE]" — what's persisted is
      // what comes back. This is honest and visible: the user
      // observes the redaction happen on rehydrate, which makes the
      // privacy posture obvious rather than hidden. The alternative
      // (keeping originals in volatile state and only ever showing
      // the user their own typed text) is worse for privacy because
      // anyone with DevTools access could see a mismatch between
      // displayed and stored text and might wonder what else the app
      // is hiding.
      //
      // The bot's response messages don't need redaction: server-side
      // logging already operates on redacted user input
      // (backend/app/services/chatbot/logging.py uses
      // user_message_redacted), so the bot does not echo user PII
      // back. Bot text passes through unmodified.
      partialize: (state) => ({
        sessionId: state.sessionId,
        messages: state.messages
          .filter((m) => !m.transient)
          .map((m) => redactMessage(m)),
        lastActiveAt: state.lastActiveAt,
        lastResultsBeforeReset: state.lastResultsBeforeReset
          ? redactMessage(state.lastResultsBeforeReset)
          : null,
      }),

      onRehydrateStorage: () => (state) => {
        if (state) {
          // If the session has expired, reset to the welcome screen.
          const elapsed = Date.now() - (state.lastActiveAt || 0);
          if (elapsed > SESSION_TTL_MS) {
            // Defer the reset so it doesn't interfere with rehydration.
            // queueMicrotask runs after the current tick's synchronous
            // work (so rehydrate can finish) but before any I/O —
            // faster and more predictable than setTimeout(0).
            //
            // Guard against double-fire: onRehydrateStorage can be
            // invoked twice in a row (Next.js fast refresh, Suspense
            // retries). Re-check staleness inside the microtask —
            // if an earlier reset already ran, `lastActiveAt` is now
            // fresh and we bail out.
            queueMicrotask(() => {
              const current = useChatStore.getState();
              if (Date.now() - (current.lastActiveAt || 0) > SESSION_TTL_MS) {
                current.resetChat();
              }
            });
          } else {
            // Sync the message counter so new IDs don't collide.
            syncMsgCounter(state.messages);
          }
        }
      },
    },
  ),
);
