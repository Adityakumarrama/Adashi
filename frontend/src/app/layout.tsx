import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ADASHI — Advanced AI Assistant",
  description:
    "Jarvis-class personal AI assistant with real-time voice, vision, and system control capabilities. Built by Aditya.",
  icons: { icon: "/favicon.ico" },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
