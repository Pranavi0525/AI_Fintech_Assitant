"use client";
import { useEffect, useState } from "react";
import { api, Json } from "@/lib/api";

const ORDER = ["fraud", "budget", "investments", "assistant", "payments"];

export default function StatusStrip() {
  const [mods, setMods] = useState<Record<string, string> | null>(null);
  const [gateway, setGateway] = useState(true);

  useEffect(() => {
    let stop = false;
    async function poll() {
      try {
        const h: Json = await api("/health");
        if (!stop) { setMods(h.modules ?? {}); setGateway(true); }
      } catch { if (!stop) { setGateway(false); setMods(null); } }
    }
    poll();
    const id = setInterval(poll, 15000);
    return () => { stop = true; clearInterval(id); };
  }, []);

  const dot = (on: boolean) => <span className={`mr-1 inline-block h-2 w-2 rounded-full ${on ? "bg-green-500" : "bg-red-500"}`} />;
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 border-b border-slate-200 bg-white px-4 py-1 text-xs text-slate-600" aria-label="Service status">
      <span>{dot(gateway)}gateway</span>
      {ORDER.map((m) => <span key={m}>{dot(mods?.[m] === "online")}{m}</span>)}
    </div>
  );
}
