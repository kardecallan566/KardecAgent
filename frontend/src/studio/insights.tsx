import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { Database, LayoutDashboard } from "lucide-react";

/** Envia um pedido de leitura ao núcleo e entrega a resposta pelo tipo. */
export function useCore(onReply: (kind: string, data: any) => void) {
  const handler = useRef(onReply);
  handler.current = onReply;
  const mine = useRef(new Set<string>());
  useEffect(() => {
    const unlisten = listen<any>("runtime-message", ({ payload }) => {
      if (payload.type === "insights.response" && mine.current.delete(payload.command_id)) handler.current(payload.payload.kind, payload.payload.data);
    });
    return () => { void unlisten.then(stop => stop()); };
  }, []);
  return (type: string, body: Record<string, unknown> = {}) => {
    const id = crypto.randomUUID();
    mine.current.add(id);
    void invoke("send_runtime_command", { message: { type, schema_version: 1, command_id: id, payload: body } })
      .catch(error => handler.current("error", String(error)));
  };
}

function Panel({ title, note, onClose, children }: { title: string; note: string; onClose: () => void; children: ReactNode }) {
  return createPortal(<div className="studio-eval" role="dialog" aria-label={title}><div className="studio-eval-box">
    <header><strong>{title}</strong><span>{note}</span><button type="button" onClick={onClose} aria-label="Fechar">×</button></header>{children}
  </div></div>, document.body);
}

export function DashboardLauncher({ online, tasks }: { online: boolean; tasks: Array<{ status: string }> }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<any>(null);
  const [note, setNote] = useState("");
  const send = useCore((kind, reply) => { if (kind === "dashboard") { setData(reply); setNote(""); } else setNote(String(reply)); });
  function show() {
    setOpen(true);
    if (online) { setNote("Calculando…"); send("insights.dashboard"); } else setNote("Inicie o núcleo para ver os dados do projeto.");
  }
  const most = Math.max(1, ...(data?.languages || []).map((item: any) => item.lines));
  const states = tasks.reduce<Record<string, number>>((all, task) => ({ ...all, [task.status]: (all[task.status] || 0) + 1 }), {});
  return <>
    <button type="button" className="rail-button" title="Painel do projeto" onClick={show}><LayoutDashboard /></button>
    {open && <Panel title="Painel do projeto" note={note} onClose={() => setOpen(false)}>
      {data && <div className="studio-dash">
        <section><h4>Linguagens</h4>{data.languages.map((item: any) => <div key={item.name} className="studio-bar">
          <span>{item.name}</span><i style={{ width: `${Math.max(2, 100 * item.lines / most)}%` }} /><small>{item.lines} linhas · {item.files} arquivos</small></div>)}
          {!data.languages.length && <p className="studio-hint">Nenhum código encontrado.</p>}</section>
        <section><h4>Projeto</h4><p>Tipo: {data.kind}</p>
          {Object.entries(data.commands).map(([name, command]) => <p key={name}>{name}: <code>{String(command)}</code></p>)}
          <p>Bancos SQLite: {data.databases.length}</p><p>Pontos para desfazer: {data.restore_points}</p></section>
        <section><h4>Git</h4>{data.git ? <><p>{data.git.changes} arquivo(s) alterado(s)</p><pre>{data.git.commits.join("\n")}</pre></> : <p className="studio-hint">Sem repositório Git.</p>}</section>
        <section><h4>Histórico do projeto</h4>{(data.history || []).map((item: any) => <p key={item.at} title={item.files.join("\n")}>
          <small>{new Date(item.at * 1000).toLocaleString()} · {item.status}</small><br />{item.task}</p>)}
          {!data.history?.length && <p className="studio-hint">Nenhuma tarefa registrada ainda.</p>}</section>
        <section><h4>Tarefas do agente nesta sessão</h4>{Object.entries(states).map(([name, total]) => <p key={name}>{name}: {total}</p>)}
          {!tasks.length && <p className="studio-hint">Nenhuma tarefa ainda.</p>}</section>
      </div>}
    </Panel>}
  </>;
}

export function DatabaseLauncher({ online, onAsk }: { online: boolean; onAsk: (text: string) => void }) {
  const [open, setOpen] = useState(false);
  const [files, setFiles] = useState<string[]>([]);
  const [path, setPath] = useState("");
  const [tables, setTables] = useState<Array<{ name: string; type: string; columns: string[] }>>([]);
  const [sql, setSql] = useState("");
  const [result, setResult] = useState<{ columns: string[]; rows: unknown[][]; truncated: boolean } | null>(null);
  const [note, setNote] = useState("");
  const send = useCore((kind, data) => {
    setNote("");
    if (kind === "databases") { setFiles(data); if (!data.length) setNote("Nenhum arquivo .db, .sqlite ou .sqlite3 no projeto."); }
    else if (kind === "schema") setTables(data);
    else if (kind === "rows") setResult(data);
    else setNote(String(data));
  });
  function show() {
    setOpen(true); setPath(""); setTables([]); setResult(null);
    if (online) send("insights.db.list"); else setNote("Inicie o núcleo para abrir bancos.");
  }
  function choose(file: string) { setPath(file); setTables([]); setResult(null); if (file) send("insights.db.schema", { path: file }); }
  function run(statement: string) { setSql(statement); setResult(null); send("insights.db.query", { path, sql: statement }); }
  return <>
    <button type="button" className="rail-button" title="Banco de dados" onClick={show}><Database /></button>
    {open && <Panel title="Banco de dados (somente leitura)" note={note} onClose={() => setOpen(false)}>
      <div className="studio-eval-body">
        <section>
          <select className="studio-search" aria-label="Arquivo do banco" value={path} onChange={event => choose(event.target.value)}>
            <option value="">Escolha um banco…</option>{files.map(file => <option key={file}>{file}</option>)}
          </select>
          {tables.map(table => <details key={table.name}><summary>{table.name} <small>{table.type}</small></summary>
            <p className="studio-hint">{table.columns.join(", ")}</p>
            <div className="studio-actions"><button type="button" onClick={() => run(`SELECT * FROM "${table.name.replace(/"/g, '""')}" LIMIT 100`)}>Ver dados</button></div></details>)}
        </section>
        <section>
          <textarea className="studio-code" rows={4} spellCheck={false} placeholder="SELECT ..." value={sql} onChange={event => setSql(event.target.value)} />
          <div className="studio-actions">
            <button type="button" disabled={!path || !sql.trim()} onClick={() => run(sql)}>Executar</button>
            <button type="button" disabled={!path} onClick={() => { setOpen(false); onAsk(`Analise o esquema do banco ${path} e `); }}>Perguntar ao agente</button>
          </div>
          {result && <><div className="studio-grid"><table><thead><tr>{result.columns.map((column, index) => <th key={index}>{column}</th>)}</tr></thead>
            <tbody>{result.rows.map((row, index) => <tr key={index}>{row.map((value, cell) => <td key={cell}>{value === null ? <em>NULL</em> : String(value)}</td>)}</tr>)}</tbody></table></div>
            <p className="studio-hint">{result.rows.length} linha(s){result.truncated ? " (limitado a 200)" : ""}</p></>}
        </section>
      </div>
    </Panel>}
  </>;
}
