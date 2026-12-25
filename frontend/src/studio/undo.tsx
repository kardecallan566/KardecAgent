import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

type Point = { id: string; task: string; created: number; files: string[] };

export function UndoPanel({ busy, online }: { busy: boolean; online: boolean }) {
  const [points, setPoints] = useState<Point[]>([]);
  const [status, setStatus] = useState("");
  const [confirming, setConfirming] = useState("");
  function send(type: string, payload: Record<string, unknown>) {
    void invoke("send_runtime_command", { message: { type, schema_version: 1, command_id: crypto.randomUUID(), payload } })
      .catch(error => setStatus(String(error)));
  }
  useEffect(() => {
    const unlisten = listen<Record<string, any>>("runtime-message", event => {
      if (event.payload.type !== "checkpoint.response") return;
      const data = event.payload.payload || {};
      if (data.points) setPoints(data.points);
      setStatus(data.message || "");
    });
    return () => { void unlisten.then(stop => stop()); };
  }, []);
  // A lista muda quando uma tarefa termina.
  useEffect(() => { if (online && !busy) send("checkpoint.list", {}); }, [online, busy]);
  if (!points.length && !status) return null;
  return <details className="studio-undo">
    <summary>Desfazer tarefas ({points.length})</summary>
    {points.map(point => <div key={point.id}>
      <strong title={point.files.join("\n")}>{point.task}</strong>
      <small>{new Date(point.created * 1000).toLocaleString()} · {point.files.join(", ")}</small>
      <div className="studio-actions">
        {confirming === point.id
          ? <><button type="button" disabled={busy} onClick={() => { setConfirming(""); send("checkpoint.restore", { id: point.id }); }}>Confirmar: restaurar {point.files.length} arquivo(s)</button><button type="button" onClick={() => setConfirming("")}>Cancelar</button></>
          : <button type="button" disabled={busy} onClick={() => setConfirming(point.id)}>Desfazer</button>}
      </div>
    </div>)}
    <p className="studio-hint">Vale para arquivos editados pelo agente. Comandos e operações Git não são desfeitos.</p>
    {status && <p className="studio-hint" role="status">{status}</p>}
  </details>;
}
