import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { useCore } from "./insights";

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

// Versões fixadas: o que roda no seu computador não muda sem você pedir.
const CATALOG = [
  { id: "navegador", name: "Navegador (Playwright)", about: "Abre páginas, clica e testa telas.", pack: "@playwright/mcp@0.0.87" },
  { id: "documentacao", name: "Documentação (Context7)", about: "Consulta documentação de bibliotecas. Envia a pesquisa pela internet.", pack: "@upstash/context7-mcp@4.9.9" },
  { id: "memoria", name: "Memória", about: "Guarda fatos entre tarefas, neste computador.", pack: "@modelcontextprotocol/server-memory@2.2.3" },
  { id: "raciocinio", name: "Raciocínio passo a passo", about: "Ajuda o modelo a dividir problemas.", pack: "@modelcontextprotocol/server-sequential-thinking@2.2.1" },
];

type Servers = Record<string, unknown>;
function readServers(text: string): Servers | null {
  try { return text.trim() ? JSON.parse(text).mcpServers || {} : {}; } catch { return null; }
}

export function McpEditor() {
  const [text, setText] = useState("");
  const [status, setStatus] = useState("");
  const send = useCore((kind, data) => setStatus(kind === "app"
    ? `${data.app} conectado: ${data.tools.map((tool: { name: string }) => tool.name).join(", ") || "sem ferramentas"}`
    : kind === "obscura" ? (data ? `Obscura encontrado em ${data}` : "Obscura não encontrado. Coloque o executável em .kardecagent/bin na sua pasta de usuário ou no PATH.") : String(data)));
  const servers = readServers(text);
  async function persist(next: Servers, message: string) {
    const content = JSON.stringify({ mcpServers: next }, null, 2);
    try { await invoke("write_mcp_config", { content }); setText(content); setStatus(message); }
    catch (error) { setStatus(String(error)); }
  }
  useEffect(() => {
    invoke<string>("read_mcp_config").then(setText).catch(error => setStatus(String(error)));
  }, []);
  async function save() {
    try { await invoke("write_mcp_config", { content: text }); setStatus("Salvo. Vale a partir da próxima tarefa."); }
    catch (error) { setStatus(String(error)); }
  }
  return <div className="settings-section">
    <div className="settings-section-title"><strong>Aplicativos MCP do agente</strong></div>
    <p className="studio-hint">Cada chamada pede sua aprovação. Adicione apenas programas em que você confia: eles rodam neste computador. Os do catálogo precisam do Node.js e baixam o pacote no primeiro uso.</p>
    {CATALOG.map(app => <div className="studio-app" key={app.id}>
      <div><strong>{app.name}</strong><small>{app.about}</small></div>
      {servers?.[app.id]
        ? <><button type="button" onClick={() => { setStatus("Conectando… o primeiro uso pode demorar."); send("insights.app.test", { app: app.id }); }}>Testar</button>
          <button type="button" onClick={() => { const { [app.id]: _removed, ...rest } = servers; void persist(rest, `${app.name} removido.`); }}>Remover</button></>
        : <button type="button" disabled={!servers} onClick={() => void persist({ ...servers, [app.id]: { command: "npx", args: ["-y", app.pack] } }, `${app.name} adicionado.`)}>Adicionar</button>}
    </div>)}
    <div className="studio-app"><div><strong>Obscura</strong><small>Leitor de páginas com JavaScript usado na busca do Studio.</small></div>
      <button type="button" onClick={() => send("insights.obscura")}>Verificar</button></div>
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
  const send = useCore((kind, data) => setStatus(kind === "github" ? `Conexão funcionando: @${data.login}` : String(data)));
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
      <button type="button" onClick={() => { setStatus("Testando…"); send("insights.github"); }}>Testar conexão</button>
      {connected ? <button type="button" onClick={() => void save("")}>Desconectar</button> : <button type="button" disabled={!token.trim()} onClick={() => void save(token.trim())}>Salvar token</button>}
      <button type="button" onClick={() => onAsk("Crie um repositório privado no GitHub para este projeto, com README e .gitignore, e envie o código")}>Publicar projeto</button>
      <button type="button" onClick={() => onAsk("Crie uma branch, faça o commit das alterações com uma mensagem clara, envie e abra um pull request descrevendo o que mudou")}>Branch + PR</button>
    </div>
    {status && <p className="studio-hint" role="status">{status}</p>}
  </div>;
}
