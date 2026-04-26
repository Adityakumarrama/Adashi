"use client";

import React, { useEffect, useRef, useState } from "react";

interface AudioVisualizerProps {
  /** Pass a MediaStream to visualize, or null when mic is off */
  stream: MediaStream | null;
  barCount?: number;
}

export default function AudioVisualizer({
  stream,
  barCount = 32,
}: AudioVisualizerProps) {
  const [bars, setBars] = useState<number[]>(new Array(barCount).fill(3));
  const analyserRef = useRef<AnalyserNode | null>(null);
  const animRef = useRef<number>(0);
  const contextRef = useRef<AudioContext | null>(null);

  useEffect(() => {
    if (!stream) {
      setBars(new Array(barCount).fill(3));
      return;
    }

    // Create audio context and analyser
    const audioContext = new AudioContext();
    audioContext.resume();
    contextRef.current = audioContext;
    const analyser = audioContext.createAnalyser();
    analyser.fftSize = 128;
    analyserRef.current = analyser;

    const source = audioContext.createMediaStreamSource(stream);
    source.connect(analyser);

    const dataArray = new Uint8Array(analyser.frequencyBinCount);

    const animate = () => {
      analyser.getByteFrequencyData(dataArray);

      // Map frequency data to bar heights
      const step = Math.floor(dataArray.length / barCount);
      const newBars: number[] = [];
      for (let i = 0; i < barCount; i++) {
        const value = dataArray[i * step] || 0;
        // Scale to 3-40px range
        newBars.push(Math.max(3, (value / 255) * 40));
      }
      setBars(newBars);

      animRef.current = requestAnimationFrame(animate);
    };

    animate();

    return () => {
      cancelAnimationFrame(animRef.current);
      source.disconnect();
      audioContext.close();
    };
  }, [stream, barCount]);

  return (
    <div className="audio-visualizer">
      {bars.map((height, i) => (
        <div
          key={i}
          className={`audio-bar ${height > 5 ? "audio-bar--active" : ""}`}
          style={{ height: `${height}px` }}
        />
      ))}
    </div>
  );
}
