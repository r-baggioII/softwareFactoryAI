"use client";

import Link from "next/link";
import { Room, RoomEvent, Track } from "livekit-client";
import { useEffect, useRef, useState } from "react";

import { Problem } from "@/components/ui";
import { api, type IntakeSession } from "@/lib/api";
import { useAuth } from "@/lib/auth";

/**
 * Spec §7.1 "Start call": a voice call with the intake (ADR 22). LiveKit carries the audio;
 * the transcript is the intake session's, which this page reads every two seconds.
 */
export default function Call() {
  const { session } = useAuth();
  const [repos, setRepos] = useState<string[]>([]);
  const [chat, setChat] = useState<IntakeSession | null>(null);
  const [status, setStatus] = useState<"idle" | "connecting" | "live" | "ended">("idle");
  const [error, setError] = useState<string | null>(null);
  const room = useRef<Room | null>(null);
  const audio = useRef<HTMLDivElement>(null);
  const token = session?.token;

  useEffect(() => {
    if (token) api.repositories(token).then(setRepos).catch(() => undefined);
  }, [token]);

  // The transcript: the intake session, as the call goes on.
  useEffect(() => {
    if (!token || !chat || status !== "live") return;
    let ending: ReturnType<typeof setTimeout> | undefined;
    const timer = setInterval(async () => {
      try {
        const fresh = await api.intake(token, chat.id);
        setChat(fresh);
        if (fresh.state === "confirmed") {
          clearInterval(timer);
          ending = setTimeout(() => {
            // hang up once the goodbye has played
            void room.current?.disconnect();
            room.current = null;
            setStatus("ended");
          }, 8000);
        }
      } catch {
        // keep the last transcript; the next poll may work
      }
    }, 2000);
    return () => {
      clearInterval(timer);
      clearTimeout(ending);
    };
  }, [token, chat, status]);

  useEffect(() => () => void room.current?.disconnect(), []);

  if (!token) return null;

  const start = async () => {
    setError(null);
    setStatus("connecting");
    try {
      const call = await api.startCall(token, repos[0] ?? "");
      setChat(call.session);
      const r = new Room({ adaptiveStream: true, dynacast: true });
      r.on(RoomEvent.TrackSubscribed, (track) => {
        if (track.kind === Track.Kind.Audio) audio.current?.appendChild(track.attach());
      });
      r.on(RoomEvent.Disconnected, () => setStatus("ended"));
      await r.connect(call.url, call.token);
      await r.localParticipant.setMicrophoneEnabled(true);
      room.current = r;
      setStatus("live");
    } catch (e) {
      setStatus("idle");
      setError(`No se pudo empezar la llamada: ${(e as Error).message}`);
    }
  };

  const hangUp = () => {
    void room.current?.disconnect();
    room.current = null;
    setStatus("ended");
  };

  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <h1 className="text-2xl font-semibold">Hablar con el asistente</h1>
      {status === "idle" && (
        <>
          <p className="text-zinc-600">
            Contale en voz alta qué querés cambiar. La llamada se transcribe para armar tu
            pedido; al final el asistente te lo lee para que lo confirmes.
          </p>
          <button onClick={start} disabled={repos.length === 0}
            className="rounded-lg bg-zinc-900 px-5 py-2 text-white disabled:opacity-50">
            Llamar
          </button>
        </>
      )}
      {status === "connecting" && <p className="text-zinc-500">Conectando…</p>}
      {status === "live" && (
        <div className="flex items-center gap-3">
          <span className="h-3 w-3 animate-pulse rounded-full bg-red-600" />
          <span>En llamada</span>
          <button onClick={hangUp} className="ml-auto rounded-lg border border-zinc-300 px-4 py-2 text-sm">
            Cortar
          </button>
        </div>
      )}
      <Problem message={error} />
      <div ref={audio} className="hidden" />
      {chat && (
        <div className="space-y-3 rounded-xl border border-zinc-200 bg-white p-4">
          {chat.messages.map((m, i) => (
            <div key={i} className={m.role === "client" ? "flex justify-end" : "flex"}>
              <p className={`max-w-[85%] whitespace-pre-line rounded-2xl px-4 py-2 ${
                m.role === "client" ? "bg-zinc-900 text-white" : "bg-zinc-100 text-zinc-900"}`}>
                {m.text}
              </p>
            </div>
          ))}
        </div>
      )}
      {chat?.state === "confirmed" && chat.workitem_id && (
        <Link href={`/workitems/${chat.workitem_id}`} className="inline-block rounded-lg bg-emerald-700 px-5 py-2 text-white">
          Ver el pedido
        </Link>
      )}
    </div>
  );
}
