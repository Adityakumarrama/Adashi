import {
  AccessToken,
  AccessTokenOptions,
  VideoGrant,
} from "livekit-server-sdk";
import { NextRequest, NextResponse } from "next/server";
import { attachOpsSessionCookie, createOpsSessionToken } from "@/lib/apiSecurity";

// This endpoint generates a LiveKit access token for the frontend to connect
// to our Adashi agent's room.

const API_KEY = process.env.LIVEKIT_API_KEY;
const API_SECRET = process.env.LIVEKIT_API_SECRET;
const LIVEKIT_URL = process.env.NEXT_PUBLIC_LIVEKIT_URL;

const RATE_WINDOW_MS = 60_000;
const MAX_REQUESTS_PER_WINDOW = 20;
const requestTracker = new Map<string, { count: number; windowStart: number }>();

function getClientKey(request: NextRequest): string {
  const xff = request.headers.get("x-forwarded-for");
  if (xff) {
    return xff.split(",")[0]?.trim() || "unknown";
  }
  return request.headers.get("x-real-ip") || "unknown";
}

function isRateLimited(clientKey: string): boolean {
  const now = Date.now();
  const existing = requestTracker.get(clientKey);

  if (!existing || now - existing.windowStart > RATE_WINDOW_MS) {
    requestTracker.set(clientKey, { count: 1, windowStart: now });
    return false;
  }

  existing.count += 1;
  requestTracker.set(clientKey, existing);
  return existing.count > MAX_REQUESTS_PER_WINDOW;
}

function buildRoomName(): string {
  const ts = Date.now().toString(36);
  const rand = Math.random().toString(36).slice(2, 8);
  return `adashi-${ts}-${rand}`;
}

export async function GET(request: NextRequest) {
  try {
    // Validate server-side environment variables
    if (!API_KEY || !API_SECRET || !LIVEKIT_URL) {
      return NextResponse.json(
        { error: "LiveKit credentials not configured. Check .env.local" },
        { status: 500 }
      );
    }

    const clientKey = getClientKey(request);
    if (isRateLimited(clientKey)) {
      return NextResponse.json(
        { error: "Too many token requests. Please retry shortly." },
        { status: 429 }
      );
    }

    const origin = request.headers.get("origin");
    const host = request.headers.get("host");
    if (origin && host) {
      const originHost = new URL(origin).host;
      if (originHost !== host) {
        return NextResponse.json(
          { error: "Cross-origin token request rejected." },
          { status: 403 }
        );
      }
    }

    const fetchSite = request.headers.get("sec-fetch-site");
    if (fetchSite && !["same-origin", "same-site", "none"].includes(fetchSite)) {
      return NextResponse.json(
        { error: "Cross-site token request rejected." },
        { status: 403 }
      );
    }

    const fetchMode = request.headers.get("sec-fetch-mode");
    if (fetchMode && !["cors", "same-origin"].includes(fetchMode)) {
      return NextResponse.json(
        { error: "Invalid token request mode." },
        { status: 403 }
      );
    }

    // Create a unique identity for this user session
    const participantIdentity = `adashi-user-${Date.now()}`;
    const participantName = "Boss"; // Adashi calls the user "Boss" 🔱
    const roomName = buildRoomName();

    // Create an access token
    const tokenOptions: AccessTokenOptions = {
      identity: participantIdentity,
      name: participantName,
      ttl: "5m",
    };

    const at = new AccessToken(API_KEY, API_SECRET, tokenOptions);

    // Grant permissions for audio, video, screen share
    const grant: VideoGrant = {
      room: roomName,
      roomJoin: true,
      canPublish: true,
      canPublishData: true,
      canSubscribe: true,
      canUpdateOwnMetadata: true,
    };

    at.addGrant(grant);

    const token = await at.toJwt();

    const response = NextResponse.json({
      serverUrl: LIVEKIT_URL,
      participantToken: token,
      participantName,
      roomName,
    });

    const opsSessionToken = createOpsSessionToken();
    if (opsSessionToken) {
      attachOpsSessionCookie(response.headers, opsSessionToken);
    }

    return response;
  } catch (error) {
    console.error("Error generating token:", error);
    return NextResponse.json(
      { error: "Failed to generate connection token" },
      { status: 500 }
    );
  }
}
