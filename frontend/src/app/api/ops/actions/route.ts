import { NextRequest, NextResponse } from "next/server";
import { hasValidOpsSession, isSameOriginRequest } from "@/lib/apiSecurity";
import { getServerDbPool } from "@/lib/serverDb";

const ALLOWED_STATUSES = new Set(["accepted", "dismissed", "executed"]);

export async function PATCH(request: NextRequest) {
  if (!isSameOriginRequest(request)) {
    return NextResponse.json({ error: "Cross-origin request rejected." }, { status: 403 });
  }
  if (!hasValidOpsSession(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let body: { actionId?: unknown; status?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Body must be JSON" }, { status: 400 });
  }

  const actionId = body?.actionId;
  const status = body?.status;
  if (typeof actionId !== "number" || !Number.isSafeInteger(actionId) || actionId <= 0) {
    return NextResponse.json({ error: "actionId must be a positive integer" }, { status: 400 });
  }
  if (typeof status !== "string" || !ALLOWED_STATUSES.has(status)) {
    return NextResponse.json({ error: "Invalid status" }, { status: 400 });
  }

  try {
    const result = await getServerDbPool().query(
      `
      UPDATE predicted_actions
      SET status = $2
      WHERE id = $1
      RETURNING id, status
      `,
      [actionId, status]
    );
    if (result.rowCount === 0) {
      return NextResponse.json({ error: "Action not found" }, { status: 404 });
    }
    return NextResponse.json({ ok: true, action: result.rows[0] });
  } catch (error) {
    console.error("Updating predicted action failed:", error instanceof Error ? error.message : error);
    return NextResponse.json({ error: "Failed to update action" }, { status: 500 });
  }
}
