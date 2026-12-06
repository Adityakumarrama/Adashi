import { createHmac, randomBytes, timingSafeEqual } from "crypto";
import type { NextRequest } from "next/server";

const OPS_SESSION_COOKIE = "adashi_ops_session";
const OPS_SESSION_TTL_SECONDS = 60 * 60;

interface OpsSessionPayload {
  iat: number;
  exp: number;
  nonce: string;
}

// A dedicated secret is preferred. Without one, a key is derived from the
// LiveKit secret so a cookie signature can never double as a LiveKit token
// signature. A dedicated secret that is set but too short fails closed.
function getSigningKey(): Buffer | null {
  const dedicated = process.env.ADASHI_OPS_SESSION_SECRET;
  if (dedicated) {
    return dedicated.length >= 32 ? Buffer.from(dedicated, "utf8") : null;
  }
  const livekitSecret = process.env.LIVEKIT_API_SECRET;
  if (livekitSecret && livekitSecret.length >= 16) {
    return createHmac("sha256", livekitSecret).update("adashi-ops-session-v1").digest();
  }
  return null;
}

function sign(encodedPayload: string, key: Buffer): string {
  return createHmac("sha256", key).update(encodedPayload).digest("base64url");
}

export function createOpsSessionToken(nowSeconds = Math.floor(Date.now() / 1000)): string | null {
  const key = getSigningKey();
  if (!key) return null;

  const payload: OpsSessionPayload = {
    iat: nowSeconds,
    exp: nowSeconds + OPS_SESSION_TTL_SECONDS,
    nonce: randomBytes(12).toString("base64url"),
  };
  const encodedPayload = Buffer.from(JSON.stringify(payload), "utf8").toString("base64url");
  return `${encodedPayload}.${sign(encodedPayload, key)}`;
}

export function verifyOpsSessionToken(token: string | undefined): boolean {
  const key = getSigningKey();
  if (!key || !token) return false;

  const [encodedPayload, providedSig, ...rest] = token.split(".");
  if (!encodedPayload || !providedSig || rest.length) return false;

  const expected = Buffer.from(sign(encodedPayload, key), "utf8");
  const provided = Buffer.from(providedSig, "utf8");
  if (expected.length !== provided.length || !timingSafeEqual(expected, provided)) return false;

  try {
    const parsed = JSON.parse(Buffer.from(encodedPayload, "base64url").toString("utf8")) as OpsSessionPayload;
    return Number.isFinite(parsed.exp) && parsed.exp > Math.floor(Date.now() / 1000);
  } catch {
    return false;
  }
}

export function attachOpsSessionCookie(headers: Headers, token: string): void {
  const cookie = [
    `${OPS_SESSION_COOKIE}=${token}`,
    `Max-Age=${OPS_SESSION_TTL_SECONDS}`,
    "Path=/api/ops",
    "HttpOnly",
    "SameSite=Strict",
    process.env.NODE_ENV === "production" ? "Secure" : "",
  ]
    .filter(Boolean)
    .join("; ");
  headers.append("Set-Cookie", cookie);
}

export function hasValidOpsSession(request: NextRequest): boolean {
  return verifyOpsSessionToken(request.cookies.get(OPS_SESSION_COOKIE)?.value);
}

/** Rejects requests a browser marks as coming from another site. */
export function isSameOriginRequest(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");
  if (origin && host) {
    try {
      if (new URL(origin).host !== host) return false;
    } catch {
      return false;
    }
  }

  const fetchSite = request.headers.get("sec-fetch-site");
  return !fetchSite || ["same-origin", "same-site", "none"].includes(fetchSite);
}
