import { NextRequest, NextResponse } from "next/server";
import { hasValidOpsSession, isSameOriginRequest } from "@/lib/apiSecurity";
import { getServerDbPool } from "@/lib/serverDb";

const INTERVAL_MINUTES_MAP: Record<string, number> = {
  "5m": 5,
  "1h": 60,
  "24h": 24 * 60,
};

export async function GET(request: NextRequest) {
  if (!isSameOriginRequest(request)) {
    return NextResponse.json({ error: "Cross-origin request rejected." }, { status: 403 });
  }

  if (!hasValidOpsSession(request)) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { searchParams } = new URL(request.url);
  const windowKey = searchParams.get("window") || "1h";
  const intervalMinutes = INTERVAL_MINUTES_MAP[windowKey] ?? INTERVAL_MINUTES_MAP["1h"];

  try {
    const pool = getServerDbPool();

    const stats = await pool.query(
      `
      SELECT
        COUNT(*)::int AS total_events,
        COALESCE(SUM(CASE WHEN status = 'ok' THEN 1 ELSE 0 END), 0)::int AS ok_events,
        COALESCE(SUM(CASE WHEN status != 'ok' THEN 1 ELSE 0 END), 0)::int AS error_count,
        COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_latency
      FROM runtime_events
      WHERE created_at >= NOW() - make_interval(mins => $1::int)
      `,
      [intervalMinutes]
    );

    const topFailures = await pool.query(
      `
      SELECT component, event_type, COUNT(*)::int AS count
      FROM runtime_events
      WHERE status != 'ok'
        AND created_at >= NOW() - make_interval(mins => $1::int)
      GROUP BY component, event_type
      ORDER BY count DESC
      LIMIT 5
      `,
      [intervalMinutes]
    );

    const suggestedActions = await pool.query(
      `
      SELECT id, action_type, reason, confidence, status, created_at
      FROM predicted_actions
      WHERE status = 'suggested'
        AND (expires_at IS NULL OR expires_at > NOW())
      ORDER BY confidence DESC, created_at DESC
      LIMIT 5
      `
    );

    const skills = await pool.query(
      `
      SELECT skill_id, name, category, version, enabled
      FROM skill_registry
      ORDER BY category ASC, name ASC
      `
    );

    const latestScreenContext = await pool.query(
      `
      SELECT app_name, context_json, confidence, created_at
      FROM screen_context_events
      ORDER BY created_at DESC
      LIMIT 1
      `
    );

    const memoryEntityStats = await pool.query(
      `
      SELECT entity_type, COUNT(*)::int AS count
      FROM memory_entities
      WHERE state = 'active'
      GROUP BY entity_type
      ORDER BY count DESC
      LIMIT 8
      `
    );

    const row = stats.rows[0] || {
      total_events: 0,
      ok_events: 0,
      error_count: 0,
      p95_latency: 0,
    };

    const totalEvents = Number(row.total_events || 0);
    const okEvents = Number(row.ok_events || 0);
    const successRate = totalEvents > 0 ? Number(((okEvents / totalEvents) * 100).toFixed(2)) : 100;

    return NextResponse.json({
      health: successRate >= 97 ? "healthy" : "degraded",
      window: windowKey,
      successRate,
      totalEvents,
      errorCount: Number(row.error_count || 0),
      p95LatencyMs: Number(row.p95_latency || 0),
      topFailures: topFailures.rows,
      suggestedActions: suggestedActions.rows,
      skills: skills.rows,
      latestScreenContext: latestScreenContext.rows[0] || null,
      memoryEntityStats: memoryEntityStats.rows,
    });
  } catch (error) {
    // Database errors can name tables, hosts or users; keep them server-side.
    console.error("Ops summary query failed:", error instanceof Error ? error.message : error);
    return NextResponse.json({ error: "Failed to fetch ops summary" }, { status: 500 });
  }
}
