import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { createPortal } from "react-dom";
import { FlaskConical } from "lucide-react";

type Task = { name: string; prompt: string; level: string };
type Challenge = { name: string; prompt: string; check: string; files: Record<string, string> };
type Result = { model: string; task: string; passed: boolean; status: string; verdict: string; seconds: number; errors: string[]; activity: string[]; answers: string[] };
export type EvaluationConfig = { pythonExecutable: string | null; ollamaBaseUrl: string; agentEnv: Record<string, string> };

const STORE = "kardec-challenges";
const loadChallenges = (): Challenge[] => { try { return JSON.parse(localStorage.getItem(STORE) || "[]"); } catch { return []; } };
const EMPTY = { name: "", prompt: "", check: "", file: "", content: "" };

function toggle(list: string[], value: string) {
  return list.includes(value) ? list.filter(item => item !== value) : [...list, value];
}

export function EvaluationLauncher({ config }: { config: EvaluationConfig }) {
  const [open, setOpen] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [custom, setCustom] = useState<Challenge[]>(loadChallenges);
  const [pickedModels, setPickedModels] = useState<string[]>([]);
  const [pickedTasks, setPickedTasks] = useState<string[]>([]);
  const [think, setThink] = useState(false);
  const [minutes, setMinutes] = useState(10);
  const [form, setForm] = useState(EMPTY);
  const [results, setResults] = useState<Result[]>([]);
  const [current, setCurrent] = useState("");
  const [running, setRunning] = useState(false);
  const [report, setReport] = useState("");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(false);

  async function refresh() {
    setLoading(true); setStatus("");
    try {
      const info = JSON.parse(await invoke<string>("evaluation_info", { pythonExecutable: config.pythonExecutable, ollamaBaseUrl: config.ollamaBaseUrl }));
      setModels(info.models); setTasks(info.tasks);
      setPickedTasks(picked => picked.length ? picked : info.tasks.map((task: Task) => task.name));
      if (!info.models.length) setStatus("Nenhum modelo encontrado. Abra o Ollama e clique em Atualizar.");
    } catch (error) { setStatus(String(error)); }
    finally { setLoading(false); }
  }
  useEffect(() => { if (open && !tasks.length) void refresh(); }, [open]);
  useEffect(() => {
    const unlisten = listen<any>("evaluation-event", ({ payload }) => {
      if (payload.type === "task_started") setCurrent(`${payload.model} · ${payload.task}`);
      if (payload.type === "task_finished") setResults(list => [...list, payload]);
      if (payload.type === "error") setStatus(payload.message);
      if (payload.type === "finished") setStatus("Avaliação concluída.");
      if (payload.type === "exit") {
        setRunning(false); setCurrent("");
        if (payload.code !== 0 && payload.code !== 3) setStatus(payload.stderr || `A avaliação encerrou com código ${payload.code}.`);
      }
    });
    return () => { void unlisten.then(stop => stop()); };
  }, []);

  async function start() {
    setResults([]); setStatus(""); setRunning(true);
    try {
      setReport(await invoke<string>("start_evaluation", {
        pythonExecutable: config.pythonExecutable, ollamaBaseUrl: config.ollamaBaseUrl, models: pickedModels, tasks: pickedTasks,
        think, timeoutSeconds: minutes * 60, challenges: custom.length ? JSON.stringify(custom) : null, agentEnv: config.agentEnv,
      }));
    } catch (error) { setRunning(false); setStatus(String(error)); }
  }
  function saveChallenges(next: Challenge[]) {
    setCustom(next);
    try { localStorage.setItem(STORE, JSON.stringify(next)); } catch { setStatus("Não foi possível guardar o desafio neste computador."); }
  }
  function addChallenge() {
    const name = form.name.trim().toLowerCase().replace(/[^a-z0-9-]+/g, "-");
    if (!name || !form.prompt.trim() || !form.check.trim()) { setStatus("Preencha nome, pedido e verificação."); return; }
    if ([...tasks, ...custom].some(task => task.name === name)) { setStatus("Já existe uma tarefa com esse nome."); return; }
    saveChallenges([...custom, { name, prompt: form.prompt, check: form.check, files: form.file.trim() ? { [form.file.trim()]: form.content } : {} }]);
    setPickedTasks(list => [...list, name]); setForm(EMPTY); setStatus("");
  }
  async function copyReport() {
    try { await navigator.clipboard.writeText(await invoke<string>("read_evaluation_report", { name: report })); setStatus("Relatório copiado."); }
    catch (error) { setStatus(String(error)); }
  }

  const all: Task[] = [...tasks, ...custom.map(item => ({ name: item.name, prompt: item.prompt, level: "meu" }))];
  const planned = pickedModels.length * pickedTasks.length;
  const summary = [...new Set(results.map(item => item.model))].map(model => {
    const items = results.filter(item => item.model === model);
    return { model, right: items.filter(item => item.passed).length, total: items.length,
      wrong: items.filter(item => !item.passed && item.status === "completed").length,
      time: Math.round(items.reduce((sum, item) => sum + item.seconds, 0) / items.length) };
  });

  return <>
    <button type="button" className={open ? "rail-button selected" : "rail-button"} title="Avaliar modelos" onClick={() => setOpen(true)}><FlaskConical /></button>
    {open && createPortal(<div className="studio-eval" role="dialog" aria-label="Avaliação de modelos">
      <div className="studio-eval-box">
        <header><strong>Avaliação de modelos</strong><span>{running ? `Executando ${current} (${results.length}/${planned})` : status}</span><button type="button" onClick={() => setOpen(false)} aria-label="Fechar">×</button></header>
        <div className="studio-eval-body">
          <section>
            <h4>Modelos <button type="button" className="studio-chip" disabled={loading} onClick={() => void refresh()}>{loading ? "Buscando…" : "Atualizar"}</button></h4>
            {models.map(model => <label key={model}><input type="checkbox" disabled={running} checked={pickedModels.includes(model)} onChange={() => setPickedModels(list => toggle(list, model))} /> {model}</label>)}
            <h4>Tarefas e desafios</h4>
            <div className="studio-actions">
              <button type="button" onClick={() => setPickedTasks(all.map(task => task.name))}>Todas</button>
              {["fácil", "médio", "difícil"].map(level => <button type="button" key={level} onClick={() => setPickedTasks(all.filter(task => task.level === level).map(task => task.name))}>Só {level}</button>)}
              <button type="button" onClick={() => setPickedTasks([])}>Nenhuma</button>
            </div>
            {all.map(task => <label key={task.name} title={task.prompt}><input type="checkbox" disabled={running} checked={pickedTasks.includes(task.name)} onChange={() => setPickedTasks(list => toggle(list, task.name))} /> {task.name} <small>{task.level}</small>
              {task.level === "meu" && <button type="button" disabled={running} title="Excluir desafio" onClick={event => { event.preventDefault(); saveChallenges(custom.filter(item => item.name !== task.name)); setPickedTasks(list => list.filter(item => item !== task.name)); }}>×</button>}</label>)}
            <details><summary>Criar meu desafio</summary>
              <input className="studio-search" placeholder="Nome" value={form.name} onChange={event => setForm({ ...form, name: event.target.value })} />
              <textarea className="studio-code" rows={2} placeholder="Pedido ao agente" value={form.prompt} onChange={event => setForm({ ...form, prompt: event.target.value })} />
              <textarea className="studio-code" rows={3} placeholder={"Verificação em Python, ex.:\nfrom soma import soma\nassert soma(1, 2) == 3"} value={form.check} onChange={event => setForm({ ...form, check: event.target.value })} />
              <input className="studio-search" placeholder="Arquivo inicial (opcional)" value={form.file} onChange={event => setForm({ ...form, file: event.target.value })} />
              {form.file && <textarea className="studio-code" rows={3} placeholder="Conteúdo do arquivo inicial" value={form.content} onChange={event => setForm({ ...form, content: event.target.value })} />}
              <div className="studio-actions"><button type="button" onClick={addChallenge}>Adicionar</button></div>
            </details>
            <h4>Opções</h4>
            <label><input type="checkbox" disabled={running} checked={think} onChange={event => setThink(event.target.checked)} /> Registrar o raciocínio (mais lento, só em modelos com suporte)</label>
            <label>Limite por tarefa (minutos) <input type="number" min={1} max={60} disabled={running} value={minutes} onChange={event => setMinutes(Math.min(60, Math.max(1, Number(event.target.value) || 10)))} /></label>
            <p className="studio-hint">Contexto, passos e testes seguem as configurações em “Comportamento do agente”. O código gerado pelo modelo é executado neste computador para conferir o resultado. A avaliação usa o Ollama ao mesmo tempo que o agente.</p>
          </section>
          <section>
            <div className="studio-actions">
              {running ? <button type="button" onClick={() => void invoke("stop_evaluation")}>Parar avaliação</button>
                : <button type="button" disabled={!planned} onClick={() => void start()}>Iniciar ({planned} execuções)</button>}
              <button type="button" disabled={!report || !results.length} onClick={() => void copyReport()}>Copiar relatório completo</button>
            </div>
            {report && <p className="studio-hint">Relatório salvo em .kardecagent/evaluations/{report}, na sua pasta de usuário.</p>}
            {summary.length > 0 && <table><thead><tr><th>Modelo</th><th>Certas</th><th>Disse que concluiu, mas errou</th><th>Tempo médio</th></tr></thead>
              <tbody>{summary.map(row => <tr key={row.model}><td>{row.model}</td><td>{row.right}/{row.total}</td><td>{row.wrong}</td><td>{row.time} s</td></tr>)}</tbody></table>}
            {results.map(item => <details key={item.model + item.task} className={item.passed ? "ok" : "bad"}>
              <summary>{item.verdict} · {item.task} · {item.model} · {item.seconds} s</summary>
              {item.errors.length > 0 && <><h5>Erros</h5><pre>{item.errors.join("\n")}</pre></>}
              <h5>Atividades</h5><pre>{item.activity.join("\n") || "nenhuma"}</pre>
              <h5>O que o modelo respondeu</h5><pre>{item.answers.join("\n\n---\n\n") || "sem resposta"}</pre>
            </details>)}
          </section>
        </div>
      </div>
    </div>, document.body)}
  </>;
}
