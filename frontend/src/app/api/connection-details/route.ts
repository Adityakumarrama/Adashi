import { randomUUID } from "crypto";
import { AccessToken, type VideoGrant } from "livekit-server-sdk";
import { NextRequest, NextResponse } from "next/server";
import { attachOpsSessionCookie, createOpsSessionToken, isSameOriginRequest } from "@/lib/apiSecurity";

// Issues a short-lived LiveKit token for a fresh room the agent will join.
// Whoever holds this token can talk to an agent that controls the desktop,
// so the UI is bound to 127.0.0.1 and this route refuses cross-site callers.

const API_KEY = process.env.LIVEKIT_API_KEY;
const API_SECRET = process.env.LIVEKIT_API_SECRET;
// NEXT_PUBLIC_* is inlined at build time; LIVEKIT_URL is read at runtime.
const LIVEKIT_URL = process.env.LIVEKIT_URL || process.env.NEXT_PUBLIC_LIVEKIT_URL;
const PARTICIPANT_NAME = "Boss";

const RATE_WINDOW_MS = 60_000;
const MAX_REQUESTS_PER_WINDOW = 20;
const MAX_TRACKED_CLIENTS = 1_000;
const requestTracker = new Map<string, { count: number; windowStart: number }>();

// NOTE: in-process limiter keyed on X-Forwarded-For, which a client can
// set itself when no proxy overwrites it. Enough for a loopback-bound UI;
// put a real proxy or platform rate limit in front before exposing it.
function getClientKey(request: NextRequest): string {
  const xff = request.headers.get("x-forwarded-for");
  return xff?.split(",")[0]?.trim() || request.headers.get("x-real-ip") || "unknown";
}

function isRateLimited(clientKey: string, now = Date.now()): boolean {
  if (requestTracker.size > MAX_TRACKED_CLIENTS) {
    // Stops a stream of made-up keys from growing the map without bound.
    for (const [key, entry] of requestTracker) {
      if (now - entry.windowStart > RATE_WINDOW_MS) requestTracker.delete(key);
    }
  }

  const entry = requestTracker.get(clientKey);
  if (!entry || now - entry.windowStart > RATE_WINDOW_MS) {
    requestTracker.set(clientKey, { count: 1, windowStart: now });
    return false;
  }
  entry.count += 1;
  return entry.count > MAX_REQUESTS_PER_WINDOW;
}

export async function GET(request: NextRequest) {
  if (!API_KEY || !API_SECRET || !LIVEKIT_URL) {
    return NextResponse.json({ error: "LiveKit is not configured on the server." }, { status: 500 });
  }

  if (isRateLimited(getClientKey(request))) {
    return NextResponse.json({ error: "Too many token requests. Please retry shortly." }, { status: 429 });
  }

  if (!isSameOriginRequest(request)) {
    return NextResponse.json({ error: "Cross-origin token request rejected." }, { status: 403 });
  }

  // fetch() sends "cors" or "same-origin"; a top-level navigation or <img>
  // pointed at this URL sends something else.
  const fetchMode = request.headers.get("sec-fetch-mode");
  if (fetchMode && !["cors", "same-origin"].includes(fetchMode)) {
    return NextResponse.json({ error: "Invalid token request mode." }, { status: 403 });
  }

  try {
    const roomName = `adashi-${randomUUID()}`;
    const at = new AccessToken(API_KEY, API_SECRET, {
      identity: `user-${randomUUID()}`,
      name: PARTICIPANT_NAME,
      ttl: "5m",
    });

    // One room only, and nothing beyond talking, sharing and typed messages.
    const grant: VideoGrant = {
      room: roomName,
      roomJoin: true,
      canPublish: true,
      canPublishData: true,
      canSubscribe: true,
    };
    at.addGrant(grant);

    const response = NextResponse.json({
      serverUrl: LIVEKIT_URL,
      participantToken: await at.toJwt(),
      participantName: PARTICIPANT_NAME,
      roomName,
    });
    response.headers.set("Cache-Control", "no-store");

    const opsSessionToken = createOpsSessionToken();
    if (opsSessionToken) {
      attachOpsSessionCookie(response.headers, opsSessionToken);
    }
    return response;
  } catch (error) {
    console.error("Token generation failed:", error instanceof Error ? error.message : error);
    return NextResponse.json({ error: "Failed to generate connection token" }, { status: 500 });
  }
}
