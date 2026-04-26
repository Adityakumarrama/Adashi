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
    const skillId = String(body?.skillId || "").trim();
    const enabled = Boolean(body?.enabled);

    if (!skillId) {
      return NextResponse.json({ error: "skillId is required" }, { status: 400 });
    }

    const pool = getServerDbPool();
    const result = await pool.query(
      `
      UPDATE skill_registry
      SET enabled = $2, updated_at = NOW()
      WHERE skill_id = $1
      RETURNING skill_id, enabled
      `,
      [skillId, enabled]
    );

    if (result.rowCount === 0) {
      return NextResponse.json({ error: "Skill not found" }, { status: 404 });
    }

    return NextResponse.json({ ok: true, skill: result.rows[0] });
  } catch (error) {
    return NextResponse.json(
      {
        error: "Failed to update skill",
        details: error instanceof Error ? error.message : "unknown_error",
      },
      { status: 500 }
    );
  }
}
