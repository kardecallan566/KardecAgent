export type LiveChange = { path: string; added: number; removed: number; diff: string; conflict: boolean };

/** Primeira linha (base 1) alterada, lida do cabeçalho do diff. */
export function firstChangedLine(diff: string): number {
  return Number(/^@@ -\S+ \+(\d+)/m.exec(diff)?.[1] || 1);
}

export function LiveChangeBar({ change, onClose }: { change: LiveChange; onClose: () => void }) {
  const lines = change.diff.split("\n").filter(line => !/^(---|\+\+\+)/.test(line)).slice(0, 200);
  return <div className={change.conflict ? "studio-live conflict" : "studio-live"} role="status">
    <div><strong>{change.conflict ? "O agente alterou este arquivo, mas você tem mudanças não salvas" : "Atualizado pelo agente"}</strong>
      <span className="added">+{change.added}</span><span className="removed">−{change.removed}</span>
      <button type="button" onClick={onClose} aria-label="Fechar">×</button></div>
    {lines.length > 0 && <details><summary>Ver o que mudou</summary><pre>{lines.map((line, index) =>
      <span key={index} className={line.startsWith("+") ? "added" : line.startsWith("-") ? "removed" : line.startsWith("@@") ? "hunk" : ""}>{line + "\n"}</span>)}</pre></details>}
  </div>;
}
