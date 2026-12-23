import { useMemo } from "react";

export type OpenTab = { path: string; content: string };
const SYMBOL = /^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:pub\s+)?(?:def|class|function|fn|func|interface|type|const)\s+([A-Za-z_]\w*)/gm;

export function toRelative(root: string | null, path: string): string {
  const clean = path.replace(/\\/g, "/");
  const base = (root || "").replace(/\\/g, "/");
  return base && clean.startsWith(base) ? clean.slice(base.length).replace(/^\/+/, "") : clean;
}

/** Sugestões para o "@" que está sendo digitado no fim do texto. */
export function Mentions({ draft, root, paths, tabs, onPick }: { draft: string; root: string | null; paths: string[]; tabs: OpenTab[]; onPick: (draft: string) => void }) {
  const typed = /(^|\s)@([\w./#-]*)$/.exec(draft)?.[2];
  const active = typed !== undefined;
  // Calculado só enquanto a lista está aberta, para não custar nada ao digitar.
  const items = useMemo(() => {
    if (!active) return [];
    const files = paths.map(path => toRelative(root, path));
    const symbols = tabs.flatMap(tab => [...tab.content.slice(0, 100000).matchAll(SYMBOL)].map(match => `${toRelative(root, tab.path)}#${match[1]}`));
    return [...symbols, ...files];
  }, [active, paths, tabs, root]);
  if (!active) return null;
  const needle = typed.toLowerCase();
  const found = items.filter(item => item.toLowerCase().includes(needle)).slice(0, 8);
  if (!found.length) return null;
  return <div className="studio-mentions" role="listbox" aria-label="Marcar arquivo, pasta ou função">
    {found.map(item => <button type="button" role="option" aria-selected="false" key={item}
      onClick={() => { onPick(draft.slice(0, draft.length - typed.length) + item + " "); document.getElementById("manager-instruction")?.focus(); }}>
      <small>{item.includes("#") ? "função" : item.endsWith("/") ? "pasta" : "arquivo"}</small>{item}
    </button>)}
  </div>;
}

const SUGGESTIONS = ["Explique a estrutura deste projeto", "Rode os testes e corrija o que falhar", "Revise o arquivo aberto e aponte bugs", "Faça o commit das alterações"];

export function Suggestions({ onPick }: { onPick: (text: string) => void }) {
  return <select className="studio-suggestions" aria-label="Sugestões de pedidos" value="" onChange={event => onPick(event.target.value)}>
    <option value="" disabled>Sugestões…</option>
    {SUGGESTIONS.map(text => <option key={text} value={text}>{text}</option>)}
  </select>;
}
