import { createHmac, timingSafeEqual } from "crypto";
import type { NextRequest } from "next/server";

const OPS_SESSION_COOKIE = "adashi_ops_session";
const OPS_SESSION_TTL_SECONDS = 60 * 60;

interface OpsSessionPayload {
  iat: number;
  exp: number;
  nonce: string;
}

function getSecuritySecret(): string | null {
  const secret = process.env.ADASHI_OPS_SESSION_SECRET || process.env.LIVEKIT_API_SECRET;
  return secret && secret.length >= 16 ? secret : null;
}

function toBase64Url(value: string): string {
  return Buffer.from(value, "utf8").toString("base64url");
}

function fromBase64Url(value: string): string {
  return Buffer.from(value, "base64url").toString("utf8");
}

function signTokenPayload(encodedPayload: string, secret: string): string {
  return createHmac("sha256", secret).update(encodedPayload).digest("base64url");
}

export function createOpsSessionToken(nowSeconds = Math.floor(Date.now() / 1000)): string | null {
  const secret = getSecuritySecret();
  if (!secret) return null;

  const payload: OpsSessionPayload = {
    iat: nowSeconds,
    exp: nowSeconds + OPS_SESSION_TTL_SECONDS,
    nonce: Math.random().toString(36).slice(2, 14),
  };

  const encodedPayload = toBase64Url(JSON.stringify(payload));
  const signature = signTokenPayload(encodedPayload, secret);
  return `${encodedPayload}.${signature}`;
}

export function verifyOpsSessionToken(token: string | undefined): boolean {
  const secret = getSecuritySecret();
  if (!secret || !token) return false;

  const parts = token.split(".");
  if (parts.length !== 2) return false;

  const [encodedPayload, providedSig] = parts;
  if (!encodedPayload || !providedSig) return false;

  const expectedSig = signTokenPayload(encodedPayload, secret);
  const expectedBuf = Buffer.from(expectedSig, "utf8");
  const providedBuf = Buffer.from(providedSig, "utf8");
  if (expectedBuf.length !== providedBuf.length) return false;
  if (!timingSafeEqual(expectedBuf, providedBuf)) return false;

  try {
    const parsed = JSON.parse(fromBase64Url(encodedPayload)) as OpsSessionPayload;
    const nowSeconds = Math.floor(Date.now() / 1000);
    return Number.isFinite(parsed.exp) && parsed.exp > nowSeconds;
  } catch {
    return false;
  }
}

export function attachOpsSessionCookie(headers: Headers, token: string): void {
  const secure = process.env.NODE_ENV === "production";
  const cookie = [
    `${OPS_SESSION_COOKIE}=${token}`,
    `Max-Age=${OPS_SESSION_TTL_SECONDS}`,
    "Path=/api/ops",
    "HttpOnly",
    "SameSite=Strict",
    secure ? "Secure" : "",
  ]
    .filter(Boolean)
    .join("; ");

  headers.append("Set-Cookie", cookie);
}

export function hasValidOpsSession(request: NextRequest): boolean {
  const token = request.cookies.get(OPS_SESSION_COOKIE)?.value;
  return verifyOpsSessionToken(token);
}

export function isSameOriginRequest(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");

  if (origin && host) {
    try {
      const originHost = new URL(origin).host;
      if (originHost !== host) {
        return false;
      }
    } catch {
      return false;
    }
  }

  const fetchSite = request.headers.get("sec-fetch-site");
  if (fetchSite && !["same-origin", "same-site", "none"].includes(fetchSite)) {
    return false;
  }

  return true;
}
