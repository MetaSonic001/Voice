"use client";

// The engine test moved into the Testing page (ADR 0039): old links land on its voice-engine runs.
import { useRouter } from "next/navigation";
import { useEffect } from "react";

export default function VoiceTestMoved() {
  const router = useRouter();
  useEffect(() => router.replace("/testing?suite=voice-engine"), [router]);
  return <p className="p-6 text-sm text-muted-foreground">The engine test is now on the Testing page. Opening it…</p>;
}
