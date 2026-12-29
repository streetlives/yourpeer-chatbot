// Copyright (c) 2024 Streetlives, Inc.
//
// Use of this source code is governed by an MIT-style
// license that can be found in the LICENSE file or at
// https://opensource.org/licenses/MIT.

import { NextRequest, NextResponse } from "next/server";
import { checkRateLimit, getClientIp } from "@/lib/rate-limit";
import { getBackendUrl } from "@/lib/backend-url";
import { ADMIN_COOKIE, staffHeaders } from "@/lib/admin/staff-session";

const ADMIN_API_KEY = process.env.ADMIN_API_KEY || "";
const COOKIE_MAX_AGE = 8 * 60 * 60; // matches TOKEN_SECONDS in backend staff.py
const LOCAL_DEV = {
  authenticated: true,
  authDisabled: true,
  name: "local",
  role: "admin",
  handoffs_enabled: true,
};

function unreachable() {
  return NextResponse.json({ error: "Backend unreachable" }, { status: 502 });
}

function cookieOptions() {
  const isProd = process.env.NODE_ENV === "production";
  return {
    httpOnly: true,
    secure: isProd,
    sameSite: "strict" as const,
    path: "/",
    maxAge: COOKIE_MAX_AGE,
  };
}

// ---------------------------------------------------------------------------
// GET — check auth status
// ---------------------------------------------------------------------------

export async function GET(req: NextRequest) {
  // No key configured: sign-in is off (local development)
  if (!ADMIN_API_KEY) return NextResponse.json(LOCAL_DEV);

  const token = req.cookies.get(ADMIN_COOKIE)?.value;
  if (!token) return NextResponse.json({ authenticated: false });
  try {
    const res = await fetch(`${getBackendUrl()}/admin/api/staff/me`, {
      headers: staffHeaders(token),
      cache: "no-store",
    });
    if (res.status === 401) return NextResponse.json({ authenticated: false });
    if (!res.ok) return unreachable();
    return NextResponse.json({ authenticated: true, ...(await res.json()) });
  } catch {
    return unreachable();
  }
}

// ---------------------------------------------------------------------------
// Login attempt rate limits — 5 failed attempts per IP per 15 minutes.
// Only failed attempts are counted (successful logins don't consume quota).
// ---------------------------------------------------------------------------

const LOGIN_LIMITS: [number, number][] = [
  [900, 5], // 5 attempts per 15 minutes per IP
];

// ---------------------------------------------------------------------------
// POST — login
// ---------------------------------------------------------------------------

export async function POST(req: NextRequest) {
  if (!ADMIN_API_KEY) return NextResponse.json(LOCAL_DEV);

  let credentials: { username: string; password: string };
  try {
    const body = await req.json();
    credentials = { username: String(body.username || ""), password: String(body.password || "") };
  } catch {
    return NextResponse.json({ authenticated: false, error: "Invalid request" }, { status: 400 });
  }

  let res: Response;
  try {
    res = await fetch(`${getBackendUrl()}/admin/api/staff/login`, {
      method: "POST",
      headers: { ...staffHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify(credentials),
    });
  } catch {
    return unreachable();
  }

  if (res.status === 401 || res.status === 422) {
    // Only failures count, so staff can still sign in while someone else is guessing.
    const limit = checkRateLimit(`admin-login:${getClientIp(req.headers)}`, LOGIN_LIMITS);
    if (!limit.allowed) {
      return NextResponse.json(
        { authenticated: false, error: "Too many login attempts. Try again later." },
        { status: 429, headers: { "Retry-After": String(limit.retryAfter) } },
      );
    }
    return NextResponse.json(
      { authenticated: false, error: "Wrong name or password" },
      { status: 401 },
    );
  }
  if (!res.ok) return unreachable();

  const { token, ...who } = await res.json();
  const response = NextResponse.json({ authenticated: true, ...who });
  response.cookies.set(ADMIN_COOKIE, token, cookieOptions());
  return response;
}

// ---------------------------------------------------------------------------
// DELETE — logout
// ---------------------------------------------------------------------------

export async function DELETE() {
  const response = NextResponse.json({ authenticated: false });
  response.cookies.set(ADMIN_COOKIE, "", { ...cookieOptions(), maxAge: 0 });
  return response;
}
