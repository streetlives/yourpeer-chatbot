// Copyright (c) 2024 Streetlives, Inc.
//
// Use of this source code is governed by an MIT-style
// license that can be found in the LICENSE file or at
// https://opensource.org/licenses/MIT.

// Must match backend/app/privacy/retention.py. tests/unit/test_retention.py checks this.

/** Idle minutes before the chat saved in this browser is cleared. */
export const ACTIVE_CHAT_MINUTES = 30;

/** Days a request to a peer navigator is kept. Shown in the contact form. */
export const HANDOFF_DAYS = 14;
