"use client";
import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { useSession } from "@/lib/session";

export default function Home() {
  const { ready, token } = useSession();
  const router = useRouter();
  useEffect(() => { if (ready) router.replace(token ? "/dashboard" : "/login"); }, [ready, token, router]);
  return <p role="status" className="text-sm text-muted">Loading…</p>;
}
