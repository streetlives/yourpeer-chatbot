// Copyright (c) 2024 Streetlives, Inc.
//
// Use of this source code is governed by an MIT-style
// license that can be found in the LICENSE file or at
// https://opensource.org/licenses/MIT.

import { NextRequest, NextResponse } from "next/server";
import { checkRateLimit, getClientIp, rateLimitResponse } from "@/lib/rate-limit";
import { getBackendUrl } from "@/lib/backend-url";

const HANDOFF_IP_LIMITS: [number, number][] = [
  [60, 10],
  [3600, 60],
];

export async function POST(req: NextRequest) {
  const clientIp = getClientIp(req.headers);
  const limit = checkRateLimit(`handoff:${clientIp}`, HANDOFF_IP_LIMITS);
  if (!limit.allowed) return rateLimitResponse(limit.retryAfter);

  const backendUrl = getBackendUrl();
  try {
    const res = await fetch(`${backendUrl}/chat/handoff`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(clientIp && { "X-Forwarded-For": clientIp }),
      },
      body: await req.text(),
    });
    return NextResponse.json(await res.json(), { status: res.status });
  } catch {
    // The person is waiting to be contacted, so a lost request must be visible.
    return NextResponse.json({ detail: "Not sent" }, { status: 502 });
  }
}
