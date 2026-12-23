export type ReportEvent = { id: string; type: string; message: string; timestamp?: string; taskId?: string; data?: Record<string, unknown> };

const ERROR = /(fail|error|reject|denied|blocked|violation|stall|unavailable|exception|traceback)/i;

export function isErrorEvent(event: ReportEvent): boolean {
  if (ERROR.test(event.type)) return true;
  return event.type === "runtime.log" && /\b(ERROR|CRITICAL|Traceback)\b/.test(event.message);
}

/** Remove segredos e o nome do usuário antes de o texto sair da máquina. */
export function redact(text: string): string {
  return text
    .replace(/\b(github_pat_|ghp_|gho_|sk-|xox[bp]-)[A-Za-z0-9_-]{8,}/g, "$1[removido]")
    .replace(/\bBearer\s+[A-Za-z0-9._~+/=-]{12,}/gi, "Bearer [removido]")
    .replace(/((?:password|passwd|senha|secret|token|api[_-]?key)["']?\s*[:=]\s*["']?)[^\s"',}]{4,}/gi, "$1[removido]")
    .replace(/([A-Za-z]:[\\/]+Users[\\/]+|\/home\/|\/Users\/)[^\\/\s"']+/g, "$1usuario");
}

function describe(event: ReportEvent): string {
  const data = event.data && Object.keys(event.data).length ? "\n  dados: " + JSON.stringify(event.data).slice(0, 1200) : "";
  return `- [${event.type}] ${event.message}${data}`;
}

/** Relatório pronto para colar em outra IA: o pedido, o ambiente e os erros com o que veio antes. */
export function buildErrorReport(events: ReportEvent[], context: { project?: string | null; model?: string; tasks?: string[] }): string {
  const keep = new Set<number>();
  events.forEach((event, index) => {
    if (!isErrorEvent(event)) return;
    for (let i = Math.max(0, index - 2); i <= index; i += 1) keep.add(i);
  });
  const chosen = [...keep].sort((a, b) => a - b).slice(-40).map(index => describe(events[index]));
  const project = context.project?.split(/[\\/]/).filter(Boolean).pop();
  return redact([
    "Ajude a resolver os erros abaixo. Explique a causa provável e proponha a correção.",
    "",
    `Projeto: ${project || "não informado"}`,
    `Modelo local: ${context.model || "não informado"}`,
    context.tasks?.length ? "Pedidos recentes:\n" + context.tasks.slice(-3).map(task => "- " + task).join("\n") : "",
    "",
    "## Erros (com os eventos imediatamente anteriores)",
    chosen.length ? chosen.join("\n") : "Nenhum erro registrado nesta sessão.",
  ].join("\n")).slice(0, 14000);
}
