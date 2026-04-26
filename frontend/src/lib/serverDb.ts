import { Pool } from "pg";

let pool: Pool | null = null;

export function getServerDbPool(): Pool {
  if (pool) return pool;

  const connectionString = process.env.DATABASE_URL;
  if (!connectionString) {
    throw new Error("DATABASE_URL is not configured for frontend API routes.");
  }

  pool = new Pool({
    connectionString,
    max: 5,
  });

  return pool;
}
