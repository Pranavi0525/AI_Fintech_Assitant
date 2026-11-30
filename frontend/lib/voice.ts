"use client";
import { useCallback, useEffect, useRef, useState } from "react";

/* Minimal typings for the browser Web Speech API (not in lib.dom for all TS versions). */
type SRResult = { 0: { transcript: string }; isFinal: boolean };
type SREvent = { results: ArrayLike<SRResult> };
interface SRInstance {
  lang: string; interimResults: boolean; continuous: boolean;
  onresult: ((e: SREvent) => void) | null; onerror: ((e: { error: string }) => void) | null; onend: (() => void) | null;
  start(): void; stop(): void;
}
type SRCtor = new () => SRInstance;

function getCtor(): SRCtor | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: SRCtor; webkitSpeechRecognition?: SRCtor };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

/** Speech to text (Chrome/Edge). `supported` is false elsewhere so the UI can show a fallback message. */
export function useSpeechInput(onText: (text: string) => void) {
  const [supported, setSupported] = useState(false);
  const [listening, setListening] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rec = useRef<SRInstance | null>(null);

  useEffect(() => { setSupported(getCtor() !== null); }, []);

  const start = useCallback(() => {
    const Ctor = getCtor();
    if (!Ctor) return;
    setError(null);
    const r = new Ctor();
    r.lang = "en-IN"; r.interimResults = false; r.continuous = false;
    r.onresult = (e) => {
      let text = "";
      for (let i = 0; i < e.results.length; i++) text += e.results[i][0].transcript;
      if (text.trim()) onText(text.trim());
    };
    r.onerror = (e) => setError(e.error === "not-allowed" ? "Microphone permission was denied." : `Voice input error: ${e.error}`);
    r.onend = () => setListening(false);
    rec.current = r;
    setListening(true);
    try { r.start(); } catch { setListening(false); }
  }, [onText]);

  const stop = useCallback(() => { rec.current?.stop(); setListening(false); }, []);
  return { supported, listening, error, start, stop };
}

/** Text to speech via the browser's speechSynthesis (no external service). */
export function useSpeechOutput() {
  const [supported, setSupported] = useState(false);
  const [enabled, setEnabled] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  useEffect(() => { setSupported(typeof window !== "undefined" && "speechSynthesis" in window); }, []);

  const speak = useCallback((text: string) => {
    if (!supported || !enabled) return;
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text.replace(/\[\d+\]/g, "").slice(0, 600));
    u.lang = "en-IN";
    u.onstart = () => setSpeaking(true);
    u.onend = () => setSpeaking(false);
    u.onerror = () => setSpeaking(false);
    window.speechSynthesis.speak(u);
  }, [supported, enabled]);

  const stop = useCallback(() => { if (supported) window.speechSynthesis.cancel(); setSpeaking(false); }, [supported]);
  useEffect(() => { if (!enabled) stop(); }, [enabled, stop]);
  return { supported, enabled, setEnabled, speaking, speak, stop };
}
