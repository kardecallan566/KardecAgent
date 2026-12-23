import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";

export function SearchBox({ value, onChange, label }: { value: string; onChange: (value: string) => void; label: string }) {
  return <input className="studio-search" type="search" aria-label={label} placeholder={label} value={value} onChange={event => onChange(event.target.value)} />;
}

export function matches(query: string, ...fields: Array<string | undefined>): boolean {
  const needle = query.trim().toLowerCase();
  return !needle || fields.some(field => field?.toLowerCase().includes(needle));
}

export function FileFilter({ root, paths, onOpen }: { root: string; paths: string[]; onOpen: (path: string) => void }) {
  const [query, setQuery] = useState("");
  const relative = (path: string) => path.startsWith(root) ? path.slice(root.length).replace(/^[\\/]+/, "") : path;
  const found = query.trim() ? paths.filter(path => !path.endsWith("/") && matches(query, relative(path))).slice(0, 40) : [];
  return <div className="studio-file-filter">
    <SearchBox value={query} onChange={setQuery} label="Filtrar arquivos pelo nome" />
    {query.trim() && <div className="studio-file-results">
      {found.length ? found.map(path => <button type="button" key={path} title={relative(path)} onClick={() => { onOpen(path); setQuery(""); }}>{relative(path)}</button>) : <small>Nenhum arquivo encontrado</small>}
    </div>}
  </div>;
}

const EXAMPLE = `{
  "mcpServers": {
    "memoria": { "command": "npx", "args": ["-y", "@modelcontextprotocol/server-memory"] }
  }
}`;

export function McpEditor() {
  const [text, setText] = useState("");
  const [status, setStatus] = useState("");
  useEffect(() => {
    invoke<string>("read_mcp_config").then(setText).catch(error => setStatus(String(error)));
  }, []);
  async function save() {
    try { await invoke("write_mcp_config", { content: text }); setStatus("Salvo. Vale a partir da próxima tarefa."); }
    catch (error) { setStatus(String(error)); }
  }
  return <div className="settings-section">
    <div className="settings-section-title"><strong>Aplicativos MCP do agente</strong></div>
    <p className="studio-hint">Cada chamada pede sua aprovação. Adicione apenas programas em que você confia: eles rodam neste computador.</p>
    <textarea className="studio-code" rows={10} spellCheck={false} value={text} placeholder={EXAMPLE} onChange={event => { setText(event.target.value); setStatus(""); }} />
    <div className="settings-actions">
      <button type="button" className="settings-secondary" onClick={() => setText(EXAMPLE)} disabled={Boolean(text.trim())}>Usar exemplo</button>
      <button type="button" className="settings-primary" onClick={() => void save()} disabled={!text.trim()}>Salvar aplicativos</button>
    </div>
    {status && <p className="studio-hint" role="status">{status}</p>}
  </div>;
}

export function GitHubConnect({ onAsk }: { onAsk: (instruction: string) => void }) {
  const [token, setToken] = useState("");
  const [connected, setConnected] = useState(false);
  const [status, setStatus] = useState("");
  useEffect(() => {
    invoke<boolean>("github_token_saved").then(setConnected).catch(error => setStatus(String(error)));
  }, []);
  async function save(value: string) {
    try {
      await invoke("save_github_token", { token: value });
      setConnected(Boolean(value)); setToken(""); setStatus(value ? "Token salvo." : "Desconectado.");
    } catch (error) { setStatus(String(error)); }
  }
  return <div className="studio-github">
    <strong>{connected ? "GitHub conectado" : "Conectar ao GitHub"}</strong>
    {!connected && <>
      <p className="studio-hint">Crie um token em github.com/settings/tokens com acesso a Contents, Pull requests, Issues e Administration (para criar repositórios). Ele fica em texto simples em .kardecagent/github_token na sua pasta de usuário. Se você já usa “gh auth login”, não precisa de token.</p>
      <input className="studio-search" type="password" autoComplete="off" aria-label="Token do GitHub" placeholder="Cole o token" value={token} onChange={event => setToken(event.target.value)} />
    </>}
    <div className="studio-actions">
      {connected ? <button type="button" onClick={() => void save("")}>Desconectar</button> : <button type="button" disabled={!token.trim()} onClick={() => void save(token.trim())}>Salvar token</button>}
      <button type="button" onClick={() => onAsk("Crie um repositório privado no GitHub para este projeto, com README e .gitignore, e envie o código")}>Publicar projeto</button>
      <button type="button" onClick={() => onAsk("Crie uma branch, faça o commit das alterações com uma mensagem clara, envie e abra um pull request descrevendo o que mudou")}>Branch + PR</button>
    </div>
    {status && <p className="studio-hint" role="status">{status}</p>}
  </div>;
}
