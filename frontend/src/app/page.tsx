"use client";

import React, { useState, useCallback, useEffect, useRef } from "react";
import {
  LiveKitRoom,
  useVoiceAssistant,
  RoomAudioRenderer,
  useTracks,
  useRoomContext,
  useTranscriptions,
} from "@livekit/components-react";
import { Track, LocalParticipant } from "livekit-client";
import AudioVisualizer from "@/components/AudioVisualizer";

/* ─────────────── Types ─────────────── */

interface ConnectionDetails {
  serverUrl: string;
  participantToken: string;
  participantName: string;
  roomName?: string;
}

interface ChatMessage {
  id: string;
  role: "user" | "agent";
  text: string;
  timestamp: number;
}

interface OpsFailureItem {
  component: string;
  event_type: string;
  count: number;
}

interface SuggestedAction {
  id: number;
  action_type: string;
  reason: string;
  confidence: number;
  status: string;
}

interface MarketplaceSkill {
  skill_id: string;
  name: string;
  category: string;
  version: string;
  enabled: boolean;
}

interface ScreenContextSummary {
  app_name?: string;
  confidence?: number;
  context_json?: Record<string, unknown>;
}

interface MemoryEntityStat {
  entity_type: string;
  count: number;
}

interface OpsSummary {
  health: "healthy" | "degraded" | "error";
  successRate: number;
  totalEvents: number;
  errorCount: number;
  p95LatencyMs: number;
  topFailures: OpsFailureItem[];
  suggestedActions: SuggestedAction[];
  skills: MarketplaceSkill[];
  latestScreenContext: ScreenContextSummary | null;
  memoryEntityStats: MemoryEntityStat[];
}

const MAX_CHAT_TEXT_LENGTH = 4000;

function sanitizeUiText(input: unknown): string {
  const raw = String(input ?? "");
  const withoutControlChars = raw.replace(/[\u0000-\u001F\u007F]/g, " ");
  const normalizedWhitespace = withoutControlChars.replace(/\s+/g, " ").trim();
  return normalizedWhitespace.slice(0, MAX_CHAT_TEXT_LENGTH);
}

type AgentState = "idle" | "listening" | "thinking" | "speaking";

/* ─────────────── Globe Orb Component ─────────────── */

function GlobeOrb({ state }: { state: AgentState }) {
  const labels: Record<AgentState, string> = {
    idle: "Standing By",
    listening: "Listening",
    thinking: "Processing",
    speaking: "Speaking",
  };

  return (
    <div className={`globe globe--${state}`}>
      {/* Orbit rings */}
      <div className="globe__orbit globe__orbit--1" />
      <div className="globe__orbit globe__orbit--2" />
      <div className="globe__orbit globe__orbit--3" />
      <div className="globe__satellite" />
      <div className="globe__halo" />

      {/* Sphere */}
      <div className="globe__sphere">
        {/* Grid lines */}
        <div className="globe__latitude globe__latitude--1" />
        <div className="globe__latitude globe__latitude--2" />
        <div className="globe__latitude globe__latitude--3" />
        <div className="globe__meridian globe__meridian--1" />
        <div className="globe__meridian globe__meridian--2" />
        <div className="globe__meridian globe__meridian--3" />
        <div className="globe__axis" />
        <div className="globe__equator" />

        {/* Data dots */}
        <div className="globe__dot globe__dot--1" />
        <div className="globe__dot globe__dot--2" />
        <div className="globe__dot globe__dot--3" />
        <div className="globe__dot globe__dot--4" />
        <div className="globe__dot globe__dot--5" />
        <div className="globe__dot globe__dot--6" />

        {/* Core */}
        <div className="globe__core" />
      </div>

      {/* State label */}
      <div className="globe__label">{labels[state]}</div>
    </div>
  );
}

/* ─────────────── Main Page ─────────────── */

export default function Home() {
  const [connectionDetails, setConnectionDetails] =
    useState<ConnectionDetails | null>(null);
  const [isConnecting, setIsConnecting] = useState(false);

  const handleConnect = useCallback(async () => {
    setIsConnecting(true);
    try {
      const res = await fetch("/api/connection-details");
      if (!res.ok) throw new Error("Failed to get connection details");
      const details = await res.json();
      setConnectionDetails(details);
    } catch (err) {
      console.error("Connection error:", err);
      setIsConnecting(false);
    }
  }, []);

  const handleDisconnect = useCallback(() => {
    setConnectionDetails(null);
    setIsConnecting(false);
  }, []);

  if (!connectionDetails) {
    return (
      <>
        <div className="scanline" />
        <div className="connect-screen">
          <GlobeOrb state="idle" />
          <div className="connect-screen__text">
            <h1 className="connect-screen__title">ADASHI</h1>
            <p className="connect-screen__desc">
              Command Center • Voice • Vision • System Control
            </p>
          </div>
          <button
            className="connect-btn"
            onClick={handleConnect}
            disabled={isConnecting}
            id="connect-button"
          >
            {isConnecting ? "INITIATING..." : "⚡ ACTIVATE"}
          </button>
        </div>
      </>
    );
  }

  return (
    <LiveKitRoom
      token={connectionDetails.participantToken}
      serverUrl={connectionDetails.serverUrl}
      connect={true}
      audio={true}
      video={false}
      onDisconnected={handleDisconnect}
      style={{ blockSize: "100vh" }}
    >
      <RoomAudioRenderer />
      <Dashboard onDisconnect={handleDisconnect} />
    </LiveKitRoom>
  );
}

/* ═══════════════════════════════════════════════════════════════
   DASHBOARD LAYOUT (Active Room)
   ═══════════════════════════════════════════════════════════════ */

function Dashboard({ onDisconnect }: { onDisconnect: () => void }) {
  const voiceAssistant = useVoiceAssistant();
  const room = useRoomContext();

  // State
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [textInput, setTextInput] = useState("");
  const [isSending, setIsSending] = useState(false);
  const [micStream, setMicStream] = useState<MediaStream | null>(null);
  const [screenSharing, setScreenSharing] = useState(false);
  const [cameraEnabled, setCameraEnabled] = useState(false);
  const [micDevices, setMicDevices] = useState<MediaDeviceInfo[]>([]);
  const [camDevices, setCamDevices] = useState<MediaDeviceInfo[]>([]);
  const [selectedMic, setSelectedMic] = useState("");
  const [selectedCam, setSelectedCam] = useState("");
  const [sessionStart] = useState(Date.now());
  const [sessionTime, setSessionTime] = useState("00:00");
  const [messageCount, setMessageCount] = useState(0);
  const [currentTime, setCurrentTime] = useState("");
  const [opsSummary, setOpsSummary] = useState<OpsSummary | null>(null);
  const [opsLoading, setOpsLoading] = useState(false);
  const chatRef = useRef<HTMLDivElement>(null);
  const processedSegments = useRef<Set<string>>(new Set());

  // Voice transcription from LiveKit
  const transcriptions = useTranscriptions();

  // Agent state
  const agentState: AgentState = (() => {
    const s = voiceAssistant.state;
    if (s === "speaking") return "speaking";
    if (s === "thinking") return "thinking";
    if (s === "listening") return "listening";
    return "idle";
  })();

  // Timers
  useEffect(() => {
    const interval = setInterval(() => {
      const elapsed = Math.floor((Date.now() - sessionStart) / 1000);
      const m = Math.floor(elapsed / 60).toString().padStart(2, "0");
      const s = (elapsed % 60).toString().padStart(2, "0");
      setSessionTime(`${m}:${s}`);
      setCurrentTime(
        new Date().toLocaleTimeString("en-US", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
          hour12: false,
        })
      );
    }, 1000);
    return () => clearInterval(interval);
  }, [sessionStart]);

  // Enumerate devices
  useEffect(() => {
    (async () => {
      try {
        await navigator.mediaDevices
          .getUserMedia({ audio: true, video: true })
          .then((s) => s.getTracks().forEach((t) => t.stop()))
          .catch(() => {});
        const devs = await navigator.mediaDevices.enumerateDevices();
        setMicDevices(devs.filter((d) => d.kind === "audioinput"));
        setCamDevices(devs.filter((d) => d.kind === "videoinput"));
      } catch {}
    })();
  }, []);

  // Mic stream for visualizer
  useEffect(() => {
    let stream: MediaStream | null = null;
    (async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: selectedMic ? { deviceId: { exact: selectedMic } } : true,
        });
        setMicStream(stream);
      } catch {}
    })();
    return () => { stream?.getTracks().forEach((t) => t.stop()); };
  }, [selectedMic]);

  // Capture voice transcription segments
  useEffect(() => {
    if (!transcriptions || transcriptions.length === 0) return;

    for (const segment of transcriptions) {
      // Only process final segments, skip interim
      const safeSegmentText = sanitizeUiText(segment.text);
      if (!safeSegmentText) continue;

      const segMeta = segment as unknown as {
        id?: string;
        firstReceivedTime?: number | string;
        isFinal?: boolean;
        participant?: { isLocal?: boolean };
      };

      const segId =
        segMeta.id ||
        `${segMeta.firstReceivedTime ?? Date.now()}-${safeSegmentText.slice(0, 20)}`;
      if (processedSegments.current.has(segId)) continue;
      
      // Cleanup to prevent unbounded growth of processed segments history
      if (processedSegments.current.size > 1000) {
        processedSegments.current.clear();
      }

      // Check if this is a final segment (not interim)
      if (segMeta.isFinal === false) continue;

      processedSegments.current.add(segId);

      // Determine role: if participant is local, it's user; otherwise agent
      const isUser = segMeta.participant?.isLocal ?? false;
      const msg: ChatMessage = {
        id: segId,
        role: isUser ? "user" : "agent",
        text: safeSegmentText,
        timestamp: Date.now(),
      };
      setMessages((prev) => {
        // Double-check no dupe by id
        if (prev.some((m) => m.id === segId)) return prev;
        return [...prev, msg];
      });
      setMessageCount((c) => c + 1);
    }
  }, [transcriptions]);

  // Data channel listener (fallback for custom data)
  useEffect(() => {
    if (!room) return;
    const handler = (payload: Uint8Array) => {
      try {
        const data = JSON.parse(new TextDecoder().decode(payload));
        const safeDataText = sanitizeUiText(data?.text);
        if (data.type === "transcription" && safeDataText) {
          const segId = `data-${Date.now()}-${Math.random()}`;
          const msg: ChatMessage = {
            id: segId,
            role: data.role || "agent",
            text: safeDataText,
            timestamp: Date.now(),
          };
          setMessages((prev) => [...prev, msg]);
          setMessageCount((c) => c + 1);
        }
      } catch {}
    };
    room.on("dataReceived", handler);
    return () => { room.off("dataReceived", handler); };
  }, [room]);

  // Auto-scroll chat
  useEffect(() => {
    chatRef.current?.scrollTo(0, chatRef.current.scrollHeight);
  }, [messages]);

  const fetchOpsSummary = useCallback(async () => {
    setOpsLoading(true);
    try {
      const res = await fetch("/api/ops/summary?window=1h", { cache: "no-store" });
      if (!res.ok) throw new Error("Failed to fetch ops summary");
      const data = await res.json();
      setOpsSummary(data as OpsSummary);
    } catch (err) {
      console.error("Ops summary error:", err);
    } finally {
      setOpsLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchOpsSummary();
    const id = setInterval(fetchOpsSummary, 15000);
    return () => clearInterval(id);
  }, [fetchOpsSummary]);

  const updateSuggestedAction = useCallback(
    async (actionId: number, status: "accepted" | "dismissed" | "executed") => {
      try {
        const res = await fetch("/api/ops/actions", {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ actionId, status }),
        });
        if (!res.ok) throw new Error("Failed to update action");
        await fetchOpsSummary();
      } catch (err) {
        console.error("Action update error:", err);
      }
    },
    [fetchOpsSummary]
  );

  const updateSkill = useCallback(
    async (skillId: string, enabled: boolean) => {
      try {
        const res = await fetch("/api/ops/skills", {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ skillId, enabled }),
        });
        if (!res.ok) throw new Error("Failed to update skill");
        await fetchOpsSummary();
      } catch (err) {
        console.error("Skill update error:", err);
      }
    },
    [fetchOpsSummary]
  );

  // Screen share
  const toggleScreenShare = useCallback(async () => {
    if (!room?.localParticipant) return;
    try {
      if (screenSharing) {
        await room.localParticipant.setScreenShareEnabled(false);
        setScreenSharing(false);
      } else {
        await room.localParticipant.setScreenShareEnabled(true);
        setScreenSharing(true);
      }
    } catch { setScreenSharing(false); }
  }, [room, screenSharing]);

  // Screen context uplink for Adashi Lens integration
  useEffect(() => {
    if (!room || !screenSharing) return;

    const sendScreenContext = async () => {
      try {
        const payload = JSON.stringify({
          type: "screen_context",
          app_name: "screen-share",
          confidence: 0.7,
          sharing: true,
          source: "frontend",
          context: {
            screenSharing: true,
            timestamp: Date.now(),
          },
        });
        await room.localParticipant.publishData(new TextEncoder().encode(payload), {
          reliable: false,
        });
      } catch (err) {
        console.error("Screen context uplink failed:", err);
      }
    };

    // Send one immediately, then keepalive every 5s while sharing.
    void sendScreenContext();
    const intervalId = window.setInterval(() => {
      void sendScreenContext();
    }, 5000);

    return () => {
      window.clearInterval(intervalId);
    };
  }, [room, screenSharing]);

  // Camera
  const toggleCamera = useCallback(async () => {
    if (!room?.localParticipant) return;
    try {
      if (cameraEnabled) {
        await room.localParticipant.setCameraEnabled(false);
        setCameraEnabled(false);
      } else {
        await room.localParticipant.setCameraEnabled(true);
        setCameraEnabled(true);
      }
    } catch { setCameraEnabled(false); }
  }, [room, cameraEnabled]);

  // Send text
  const sendText = useCallback(async () => {
    if (!textInput.trim() || !room || isSending) return;
    const text = sanitizeUiText(textInput);
    if (!text) return;
    setIsSending(true);
    setMessages((prev: ChatMessage[]) => [
      ...prev,
      { id: `${Date.now()}-u`, role: "user" as const, text, timestamp: Date.now() },
    ]);
    setMessageCount((c: number) => c + 1);
    try {
      const payload = JSON.stringify({ type: "user_message", text });
      await room.localParticipant.publishData(
        new TextEncoder().encode(payload),
        { reliable: true }
      );
    } catch (err) {
      console.error("Send error:", err);
    }
    setTextInput("");
    setIsSending(false);
  }, [textInput, room, isSending]);

  const onKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendText(); }
    },
    [sendText]
  );

  // Sparkline data (simulated activity)
  const sparkData = useRef(
    Array.from({ length: 24 }, () => Math.random() * 0.6 + 0.1)
  );

  return (
    <>
      <div className="scanline" />
      <div className="dashboard">
        {/* ───── HEADER ───── */}
        <header className="header">
          <div className="header__left">
            <div className="header__brand">
              <div className="header__logo-mark">A</div>
              <span className="header__title">ADASHI</span>
            </div>
            <div className="header__separator" />
            <div className="header__stats">
              <div className="header-stat">
                <span className="header-stat__icon">📡</span>
                <span className="header-stat__value">{messageCount}</span>
                <span className="header-stat__label">msgs</span>
              </div>
              <div className="header-stat">
                <span className="header-stat__icon">⏱</span>
                <span className="header-stat__value">{sessionTime}</span>
                <span className="header-stat__label">uptime</span>
              </div>
              <div className="header-stat">
                <span className="header-stat__icon">🛡</span>
                <span className="header-stat__value">{opsSummary ? `${opsSummary.successRate.toFixed(1)}%` : "--"}</span>
                <span className="header-stat__label">reliability</span>
              </div>
            </div>
          </div>
          <div className="header__right">
            <span className="header__time">{currentTime}</span>
            <div className="status-badge status-badge--online">
              <span className="status-badge__dot" />
              ONLINE
            </div>
            <button className="disconnect-btn" onClick={onDisconnect}>
              EXIT
            </button>
          </div>
        </header>

        {/* ───── LEFT SIDEBAR ───── */}
        <div className="sidebar-left">
          {/* Big stat */}
          <div className="panel">
            <div className="big-stat">
              <div className="big-stat__number">{opsSummary ? opsSummary.totalEvents.toLocaleString() : messageCount.toLocaleString()}</div>
              <div className="big-stat__label">Runtime Events</div>
            </div>
            <div className="stat-row">
              <span className="stat-row__icon">🛠</span>
              <span className="stat-row__label">Tools Available</span>
              <span className="stat-row__value">18</span>
            </div>
            <div className="stat-row">
              <span className="stat-row__icon">⚡</span>
              <span className="stat-row__label">p95 Latency</span>
              <span className="stat-row__value">{opsSummary ? `${opsSummary.p95LatencyMs}ms` : "--"}</span>
            </div>
            <div className="stat-row">
              <span className="stat-row__icon">❌</span>
              <span className="stat-row__label">Errors (1h)</span>
              <span className="stat-row__value">{opsSummary ? opsSummary.errorCount : "--"}</span>
            </div>
            <div className="stat-row">
              <span className="stat-row__icon">🧠</span>
              <span className="stat-row__label">Memory 2.0</span>
              <span className="stat-row__value" style={{ color: "var(--green)" }}>
                {opsSummary ? "ACTIVE" : "BOOTING"}
              </span>
            </div>
          </div>

          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">Top Failures</span>
              <div className="panel__title-line" />
            </div>
            {opsLoading && <div className="user-info__value">Loading...</div>}
            {!opsLoading && (!opsSummary || opsSummary.topFailures.length === 0) && (
              <div className="user-info__value" style={{ color: "var(--green)" }}>No critical failures</div>
            )}
            {opsSummary?.topFailures.map((f) => (
              <div className="user-info__row" key={`${f.component}-${f.event_type}`}>
                <span className="user-info__label">{f.component}.{f.event_type}</span>
                <span className="user-info__value">{f.count}</span>
              </div>
            ))}
          </div>

          {/* Capabilities */}
          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">Capabilities</span>
              <div className="panel__title-line" />
            </div>
            <div className="bar-indicator">
              <span className="bar-indicator__label">System</span>
              <div className="bar-indicator__track">
                <div className="bar-indicator__fill" style={{ inlineSize: "85%" }} />
              </div>
              <span className="bar-indicator__value">8</span>
            </div>
            <div className="bar-indicator">
              <span className="bar-indicator__label">Utility</span>
              <div className="bar-indicator__track">
                <div className="bar-indicator__fill" style={{ inlineSize: "60%" }} />
              </div>
              <span className="bar-indicator__value">5</span>
            </div>
            <div className="bar-indicator">
              <span className="bar-indicator__label">Memory</span>
              <div className="bar-indicator__track">
                <div className="bar-indicator__fill" style={{ inlineSize: "45%" }} />
              </div>
              <span className="bar-indicator__value">4</span>
            </div>
            <div className="bar-indicator">
              <span className="bar-indicator__label">Comms</span>
              <div className="bar-indicator__track">
                <div className="bar-indicator__fill" style={{ inlineSize: "35%" }} />
              </div>
              <span className="bar-indicator__value">3</span>
            </div>
            <div className="bar-indicator">
              <span className="bar-indicator__label">UI Auto</span>
              <div className="bar-indicator__track">
                <div className="bar-indicator__fill" style={{ inlineSize: "30%" }} />
              </div>
              <span className="bar-indicator__value">3</span>
            </div>
          </div>

          {/* Activity sparkline */}
          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">Activity</span>
              <div className="panel__title-line" />
            </div>
            <div className="sparkline">
              {sparkData.current.map((v, i) => (
                <div
                  key={i}
                  className="sparkline__bar"
                  style={{ blockSize: `${v * 100}%` }}
                />
              ))}
            </div>
          </div>

          {/* Tool distribution donut */}
          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">Tool Distribution</span>
              <div className="panel__title-line" />
            </div>
            <div className="donut-row">
              <div
                className="donut-chart"
                style={{
                  background: `conic-gradient(
                    #006fff 0deg 126deg,
                    #00d4ff 126deg 216deg,
                    #7c3aed 216deg 270deg,
                    #00e676 270deg 324deg,
                    #ffb300 324deg 360deg
                  )`,
                }}
              >
                <div className="donut-chart__center">
                  <span className="donut-chart__number">18</span>
                  <span className="donut-chart__label">Tools</span>
                </div>
              </div>
              <div className="donut-legend">
                <div className="donut-legend__item">
                  <div className="donut-legend__dot" style={{ background: "#006fff" }} />
                  <span>System</span>
                  <span className="donut-legend__value">35%</span>
                </div>
                <div className="donut-legend__item">
                  <div className="donut-legend__dot" style={{ background: "#00d4ff" }} />
                  <span>Utility</span>
                  <span className="donut-legend__value">25%</span>
                </div>
                <div className="donut-legend__item">
                  <div className="donut-legend__dot" style={{ background: "#7c3aed" }} />
                  <span>Memory</span>
                  <span className="donut-legend__value">15%</span>
                </div>
                <div className="donut-legend__item">
                  <div className="donut-legend__dot" style={{ background: "#00e676" }} />
                  <span>Comms</span>
                  <span className="donut-legend__value">15%</span>
                </div>
                <div className="donut-legend__item">
                  <div className="donut-legend__dot" style={{ background: "#ffb300" }} />
                  <span>UI</span>
                  <span className="donut-legend__value">10%</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* ───── CENTER — Globe + Chat + Input ───── */}
        <div className="center-area">
          <div className="globe-zone">
            <GlobeOrb state={agentState} />
          </div>

          {/* Chat */}
          <div className="chat-panel" ref={chatRef}>
            <div className="chat-panel__header">Live Transcript</div>
            {messages.length === 0 && (
              <div style={{ fontSize: "11px", color: "var(--text-muted)", fontStyle: "italic" }}>
                Awaiting communication...
              </div>
            )}
            {messages.map((msg) => (
              <div className="chat-message" key={msg.id}>
                <span className={`chat-message__role chat-message__role--${msg.role}`}>
                  {msg.role === "user" ? "YOU" : "ADASHI"}
                </span>
                <span className="chat-message__text">{msg.text}</span>
              </div>
            ))}
          </div>

          {/* Text input */}
          <div className="text-input-bar">
            <input
              className="text-input-bar__input"
              type="text"
              placeholder="Type a message to Adashi..."
              value={textInput}
              onChange={(e) => setTextInput(e.target.value)}
              onKeyDown={onKeyDown}
              disabled={isSending}
              id="text-input"
              autoComplete="off"
            />
            <button
              className={`text-input-bar__send ${textInput.trim() ? "text-input-bar__send--active" : ""}`}
              onClick={sendText}
              disabled={!textInput.trim() || isSending}
              id="send-button"
            >
              {isSending ? (
                <div className="text-input-bar__spinner" />
              ) : (
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <line x1="22" y1="2" x2="11" y2="13" />
                  <polygon points="22 2 15 22 11 13 2 9 22 2" />
                </svg>
              )}
            </button>
          </div>
        </div>

        {/* ───── RIGHT SIDEBAR ───── */}
        <div className="sidebar-right">
          {/* User */}
          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">User</span>
              <div className="panel__title-line" />
            </div>
            <div className="user-info">
              <div className="user-info__row">
                <span className="user-info__label">Name</span>
                <span className="user-info__value">Boss</span>
              </div>
              <div className="user-info__row">
                <span className="user-info__label">Status</span>
                <span className="user-info__value" style={{ color: "var(--green)" }}>Connected</span>
              </div>
              <div className="user-info__row">
                <span className="user-info__label">Agent</span>
                <span className="user-info__value">Gemini 2.5 Flash</span>
              </div>
            </div>
          </div>

          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">Predictive Assistant</span>
              <div className="panel__title-line" />
            </div>
            {opsSummary?.suggestedActions?.length ? (
              opsSummary.suggestedActions.map((a) => (
                <div key={a.id} style={{ borderBlockEnd: "1px solid var(--border-dim)", padding: "8px 0" }}>
                  <div className="user-info__row">
                    <span className="user-info__label">{a.action_type}</span>
                    <span className="user-info__value">{Math.round(a.confidence * 100)}%</span>
                  </div>
                  <div style={{ fontSize: "10px", color: "var(--text-secondary)", marginBlockEnd: "6px" }}>{a.reason}</div>
                  <div style={{ display: "flex", gap: "6px" }}>
                    <button className="toggle-btn" onClick={() => updateSuggestedAction(a.id, "accepted")}>Accept</button>
                    <button className="toggle-btn" onClick={() => updateSuggestedAction(a.id, "dismissed")}>Dismiss</button>
                  </div>
                </div>
              ))
            ) : (
              <div className="user-info__value">No suggestions yet</div>
            )}
          </div>

          {/* Screen */}
          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">Screen</span>
              <div className="panel__title-line" />
              <button
                className={`toggle-btn ${screenSharing ? "toggle-btn--active" : ""}`}
                onClick={toggleScreenShare}
                id="screen-share-toggle"
              >
                {screenSharing ? "⏹" : "🖥"}
              </button>
            </div>
            <div className="screen-preview">
              {screenSharing ? (
                <ScreenSharePreview />
              ) : (
                <div className="screen-preview__placeholder">
                  Click to share your screen
                </div>
              )}
            </div>
            <div className="user-info" style={{ marginBlockStart: "8px" }}>
              <div className="user-info__row">
                <span className="user-info__label">Detected App</span>
                <span className="user-info__value">{opsSummary?.latestScreenContext?.app_name || "--"}</span>
              </div>
              <div className="user-info__row">
                <span className="user-info__label">Confidence</span>
                <span className="user-info__value">
                  {opsSummary?.latestScreenContext?.confidence != null
                    ? `${Math.round((opsSummary.latestScreenContext.confidence || 0) * 100)}%`
                    : "--"}
                </span>
              </div>
            </div>
          </div>

          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">Skill Marketplace</span>
              <div className="panel__title-line" />
            </div>
            {opsSummary?.skills?.map((skill) => (
              <div className="user-info__row" key={skill.skill_id}>
                <span className="user-info__label">{skill.name}</span>
                <button
                  className={`toggle-btn ${skill.enabled ? "toggle-btn--active" : ""}`}
                  onClick={() => updateSkill(skill.skill_id, !skill.enabled)}
                >
                  {skill.enabled ? "ON" : "OFF"}
                </button>
              </div>
            ))}
          </div>

          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">Memory 2.0</span>
              <div className="panel__title-line" />
            </div>
            {opsSummary?.memoryEntityStats?.length ? (
              opsSummary.memoryEntityStats.map((m) => (
                <div className="user-info__row" key={m.entity_type}>
                  <span className="user-info__label">{m.entity_type}</span>
                  <span className="user-info__value">{m.count}</span>
                </div>
              ))
            ) : (
              <div className="user-info__value">No entities stored yet</div>
            )}
          </div>

          {/* Camera */}
          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">Camera</span>
              <div className="panel__title-line" />
              <button
                className={`toggle-btn ${cameraEnabled ? "toggle-btn--active" : ""}`}
                onClick={toggleCamera}
                id="camera-toggle"
              >
                🎥
              </button>
            </div>
            {camDevices.length > 0 && (
              <select
                className="device-select"
                value={selectedCam}
                onChange={(e) => setSelectedCam(e.target.value)}
                style={{ marginBlockEnd: "8px" }}
                id="camera-device-select"
              >
                {camDevices.map((d) => (
                  <option key={d.deviceId} value={d.deviceId}>
                    {d.label || `Camera ${d.deviceId.slice(0, 8)}`}
                  </option>
                ))}
              </select>
            )}
            <div className="camera-preview">
              {cameraEnabled ? (
                <CameraPreview />
              ) : (
                <div className="camera-preview__placeholder">
                  <div className="camera-preview__spinner" />
                  <span>Camera off</span>
                </div>
              )}
            </div>
          </div>

          {/* Microphone */}
          <div className="panel">
            <div className="panel__title">
              <div className="panel__title-indicator" />
              <span className="panel__title-text">Microphone</span>
              <div className="panel__title-line" />
              <button className="toggle-btn toggle-btn--active" id="mic-indicator">
                🎙️
              </button>
            </div>
            {micDevices.length > 0 && (
              <select
                className="device-select"
                value={selectedMic}
                onChange={(e) => setSelectedMic(e.target.value)}
                style={{ marginBlockEnd: "8px" }}
                id="mic-device-select"
              >
                {micDevices.map((d) => (
                  <option key={d.deviceId} value={d.deviceId}>
                    {d.label || `Mic ${d.deviceId.slice(0, 8)}`}
                  </option>
                ))}
              </select>
            )}
            <AudioVisualizer stream={micStream} barCount={32} />
          </div>
        </div>
      </div>
    </>
  );
}

/* ═══════════════════════════════════════════════════════════════
   SCREEN SHARE PREVIEW
   ═══════════════════════════════════════════════════════════════ */

function ScreenSharePreview() {
  const tracks = useTracks([Track.Source.ScreenShare], { onlySubscribed: false });
  const videoRef = useRef<HTMLVideoElement>(null);
  const t = tracks.find((trackInfo) => trackInfo.participant instanceof LocalParticipant);

  useEffect(() => {
    if (videoRef.current && t?.publication?.track) {
      const mt = t.publication.track.mediaStreamTrack;
      if (mt) videoRef.current.srcObject = new MediaStream([mt]);
    }
  }, [t]);

  if (!t) return <div className="screen-preview__placeholder">Starting...</div>;
  return <video ref={videoRef} autoPlay muted style={{ inlineSize: "100%", blockSize: "100%", objectFit: "contain" }} />;
}

/* ═══════════════════════════════════════════════════════════════
   CAMERA PREVIEW
   ═══════════════════════════════════════════════════════════════ */

function CameraPreview() {
  const tracks = useTracks([Track.Source.Camera], { onlySubscribed: false });
  const videoRef = useRef<HTMLVideoElement>(null);
  const t = tracks.find((trackInfo) => trackInfo.participant instanceof LocalParticipant);

  useEffect(() => {
    if (videoRef.current && t?.publication?.track) {
      const mt = t.publication.track.mediaStreamTrack;
      if (mt) videoRef.current.srcObject = new MediaStream([mt]);
    }
  }, [t]);

  if (!t) {
    return (
      <div className="camera-preview__placeholder">
        <div className="camera-preview__spinner" />
        <span>Starting...</span>
      </div>
    );
  }
  return <video ref={videoRef} autoPlay muted style={{ inlineSize: "100%", blockSize: "100%", objectFit: "cover", transform: "scaleX(-1)" }} />;
}
