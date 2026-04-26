import { NextResponse } from "next/server";
import { getServerDbPool } from "@/lib/serverDb";
import { hasValidOpsSession, isSameOriginRequest } from "@/lib/apiSecurity";
import { NextRequest } from "next/server";

export async function PATCH(request: NextRequest) {
  if (!isSameOriginRequest(request)) {
    return NextResponse.json({ error: "Cross-origin request rejected." }, { status: 403 });
  }

  if (!hasValidOpsSession(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  try {
    const body = await request.json();
    const actionId = Number(body?.actionId);
    const status = String(body?.status || "").toLowerCase();

    if (!Number.isFinite(actionId)) {
      return NextResponse.json({ error: "actionId must be a number" }, { status: 400 });
    }

    if (!["accepted", "dismissed", "executed"].includes(status)) {
      return NextResponse.json({ error: "Invalid status" }, { status: 400 });
    }

    const pool = getServerDbPool();
    const result = await pool.query(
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
    return NextResponse.json(
      {
        error: "Failed to update action",
        details: error instanceof Error ? error.message : "unknown_error",
      },
      { status: 500 }
    );
  }
}
