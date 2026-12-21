"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { Problem } from "@/components/ui";
import { api, ApiError, type IntakeSession } from "@/lib/api";
import { useAuth } from "@/lib/auth";

/** A new request: a chat with the intake (ADR 19). The client's "yes" sends it to the team. */
export default function Intake() {
  const { session } = useAuth();
  const [repos, setRepos] = useState<string[]>([]);
  const [repo, setRepo] = useState("");
  const [chat, setChat] = useState<IntakeSession | null>(null);
  const [text, setText] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const token = session?.token;

  useEffect(() => {
    if (!token) return;
    api.repositories(token).then((r) => {
      setRepos(r);
      setRepo(r[0] ?? "");
    });
  }, [token]);
  useEffect(() => bottom.current?.scrollIntoView({ behavior: "smooth" }), [chat, waiting]);

  if (!token) return null;

  const start = async () => {
    setError(null);
    try {
      setChat((await api.startIntake(token, repo)).session);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const send = async (event: React.FormEvent) => {
    event.preventDefault();
    const said = text.trim();
    if (!chat || !said) return;
    setText("");
    setWaiting(true);
    setError(null);
    // Show the client's words at once; the agent's reply comes with the new session.
    setChat({ ...chat, messages: [...chat.messages, { role: "client", text: said }] });
    try {
      setChat((await api.say(token, chat.id, said)).session);
    } catch (e) {
      setChat(chat);
      setText(said);
      setError(
        e instanceof ApiError && e.status === 502
          ? "El asistente no respondió. Probá enviarlo de nuevo."
          : (e as Error).message,
      );
    } finally {
      setWaiting(false);
    }
  };

  if (chat === null) {
    return (
      <div className="mx-auto max-w-xl space-y-4">
        <h1 className="text-2xl font-semibold">Nuevo pedido</h1>
        <p className="text-zinc-600">
          Contale al asistente qué querés cambiar o qué problema encontraste. Te va a hacer
          algunas preguntas y, al final, te va a leer el pedido para que lo confirmes.
        </p>
        {repos.length > 1 && (
          <label className="block text-sm">
            Aplicación
            <select value={repo} onChange={(e) => setRepo(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-zinc-300 bg-white p-2">
              {repos.map((r) => <option key={r}>{r}</option>)}
            </select>
          </label>
        )}
        <button onClick={start} disabled={!repo}
          className="rounded-lg bg-zinc-900 px-5 py-2 text-white disabled:opacity-50">
          Empezar
        </button>
        <Problem message={error} />
      </div>
    );
  }

  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-4">
      <h1 className="text-2xl font-semibold">Nuevo pedido</h1>
      <div className="space-y-3 rounded-xl border border-zinc-200 bg-white p-4">
        {chat.messages.map((m, i) => (
          <div key={i} className={m.role === "client" ? "flex justify-end" : "flex"}>
            <p className={`max-w-[85%] whitespace-pre-line rounded-2xl px-4 py-2 ${
              m.role === "client" ? "bg-zinc-900 text-white" : "bg-zinc-100 text-zinc-900"}`}>
              {m.text}
            </p>
          </div>
        ))}
        {waiting && <p className="text-sm text-zinc-500">El asistente está escribiendo…</p>}
        <div ref={bottom} />
      </div>
      <Problem message={error} />
      {chat.state === "confirmed" && chat.workitem_id ? (
        <Link href={`/workitems/${chat.workitem_id}`}
          className="self-start rounded-lg bg-emerald-700 px-5 py-2 text-white">
          Ver el pedido
        </Link>
      ) : (
        <form onSubmit={send} className="flex gap-2">
          <input value={text} onChange={(e) => setText(e.target.value)} disabled={waiting}
            placeholder={chat.state === "proposed" ? "Respondé «sí» para enviarlo, o decime qué cambiar" : "Escribí tu respuesta"}
            className="flex-1 rounded-lg border border-zinc-300 bg-white px-3 py-2" autoFocus />
          <button disabled={waiting || !text.trim()}
            className="rounded-lg bg-zinc-900 px-5 py-2 text-white disabled:opacity-50">
            Enviar
          </button>
        </form>
      )}
    </div>
  );
}
