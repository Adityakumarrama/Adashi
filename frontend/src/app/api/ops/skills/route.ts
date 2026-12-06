import { NextRequest, NextResponse } from "next/server";
import { hasValidOpsSession, isSameOriginRequest } from "@/lib/apiSecurity";
import { getServerDbPool } from "@/lib/serverDb";

const SKILL_ID_PATTERN = /^[a-z0-9][a-z0-9._-]{0,63}$/;

export async function PATCH(request: NextRequest) {
  if (!isSameOriginRequest(request)) {
    return NextResponse.json({ error: "Cross-origin request rejected." }, { status: 403 });
  }
  if (!hasValidOpsSession(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let body: { skillId?: unknown; enabled?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Body must be JSON" }, { status: 400 });
  }

  const skillId = body?.skillId;
  const enabled = body?.enabled;
  if (typeof skillId !== "string" || !SKILL_ID_PATTERN.test(skillId)) {
    return NextResponse.json({ error: "Invalid skillId" }, { status: 400 });
  }
  // A strict boolean: "false" as a string must not switch a skill on.
  if (typeof enabled !== "boolean") {
    return NextResponse.json({ error: "enabled must be true or false" }, { status: 400 });
  }

  try {
    const result = await getServerDbPool().query(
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
    console.error("Updating skill failed:", error instanceof Error ? error.message : error);
    return NextResponse.json({ error: "Failed to update skill" }, { status: 500 });
  }
}
