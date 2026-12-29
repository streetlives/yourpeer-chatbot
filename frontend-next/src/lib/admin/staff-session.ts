// Copyright (c) 2024 Streetlives, Inc.
//
// Use of this source code is governed by an MIT-style
// license that can be found in the LICENSE file or at
// https://opensource.org/licenses/MIT.

/** Server-side only: these headers carry the admin key. */

export const ADMIN_COOKIE = "admin_session";

export function staffHeaders(token?: string): Record<string, string> {
  const key = process.env.ADMIN_API_KEY;
  return {
    ...(key && { Authorization: `Bearer ${key}` }),
    ...(token && { "X-Staff-Token": token }),
  };
}
