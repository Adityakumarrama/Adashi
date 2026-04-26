import os
import logging
import asyncio
import asyncpg
import json
from typing import Any
from livekit.agents import function_tool, RunContext
from google import genai
from pgvector.asyncpg import register_vector

MEMORY_RETENTION_DAYS = int(os.getenv("ADASHI_MEMORY_RETENTION_DAYS", "90"))
MAX_MEMORY_CONTENT_LENGTH = int(os.getenv("ADASHI_MAX_MEMORY_CONTENT_LENGTH", "2000"))
ENABLE_CHAT_EMBEDDINGS = os.getenv("ADASHI_ENABLE_CHAT_EMBEDDINGS", "0").lower() in {"1", "true", "yes", "on"}
EMBEDDING_TIMEOUT_SECONDS = float(os.getenv("ADASHI_EMBEDDING_TIMEOUT_SECONDS", "4"))
PREDICTION_LOOKBACK_HOURS = int(os.getenv("ADASHI_PREDICTION_LOOKBACK_HOURS", "24"))

class MemoryStore:
    def __init__(self):
        self.db_url = os.getenv("DATABASE_URL")
        self.genai_client = None
        self.vector_available = False
        self._pools: dict[int, asyncpg.Pool] = {}
        self._init_locks: dict[int, asyncio.Lock] = {}

    def _loop_key(self) -> int:
        return id(asyncio.get_running_loop())

    def _get_pool(self) -> asyncpg.Pool | None:
        return self._pools.get(self._loop_key())

    async def _get_embedding(self, text: str) -> list[float]:
        """Generate a vector embedding for the given text using Gemini."""
        if not self.genai_client:
            api_key = os.getenv("GOOGLE_API_KEY")
            if not api_key:
                logging.error("GOOGLE_API_KEY not found. Cannot generate embeddings.")
                return []
            self.genai_client = genai.Client(api_key=api_key)

        try:
            # Using 'models/gemini-embedding-001' based on the API list_models audit
            result = await asyncio.wait_for(
                asyncio.to_thread(
                    self.genai_client.models.embed_content,
                    model="models/gemini-embedding-001",
                    contents=text,
                ),
                timeout=EMBEDDING_TIMEOUT_SECONDS,
            )
            return result.embeddings[0].values
        except asyncio.TimeoutError:
            logging.warning("Embedding request timed out; continuing without embedding.")
            return []
        except Exception as e:
            logging.error(f"Failed to generate embedding: {e}")
            return []

    async def init(self):
        loop_key = self._loop_key()
        if loop_key not in self._init_locks:
            self._init_locks[loop_key] = asyncio.Lock()

        async with self._init_locks[loop_key]:
            if loop_key in self._pools:
                return

        # Re-read from environment if not set during __init__
        if not self.db_url:
            self.db_url = os.getenv("DATABASE_URL")
            
        if not self.db_url:
            logging.warning("DATABASE_URL not set. Memory store will be offline.")
            return

        try:
            pool = await asyncpg.create_pool(
                self.db_url,
                min_size=1,
                max_size=5
            )

            # If another coroutine initialized first, reuse its pool and stop.
            existing_pool = self._pools.setdefault(loop_key, pool)
            if existing_pool is not pool:
                await pool.close()
                return
            
            # Create memories table with vector support
            async with pool.acquire() as conn:
                try:
                    await conn.execute('CREATE EXTENSION IF NOT EXISTS vector')
                    await register_vector(conn)
                    self.vector_available = True
                    logging.info("pgvector extension detected and enabled.")
                except Exception as e:
                    self.vector_available = False
                    logging.warning(f"pgvector extension not available: {e}. Falling back to Keyword Search mode.")
                
                # Use TEXT for embedding column if vector is not available, or just keeping it as vector if PG allows the type without the extension (unlikely)
                # Actually, standard practice: keep it as vector if possible, but handle the operator failure later.
                # If the extension is missing, we CANNOT use the 'vector' type in CREATE TABLE.
                
                emb_type = "vector(768)" if self.vector_available else "text"
                
                await conn.execute(f'''
                    CREATE TABLE IF NOT EXISTS memories (
                        id SERIAL PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        content TEXT NOT NULL,
                        category TEXT DEFAULT 'general',
                        embedding {emb_type},
                        created_at TIMESTAMP DEFAULT NOW()
                    );
                ''')
                await conn.execute(f'ALTER TABLE memories ADD COLUMN IF NOT EXISTS embedding {emb_type}')
                await conn.execute('''
                    CREATE INDEX IF NOT EXISTS idx_memories_user ON memories(user_id);
                ''')
                
                # Update chat_history table for semantic context recovery
                await conn.execute(f'''
                    CREATE TABLE IF NOT EXISTS chat_history (
                        id SERIAL PRIMARY KEY,
                        session_id TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        embedding {emb_type},
                        created_at TIMESTAMP DEFAULT NOW()
                    );
                ''')
                await conn.execute(f'ALTER TABLE chat_history ADD COLUMN IF NOT EXISTS embedding {emb_type}')
                await conn.execute('''
                    CREATE INDEX IF NOT EXISTS idx_chat_history_session ON chat_history(session_id);
                ''')
                await conn.execute('''
                    CREATE INDEX IF NOT EXISTS idx_memories_created_at ON memories(created_at);
                ''')
                await conn.execute('''
                    CREATE INDEX IF NOT EXISTS idx_chat_history_created_at ON chat_history(created_at);
                ''')

                # Reliability dashboard foundation
                await conn.execute('''
                    CREATE TABLE IF NOT EXISTS runtime_events (
                        id SERIAL PRIMARY KEY,
                        session_id TEXT,
                        event_type TEXT NOT NULL,
                        component TEXT NOT NULL,
                        status TEXT NOT NULL,
                        latency_ms INTEGER,
                        payload_json JSONB,
                        created_at TIMESTAMP DEFAULT NOW()
                    );
                ''')
                await conn.execute('''
                    CREATE INDEX IF NOT EXISTS idx_runtime_events_created_at ON runtime_events(created_at);
                ''')
                await conn.execute('''
                    CREATE INDEX IF NOT EXISTS idx_runtime_events_component ON runtime_events(component);
                ''')

                # Predictive assistant foundation
                await conn.execute('''
                    CREATE TABLE IF NOT EXISTS predictive_signals (
                        id SERIAL PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        session_id TEXT,
                        signal_type TEXT NOT NULL,
                        context_json JSONB,
                        score REAL DEFAULT 0,
                        created_at TIMESTAMP DEFAULT NOW()
                    );
                ''')
                await conn.execute('''
                    CREATE INDEX IF NOT EXISTS idx_predictive_signals_user_created ON predictive_signals(user_id, created_at DESC);
                ''')
                await conn.execute('''
                    CREATE TABLE IF NOT EXISTS predicted_actions (
                        id SERIAL PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        session_id TEXT,
                        action_type TEXT NOT NULL,
                        reason TEXT NOT NULL,
                        confidence REAL NOT NULL,
                        status TEXT DEFAULT 'suggested',
                        metadata_json JSONB,
                        expires_at TIMESTAMP,
                        created_at TIMESTAMP DEFAULT NOW()
                    );
                ''')
                await conn.execute('''
                    CREATE INDEX IF NOT EXISTS idx_predicted_actions_user_status ON predicted_actions(user_id, status, created_at DESC);
                ''')

                # Skill marketplace foundation
                await conn.execute('''
                    CREATE TABLE IF NOT EXISTS skill_registry (
                        skill_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        version TEXT NOT NULL,
                        category TEXT NOT NULL,
                        permissions JSONB,
                        enabled BOOLEAN DEFAULT FALSE,
                        schema_json JSONB,
                        created_at TIMESTAMP DEFAULT NOW(),
                        updated_at TIMESTAMP DEFAULT NOW()
                    );
                ''')
                await conn.execute('''
                    CREATE TABLE IF NOT EXISTS skill_installations (
                        installation_id SERIAL PRIMARY KEY,
                        skill_id TEXT NOT NULL REFERENCES skill_registry(skill_id) ON DELETE CASCADE,
                        env TEXT DEFAULT 'local',
                        status TEXT DEFAULT 'installed',
                        installed_at TIMESTAMP DEFAULT NOW()
                    );
                ''')

                # Real-time screen understanding foundation
                await conn.execute('''
                    CREATE TABLE IF NOT EXISTS screen_context_events (
                        id SERIAL PRIMARY KEY,
                        session_id TEXT,
                        app_name TEXT,
                        context_json JSONB,
                        confidence REAL DEFAULT 0,
                        created_at TIMESTAMP DEFAULT NOW()
                    );
                ''')
                await conn.execute('''
                    CREATE INDEX IF NOT EXISTS idx_screen_context_events_created ON screen_context_events(created_at DESC);
                ''')

                # Memory 2.0 foundation
                await conn.execute('''
                    CREATE TABLE IF NOT EXISTS memory_entities (
                        entity_id SERIAL PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        entity_type TEXT NOT NULL,
                        content_json JSONB NOT NULL,
                        confidence REAL DEFAULT 0.5,
                        source TEXT DEFAULT 'assistant',
                        state TEXT DEFAULT 'active',
                        last_verified_at TIMESTAMP,
                        created_at TIMESTAMP DEFAULT NOW(),
                        updated_at TIMESTAMP DEFAULT NOW()
                    );
                ''')
                await conn.execute('''
                    CREATE INDEX IF NOT EXISTS idx_memory_entities_user_type ON memory_entities(user_id, entity_type, created_at DESC);
                ''')
                await conn.execute('''
                    CREATE TABLE IF NOT EXISTS memory_links (
                        id SERIAL PRIMARY KEY,
                        from_entity_id INTEGER NOT NULL REFERENCES memory_entities(entity_id) ON DELETE CASCADE,
                        to_entity_id INTEGER NOT NULL REFERENCES memory_entities(entity_id) ON DELETE CASCADE,
                        relation_type TEXT NOT NULL,
                        weight REAL DEFAULT 1.0,
                        created_at TIMESTAMP DEFAULT NOW()
                    );
                ''')
                await conn.execute('''
                    CREATE TABLE IF NOT EXISTS memory_feedback (
                        id SERIAL PRIMARY KEY,
                        entity_id INTEGER NOT NULL REFERENCES memory_entities(entity_id) ON DELETE CASCADE,
                        feedback_type TEXT NOT NULL,
                        notes TEXT,
                        created_at TIMESTAMP DEFAULT NOW()
                    );
                ''')

                # Seed default marketplace skills safely
                await conn.execute('''
                    INSERT INTO skill_registry (skill_id, name, version, category, permissions, enabled, schema_json)
                    VALUES
                      ('summary.digest', 'Summary Digest', '1.0.0', 'productivity', '["memory:read", "mail:read"]'::jsonb, TRUE, '{"inputs":["time_window"],"outputs":["summary"]}'::jsonb),
                      ('followup.nudge', 'Follow-up Nudge', '1.0.0', 'communication', '["mail:read", "mail:send"]'::jsonb, FALSE, '{"inputs":["contact"],"outputs":["draft"]}'::jsonb),
                      ('context.screen', 'Screen Context Assist', '1.0.0', 'vision', '["screen:read"]'::jsonb, FALSE, '{"inputs":["context"],"outputs":["actions"]}'::jsonb)
                    ON CONFLICT (skill_id) DO NOTHING;
                ''')
                await self._prune_old_records(conn)
            logging.info("PostgreSQL MemoryStore initialized successfully.")
        except Exception as e:
            # In concurrent startup, duplicate index creation can still race; verify schema and continue.
            if "pg_class_relname_nsp_index" in str(e) or "already exists" in str(e):
                logging.warning(f"MemoryStore init race detected and ignored: {e}")
                return
            logging.error(f"Failed to initialize MemoryStore: {e}")
            pool = self._pools.pop(loop_key, None)
            if pool:
                try:
                    await pool.close()
                except Exception:
                    pass

    async def _prune_old_records(self, conn: asyncpg.Connection):
        """Delete stale records according to retention policy."""
        try:
            await conn.execute(
                "DELETE FROM memories WHERE created_at < NOW() - ($1::int * INTERVAL '1 day')",
                MEMORY_RETENTION_DAYS,
            )
            await conn.execute(
                "DELETE FROM chat_history WHERE created_at < NOW() - ($1::int * INTERVAL '1 day')",
                MEMORY_RETENTION_DAYS,
            )
        except Exception as e:
            logging.warning(f"Retention prune failed: {e}")

    async def save_memory(self, user_id: str, content: str, category: str = "general") -> bool:
        if not content or len(content) > MAX_MEMORY_CONTENT_LENGTH:
            logging.warning("Memory save rejected due to invalid content length.")
            return False

        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return False
            
        try:
            embedding = await self._get_embedding(content)
            # Convert list to string if vector extension is missing (TEXT column)
            db_embedding = embedding
            if embedding and not self.vector_available:
                db_embedding = str(embedding)
                
            async with pool.acquire() as conn:
                await conn.execute('''
                    INSERT INTO memories (user_id, content, category, embedding)
                    VALUES ($1, $2, $3, $4)
                ''', user_id, content, category, db_embedding if db_embedding else None)
            return True
        except Exception as e:
            logging.error(f"Failed to save memory: {e}")
            return False

    async def recall_memories(self, user_id: str, query: str = None, limit: int = 5) -> str:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return "Memory system is currently offline."
            
        try:
            async with pool.acquire() as conn:
                if query:
                    # Semantic Search using Cosine Distance (<=>) if available
                    embedding = await self._get_embedding(query)
                    if embedding and self.vector_available:
                        rows = await conn.fetch('''
                            SELECT content, created_at, embedding <=> $2 AS distance FROM memories
                            WHERE user_id = $1
                            ORDER BY distance ASC
                            LIMIT $3
                        ''', user_id, embedding, limit)
                    else:
                        # Fallback to ILIKE if embedding fails or vector extension missing
                        rows = await conn.fetch('''
                            SELECT content, created_at FROM memories
                            WHERE user_id = $1 AND content ILIKE $2
                            ORDER BY created_at DESC
                            LIMIT $3
                        ''', user_id, f'%{query}%', limit)
                else:
                    # Get recent
                    rows = await conn.fetch('''
                        SELECT content, created_at FROM memories
                        WHERE user_id = $1
                        ORDER BY created_at DESC
                        LIMIT $2
                    ''', user_id, limit)
                
                if not rows:
                    return "No relevant memories found."
                
                result = "Here is what I remember:\n"
                for i, row in enumerate(rows, 1):
                    result += f"{i}. {row['content']}\n"
                return result
        except Exception as e:
            logging.error(f"Failed to recall memories: {e}")
            return f"Error recalling memories: {e}"

    async def append_chat_message(self, session_id: str, role: str, content: str) -> bool:
        """Save a message to the chat history."""
        if not content or len(content) > 10000:
            return False

        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return False
            
        try:
            embedding = []
            if ENABLE_CHAT_EMBEDDINGS and self.vector_available:
                embedding = await self._get_embedding(content)
            # Convert list to string if vector extension is missing (TEXT column)
            db_embedding = embedding
            if embedding and not self.vector_available:
                db_embedding = str(embedding)
                
            async with pool.acquire() as conn:
                await conn.execute('''
                    INSERT INTO chat_history (session_id, role, content, embedding)
                    VALUES ($1, $2, $3, $4)
                ''', session_id, role, content, db_embedding if db_embedding else None)
            return True
        except Exception as e:
            logging.error(f"Failed to append chat message: {e}")
            return False

    async def get_recent_history(self, session_id: str, limit: int = 10) -> list:
        """Retrieve the most recent N messages from the chat history."""
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return []
            
        try:
            async with pool.acquire() as conn:
                # Fetch recent messages (descending), then reverse to get chronological order
                rows = await conn.fetch('''
                    SELECT role, content FROM chat_history
                    WHERE session_id = $1
                    ORDER BY created_at DESC
                    LIMIT $2
                ''', session_id, limit)
                
                # Reverse to chronological
                return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
        except Exception as e:
            logging.error(f"Failed to retrieve chat history: {e}")
            return []

    async def search_chat_history(self, session_id: str, query: str, limit: int = 10) -> str:
        """Search the entire chat history for a keyword."""
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return "Memory system is currently offline."
            
        try:
            async with pool.acquire() as conn:
                embedding = await self._get_embedding(query)
                if embedding and self.vector_available and ENABLE_CHAT_EMBEDDINGS:
                    # Semantic Search on Chat History
                    rows = await conn.fetch('''
                        SELECT role, content, created_at, embedding <=> $2 AS distance FROM chat_history
                        WHERE session_id = $1
                        ORDER BY distance ASC
                        LIMIT $3
                    ''', session_id, embedding, limit)
                else:
                    # Fallback to ILIKE
                    rows = await conn.fetch('''
                        SELECT role, content, created_at FROM chat_history
                        WHERE session_id = $1 AND content ILIKE $2
                        ORDER BY created_at DESC
                        LIMIT $3
                    ''', session_id, f'%{query}%', limit)
                
                if not rows:
                    return f"No mentions of '{query}' found in past conversations."
                
                result = f"Past conversations regarding '{query}':\n"
                for i, row in enumerate(rows, 1):
                    result += f"{i}. [{row['role'].upper()}] (At {row['created_at'].strftime('%Y-%m-%d %H:%M')}): {row['content']}\n"
                return result
        except Exception as e:
            logging.error(f"Failed to search chat history: {e}")
            return f"Error searching chat history: {e}"

    async def optimize_memory_store(self, user_id: str = "default_user") -> str:
        """Analyze and clean up the memory store by merging redundant facts."""
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return "Memory system offline."
            
        if not self.vector_available:
            logging.info("Optimization skipped: 'vector' extension not found on server.")
            return "Optimization skipped. (Keyword Mode active)"

        try:
            async with pool.acquire() as conn:
                # 1. Semantic Deduplication
                # Find pairs of memories that are extremely similar
                rows = await conn.fetch('''
                    SELECT m1.id as id1, m2.id as id2, m1.content as c1, m2.content as c2 
                    FROM memories m1, memories m2
                    WHERE m1.id < m2.id 
                    AND m1.user_id = $1 AND m2.user_id = $1
                    AND m1.embedding <=> m2.embedding < 0.1
                    LIMIT 10
                ''', user_id)
                
                merged_count = 0
                for row in rows:
                    # Merge logic: Keep the one with more information or just the first one
                    # In a real scenario, we might ask Gemini to merge the text
                    await conn.execute('DELETE FROM memories WHERE id = $1', row['id2'])
                    merged_count += 1
                
                # 2. History Archiving
                # For this demo, we'll just log the potential cleanup
                logging.info(f"Memory optimization complete. Merged {merged_count} redundant facts.")
                return f"Optimization complete! I've merged {merged_count} redundant memories to keep my brain sharp."
        except Exception as e:
            logging.error(f"Optimization failed: {e}")
            return f"Error during optimization: {e}"

    async def record_runtime_event(
        self,
        session_id: str,
        event_type: str,
        component: str,
        status: str,
        latency_ms: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return

        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    '''
                    INSERT INTO runtime_events (session_id, event_type, component, status, latency_ms, payload_json)
                    VALUES ($1, $2, $3, $4, $5, $6)
                    ''',
                    session_id,
                    event_type,
                    component,
                    status,
                    latency_ms,
                    json.dumps(payload or {}),
                )
        except Exception as e:
            logging.warning(f"Failed to record runtime event: {e}")

    async def get_ops_summary(self, window: str = "1h", failure_limit: int = 10) -> dict[str, Any]:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return {
                "health": "offline",
                "success_rate": 0,
                "p95_latency_ms": 0,
                "error_count": 0,
                "total_events": 0,
                "top_failures": [],
            }

        window_map = {"5m": "5 minutes", "1h": "1 hour", "24h": "24 hours"}
        interval_text = window_map.get(window, "1 hour")

        try:
            async with pool.acquire() as conn:
                stats = await conn.fetchrow(
                    f'''
                    SELECT
                        COUNT(*)::int AS total_events,
                        COALESCE(SUM(CASE WHEN status = 'ok' THEN 1 ELSE 0 END), 0)::int AS ok_events,
                        COALESCE(SUM(CASE WHEN status != 'ok' THEN 1 ELSE 0 END), 0)::int AS error_count,
                        COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0) AS p95_latency
                    FROM runtime_events
                    WHERE created_at >= NOW() - INTERVAL '{interval_text}'
                    '''
                )

                failures = await conn.fetch(
                    f'''
                    SELECT component, event_type, COUNT(*)::int AS count
                    FROM runtime_events
                    WHERE status != 'ok'
                      AND created_at >= NOW() - INTERVAL '{interval_text}'
                    GROUP BY component, event_type
                    ORDER BY count DESC
                    LIMIT $1
                    ''',
                    failure_limit,
                )

                total_events = int(stats["total_events"] or 0)
                ok_events = int(stats["ok_events"] or 0)
                success_rate = round((ok_events / total_events) * 100, 2) if total_events else 100.0

                return {
                    "health": "healthy" if success_rate >= 97 else "degraded",
                    "success_rate": success_rate,
                    "p95_latency_ms": int(float(stats["p95_latency"] or 0)),
                    "error_count": int(stats["error_count"] or 0),
                    "total_events": total_events,
                    "top_failures": [dict(row) for row in failures],
                }
        except Exception as e:
            logging.error(f"Failed to fetch ops summary: {e}")
            return {
                "health": "error",
                "success_rate": 0,
                "p95_latency_ms": 0,
                "error_count": 0,
                "total_events": 0,
                "top_failures": [],
            }

    async def add_predictive_signal(
        self,
        user_id: str,
        signal_type: str,
        score: float,
        session_id: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> None:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return

        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    '''
                    INSERT INTO predictive_signals (user_id, session_id, signal_type, context_json, score)
                    VALUES ($1, $2, $3, $4, $5)
                    ''',
                    user_id,
                    session_id,
                    signal_type,
                    json.dumps(context or {}),
                    score,
                )
        except Exception as e:
            logging.warning(f"Failed to add predictive signal: {e}")

    async def add_predicted_action(
        self,
        user_id: str,
        action_type: str,
        reason: str,
        confidence: float,
        session_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        expires_in_minutes: int = 60,
    ) -> int | None:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return None

        try:
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    '''
                    INSERT INTO predicted_actions (user_id, session_id, action_type, reason, confidence, metadata_json, expires_at)
                    VALUES ($1, $2, $3, $4, $5, $6, NOW() + ($7::int * INTERVAL '1 minute'))
                    RETURNING id
                    ''',
                    user_id,
                    session_id,
                    action_type,
                    reason,
                    confidence,
                    json.dumps(metadata or {}),
                    expires_in_minutes,
                )
                return int(row["id"]) if row else None
        except Exception as e:
            logging.warning(f"Failed to add predicted action: {e}")
            return None

    async def list_predicted_actions(self, user_id: str, limit: int = 5) -> list[dict[str, Any]]:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return []

        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    '''
                    SELECT id, action_type, reason, confidence, status, created_at
                    FROM predicted_actions
                    WHERE user_id = $1
                      AND status = 'suggested'
                      AND (expires_at IS NULL OR expires_at > NOW())
                    ORDER BY confidence DESC, created_at DESC
                    LIMIT $2
                    ''',
                    user_id,
                    limit,
                )
                return [dict(row) for row in rows]
        except Exception as e:
            logging.warning(f"Failed to list predicted actions: {e}")
            return []

    async def set_predicted_action_status(self, action_id: int, status: str) -> bool:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return False

        if status not in {"accepted", "dismissed", "executed"}:
            return False

        try:
            async with pool.acquire() as conn:
                result = await conn.execute(
                    '''
                    UPDATE predicted_actions
                    SET status = $2
                    WHERE id = $1
                    ''',
                    action_id,
                    status,
                )
                return result.endswith("1")
        except Exception as e:
            logging.warning(f"Failed to update predicted action status: {e}")
            return False

    async def save_screen_context(
        self,
        session_id: str,
        app_name: str,
        context: dict[str, Any],
        confidence: float,
    ) -> bool:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return False

        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    '''
                    INSERT INTO screen_context_events (session_id, app_name, context_json, confidence)
                    VALUES ($1, $2, $3, $4)
                    ''',
                    session_id,
                    app_name,
                    json.dumps(context or {}),
                    confidence,
                )
            return True
        except Exception as e:
            logging.warning(f"Failed to save screen context: {e}")
            return False

    async def get_latest_screen_context(self, session_id: str) -> dict[str, Any] | None:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return None

        try:
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    '''
                    SELECT app_name, context_json, confidence, created_at
                    FROM screen_context_events
                    WHERE session_id = $1
                    ORDER BY created_at DESC
                    LIMIT 1
                    ''',
                    session_id,
                )
                if not row:
                    return None

                data = dict(row)
                raw_context = data.get("context_json")
                if isinstance(raw_context, str):
                    try:
                        data["context_json"] = json.loads(raw_context)
                    except Exception:
                        # Keep raw value if parsing fails; caller can still inspect payload.
                        pass
                return data
        except Exception as e:
            logging.warning(f"Failed to fetch latest screen context: {e}")
            return None

    async def store_memory_entity(
        self,
        user_id: str,
        entity_type: str,
        content: dict[str, Any],
        confidence: float = 0.75,
        source: str = "assistant",
    ) -> bool:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return False

        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    '''
                    INSERT INTO memory_entities (user_id, entity_type, content_json, confidence, source, last_verified_at)
                    VALUES ($1, $2, $3, $4, $5, NOW())
                    ''',
                    user_id,
                    entity_type,
                    json.dumps(content),
                    confidence,
                    source,
                )
            return True
        except Exception as e:
            logging.warning(f"Failed to store memory entity: {e}")
            return False

    async def list_memory_entities(self, user_id: str, limit: int = 10) -> list[dict[str, Any]]:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return []

        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    '''
                    SELECT entity_id, entity_type, content_json, confidence, source, updated_at
                    FROM memory_entities
                    WHERE user_id = $1 AND state = 'active'
                    ORDER BY updated_at DESC
                    LIMIT $2
                    ''',
                    user_id,
                    limit,
                )
                items: list[dict[str, Any]] = []
                for row in rows:
                    item = dict(row)
                    raw_content = item.get("content_json")
                    if isinstance(raw_content, str):
                        try:
                            item["content_json"] = json.loads(raw_content)
                        except Exception:
                            pass
                    items.append(item)
                return items
        except Exception as e:
            logging.warning(f"Failed to list memory entities: {e}")
            return []

    async def list_marketplace_skills(self) -> list[dict[str, Any]]:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return []

        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    '''
                    SELECT skill_id, name, version, category, permissions, enabled, schema_json, updated_at
                    FROM skill_registry
                    ORDER BY category ASC, name ASC
                    '''
                )
                return [dict(row) for row in rows]
        except Exception as e:
            logging.warning(f"Failed to list marketplace skills: {e}")
            return []

    async def set_skill_enabled(self, skill_id: str, enabled: bool) -> bool:
        pool = self._get_pool()
        if not pool:
            await self.init()
            pool = self._get_pool()
        if not pool:
            return False

        try:
            async with pool.acquire() as conn:
                result = await conn.execute(
                    '''
                    UPDATE skill_registry
                    SET enabled = $2, updated_at = NOW()
                    WHERE skill_id = $1
                    ''',
                    skill_id,
                    enabled,
                )
                if result.endswith("1") and enabled:
                    await conn.execute(
                        '''
                        INSERT INTO skill_installations (skill_id, env, status)
                        VALUES ($1, 'local', 'enabled')
                        ''',
                        skill_id,
                    )
                return result.endswith("1")
        except Exception as e:
            logging.warning(f"Failed to set skill enabled: {e}")
            return False

# Global instance
memory_store = MemoryStore()

# ═══════════════════════════════════════════════════════════════════════
#  MEMORY TOOLS (Exposed to the Agent)
# ═══════════════════════════════════════════════════════════════════════

def _get_user_id(context: RunContext) -> str:
    """Extract user identity from LiveKit context, fallback to default."""
    try:
        # Get the identity of the first remote participant (the user)
        for p in context.room.remote_participants.values():
            return p.identity or "default_user"
    except Exception:
        pass
    return "default_user"


@function_tool()
async def save_memory(
    context: RunContext,  # type: ignore
    content: str,
    category: str = "preference"
) -> str:
    """
    Save an important piece of information about the user (e.g. name, habits, preferences).
    Use this when the user tells you something you should remember for future conversations.
    """
    user_id = _get_user_id(context)
    
    success = await memory_store.save_memory(user_id, content, category)
    if success:
        return f"Successfully remembered: '{content}'."
    else:
        return "Failed to save memory. Database might be offline."

@function_tool()
async def recall_memory(
    context: RunContext,  # type: ignore
    query: str
) -> str:
    """
    Search past memories based on a keyword or topic. 
    Use this when the user asks something like 'What did you remember about X?' or 'What's my name?'.
    Leave query empty or generic if you just want to recall recent context.
    """
    user_id = _get_user_id(context)
    result = await memory_store.recall_memories(user_id, query)
    return result

@function_tool()
async def search_chat_history(
    context: RunContext,  # type: ignore
    query: str
) -> str:
    """
    Search your entire past conversation transcript history based on a keyword.
    Use this when the user says "remember when we talked about [X]" or asks about a past deep conversation topic.
    """
    session_id = context.room.name
    result = await memory_store.search_chat_history(session_id, query)
    return result

@function_tool()
async def optimize_memories(
    context: RunContext,  # type: ignore
) -> str:
    """
    Run self-maintenance on your memory store. 
    Use this autonomously when you feel your memory is getting cluttered or redundant.
    """
    result = await memory_store.optimize_memory_store()
    return result


@function_tool()
async def get_reliability_summary(
    context: RunContext,  # type: ignore
    window: str = "1h",
) -> str:
    """Return current reliability metrics for the assistant runtime."""
    summary = await memory_store.get_ops_summary(window=window)
    return json.dumps(summary, default=str)


@function_tool()
async def list_predicted_actions(
    context: RunContext,  # type: ignore
    limit: int = 5,
) -> str:
    """List the top suggested predictive actions for this user."""
    user_id = _get_user_id(context)
    actions = await memory_store.list_predicted_actions(user_id=user_id, limit=max(1, min(limit, 20)))
    if not actions:
        return "No predictive suggestions available right now."
    return json.dumps(actions, default=str)


@function_tool()
async def respond_to_predicted_action(
    context: RunContext,  # type: ignore
    action_id: int,
    status: str,
) -> str:
    """Accept, dismiss, or mark execution for a suggested action."""
    ok = await memory_store.set_predicted_action_status(action_id=action_id, status=status)
    return "Updated predictive action." if ok else "Could not update predictive action."


@function_tool()
async def save_screen_context(
    context: RunContext,  # type: ignore
    app_name: str,
    context_payload: str,
    confidence: float = 0.7,
) -> str:
    """Store structured screen context (no raw screenshots) for context-aware assistance."""
    session_id = context.room.name
    try:
        parsed = json.loads(context_payload)
        if not isinstance(parsed, dict):
            return "Invalid context payload. Expected a JSON object."
    except Exception:
        return "Invalid JSON payload for screen context."

    ok = await memory_store.save_screen_context(
        session_id=session_id,
        app_name=app_name,
        context=parsed,
        confidence=max(0.0, min(confidence, 1.0)),
    )
    return "Screen context captured." if ok else "Failed to capture screen context."


@function_tool()
async def save_structured_memory(
    context: RunContext,  # type: ignore
    entity_type: str,
    content_json: str,
    confidence: float = 0.75,
) -> str:
    """Save Memory 2.0 structured entity (Fact, Preference, Goal, Task, Relationship, etc.)."""
    user_id = _get_user_id(context)
    try:
        content = json.loads(content_json)
        if not isinstance(content, dict):
            return "content_json must be a JSON object."
    except Exception:
        return "Invalid JSON for content_json."

    ok = await memory_store.store_memory_entity(
        user_id=user_id,
        entity_type=entity_type,
        content=content,
        confidence=max(0.0, min(confidence, 1.0)),
        source="assistant",
    )
    return "Structured memory saved." if ok else "Failed to save structured memory."


@function_tool()
async def list_structured_memory(
    context: RunContext,  # type: ignore
    limit: int = 10,
) -> str:
    """List latest Memory 2.0 entities for this user."""
    user_id = _get_user_id(context)
    entities = await memory_store.list_memory_entities(user_id=user_id, limit=max(1, min(limit, 50)))
    if not entities:
        return "No structured memory entities yet."
    return json.dumps(entities, default=str)


@function_tool()
async def list_marketplace_skills(
    context: RunContext,  # type: ignore
) -> str:
    """List available skills in the local skill marketplace."""
    skills = await memory_store.list_marketplace_skills()
    if not skills:
        return "No skills found in marketplace."
    return json.dumps(skills, default=str)


@function_tool()
async def set_marketplace_skill(
    context: RunContext,  # type: ignore
    skill_id: str,
    enabled: bool,
) -> str:
    """Enable or disable a skill from the local marketplace."""
    ok = await memory_store.set_skill_enabled(skill_id=skill_id, enabled=enabled)
    return f"Skill '{skill_id}' updated." if ok else f"Could not update skill '{skill_id}'."
