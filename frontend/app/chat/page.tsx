"use client";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, ChatReply } from "@/lib/api";
import { useRequireLogin } from "@/lib/session";
import { useSpeechInput, useSpeechOutput } from "@/lib/voice";
import { Avatar } from "@/components/Avatar";
import { CardView, Citations } from "@/components/ChatCards";
import { ErrorNote } from "@/components/ui";

type Msg = { role: "user" | "assistant"; text: string; reply?: ChatReply };

const SUGGESTIONS = [
  "What is KYC?",
  "How can I save more?",
  "Is paying 90000 rupees to Offshore Demo Ltd safe?",
  "Send 500 to Ravi",
  "Which fund should I invest in?",
  "Any bills due this week?",
  "If I take a 10 lakh loan at 9% for 5 years, what is my EMI?",
  "What about 8%?",
  "How much did I spend on groceries last month?",
  "Compare this month with last month",
];

export default function ChatPage() {
  const { token, ready, onError } = useRequireLogin();
  const [msgs, setMsgs] = useState<Msg[]>([{
    role: "assistant",
    text: "Hi! Ask me about banking and investing topics (with sources), your spending, whether a payment looks safe, bills, or an educational investment allocation. I never move money from chat text.",
  }]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const out = useSpeechOutput();
  const onVoice = useCallback((t: string) => setInput(t), []);
  const mic = useSpeechInput(onVoice);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs, busy]);

  async function send(text: string) {
    const message = text.trim();
    if (!message || busy) return;
    setInput(""); setError(null); setBusy(true);
    const history = msgs.slice(-10).map((m) => ({ role: m.role, content: m.text }));
    setMsgs((m) => [...m, { role: "user", text: message }]);
    try {
      let reply: ChatReply;
      try {
        // LangGraph agent: same rules as /chat, plus per-user memory and a visible step trace.
        reply = await api("/chat/agent", { token, body: { message }, timeoutMs: 180_000 });
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) reply = await api("/chat", { token, body: { message, history }, timeoutMs: 180_000 });
        else throw e;
      }
      setMsgs((m) => [...m, { role: "assistant", text: reply.reply_text, reply }]);
      out.speak(reply.reply_text);
    } catch (e) {
      if (!onError(e)) setError(e);
    } finally { setBusy(false); }
  }

  function submit(e: FormEvent) { e.preventDefault(); void send(input); }

  async function forgetMemory() {
    try {
      await api("/chat/agent/history", { token, method: "DELETE" });
      setMsgs((m) => [...m, { role: "assistant", text: "Done. I have deleted my memory of our earlier conversation." }]);
    } catch (e) { if (!onError(e)) setError(e); }
  }
  if (!ready || !token) return <p role="status" className="text-sm text-muted">Loading…</p>;

  return (
    <div className="grid gap-4 md:grid-cols-[auto_1fr]">
      <aside className="flex items-center gap-3 md:flex-col md:items-start" aria-label="Assistant">
        <Avatar speaking={out.speaking} />
        <div className="space-y-2 text-sm">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={out.enabled} disabled={!out.supported} onChange={(e) => out.setEnabled(e.target.checked)} />
            Read replies aloud
          </label>
          {!out.supported && <p className="text-xs text-muted">Speech output is not supported in this browser.</p>}
          <button className="btn-ghost" onClick={forgetMemory} title="Delete what the assistant remembers about your earlier chats">Clear chat memory</button>
        </div>
      </aside>

      <section className="space-y-3" aria-label="Chat">
        <h1 className="h1">Chat</h1>
        <div className="card max-h-[60vh] min-h-[40vh] space-y-4 overflow-y-auto" role="log" aria-live="polite" aria-label="Conversation">
          {msgs.map((m, i) => (
            <div key={i} className={m.role === "user" ? "text-right" : ""}>
              <div className={`inline-block max-w-full rounded-xl px-3 py-2 text-left text-sm ${m.role === "user" ? "bg-brand text-brand-ink" : "border border-line bg-bg"}`}>
                <p className="whitespace-pre-wrap">{m.text}</p>
              </div>
              {m.reply && (
                <div className="mt-2 space-y-2 text-left">
                  <p className="text-xs text-muted">
                    <span className="chip">module: {m.reply.module}</span>{" "}
                    {m.reply.modules_used && m.reply.modules_used.length > 1 && <span className="chip">used: {m.reply.modules_used.join(" + ")}</span>}
                  </p>
                  {m.reply.requires_login && <p className="text-sm text-warn">Please log in again.</p>}
                  {m.reply.cards.map((c, j) => <CardView key={j} card={c} token={token} />)}
                  <Citations items={m.reply.citations} />
                  {m.reply.agent && (
                    <details className="text-xs text-muted">
                      <summary className="cursor-pointer">How I answered (LangGraph steps)</summary>
                      <p className="mt-1" aria-label="Agent steps">{m.reply.agent.trace.join(" → ")}</p>
                      <p>Numbers checked against the data: {m.reply.agent.validation?.status ?? "n/a"}
                        {typeof m.reply.agent.validation?.checked === "number" ? ` (${m.reply.agent.validation.checked} figures)` : ""}. Memory: {m.reply.agent.memory}.</p>
                    </details>
                  )}
                  <p className="text-xs text-muted">{m.reply.disclaimer}</p>
                </div>
              )}
            </div>
          ))}
          {busy && <p role="status" className="text-sm text-muted">Thinking… (the knowledge module can take up to a minute when its model is cold)</p>}
          <div ref={endRef} />
        </div>
        <ErrorNote error={error} />
        <div className="flex flex-wrap gap-2" aria-label="Suggested questions">
          {SUGGESTIONS.map((s) => <button key={s} className="chip hover:bg-bg" onClick={() => send(s)} disabled={busy}>{s}</button>)}
        </div>
        <form onSubmit={submit} className="flex gap-2" aria-label="Send a message">
          <label htmlFor="msg" className="sr-only">Your message</label>
          <input id="msg" className="input" value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask something…" maxLength={1000} autoComplete="off" />
          <button type="button" className="btn-ghost" onClick={mic.listening ? mic.stop : mic.start} disabled={!mic.supported}
            aria-pressed={mic.listening} title={mic.supported ? "Speak your question" : "Voice input is not supported in this browser (use Chrome or Edge)"}>
            {mic.listening ? "Stop" : "🎤 Speak"}
          </button>
          <button className="btn-primary" disabled={busy || !input.trim()}>Send</button>
        </form>
        {!mic.supported && <p className="text-xs text-muted">Voice input needs a browser with the Web Speech API (Chrome or Edge). Typing works everywhere.</p>}
        {mic.error && <p role="alert" className="text-xs text-bad">{mic.error}</p>}
      </section>
    </div>
  );
}
