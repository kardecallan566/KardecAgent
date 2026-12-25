//! Runs `kardecagent evaluate` in its own process so the agent core stays free.

use std::io::{BufRead, BufReader, Read};
use std::path::PathBuf;
use std::process::{ChildStdin, Command, Stdio};
use std::sync::Mutex;

use tauri::{Emitter, Manager};

/// Keeping the child's stdin open keeps the run alive; dropping it stops the run.
#[derive(Default)]
pub struct EvaluationState(Mutex<Option<ChildStdin>>);

fn folder(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    let home = app.path().home_dir().map_err(|e| format!("Pasta do usuário indisponível: {e}"))?;
    let path = home.join(".kardecagent").join("evaluations");
    std::fs::create_dir_all(&path).map_err(|e| format!("Não foi possível criar a pasta: {e}"))?;
    Ok(path)
}

fn core_command(app: &tauri::AppHandle, python: Option<&str>, base_url: &str) -> Result<Command, String> {
    let base = base_url.trim().trim_end_matches('/');
    if !(base.starts_with("http://") || base.starts_with("https://")) || base.len() > 500 {
        return Err("Endereço Ollama inválido.".into());
    }
    let chosen = python.map(str::trim).filter(|value| !value.is_empty());
    let override_set = chosen.is_some() || std::env::var_os("KARDECAGENT_PYTHON").is_some();
    let bundled = app
        .path()
        .resolve("core-dist/kardecagent-core.exe", tauri::path::BaseDirectory::Resource)
        .ok()
        .filter(|path| path.is_file());
    let mut command = match bundled {
        Some(core) if !override_set => Command::new(core),
        _ => {
            let (executable, prefix) = super::resolve_python_command(chosen)?;
            let mut command = Command::new(executable);
            command.args(prefix).args(["-m", "kardecagent.cli"]);
            command
        }
    };
    super::configure_hidden_process(&mut command);
    command
        .arg("evaluate")
        .env("PYTHONUTF8", "1")
        .env("PYTHONUNBUFFERED", "1")
        .env("KARDECAGENT_OLLAMA_BASE_URL", base)
        .current_dir(folder(app)?);
    Ok(command)
}

#[tauri::command]
pub async fn evaluation_info(app: tauri::AppHandle, python_executable: Option<String>, ollama_base_url: String) -> Result<String, String> {
    let mut command = core_command(&app, python_executable.as_deref(), &ollama_base_url)?;
    let output = command.arg("--list").stdin(Stdio::null()).output()
        .map_err(|e| format!("Não foi possível consultar os modelos: {e}"))?;
    if !output.status.success() {
        return Err(String::from_utf8_lossy(&output.stderr).chars().take(600).collect());
    }
    Ok(String::from_utf8_lossy(&output.stdout).into_owned())
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub fn start_evaluation(
    app: tauri::AppHandle,
    state: tauri::State<'_, EvaluationState>,
    python_executable: Option<String>,
    ollama_base_url: String,
    models: Vec<String>,
    tasks: Vec<String>,
    think: bool,
    timeout_seconds: u32,
    challenges: Option<String>,
    agent_env: Option<std::collections::HashMap<String, String>>,
) -> Result<String, String> {
    let valid = |value: &String| !value.is_empty() && value.len() <= 200 && !value.starts_with('-') && !value.contains(',');
    if models.is_empty() || tasks.is_empty() || !models.iter().all(valid) || !tasks.iter().all(valid) {
        return Err("Selecione ao menos um modelo e uma tarefa.".into());
    }
    let directory = folder(&app)?;
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|value| value.as_secs())
        .unwrap_or(0);
    let report = directory.join(format!("relatorio-{stamp}.md"));
    let mut command = core_command(&app, python_executable.as_deref(), &ollama_base_url)?;
    command.arg("--json").arg("--only").arg(tasks.join(","))
        .arg("--timeout").arg(timeout_seconds.clamp(30, 3600).to_string())
        .arg("--output").arg(&report);
    for model in &models {
        command.arg("--model").arg(model);
    }
    if think {
        command.arg("--think");
    }
    if let Some(content) = challenges.filter(|value| value.len() <= 100_000) {
        let path = directory.join("desafios.json");
        std::fs::write(&path, content).map_err(|e| format!("Não foi possível salvar os desafios: {e}"))?;
        command.arg("--scenarios").arg(path);
    }
    for (name, value) in agent_env.unwrap_or_default() {
        if super::AGENT_ENV_ALLOWED.contains(&name.as_str()) && value.len() <= 16 {
            command.env(name, value);
        }
    }
    let mut running = state.0.lock().map_err(|_| "Estado da avaliação indisponível".to_string())?;
    let mut child = command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped())
        .spawn().map_err(|e| format!("Não foi possível iniciar a avaliação: {e}"))?;
    // A previous run, if any, stops when its stdin is replaced here.
    *running = child.stdin.take();
    let stdout = child.stdout.take().ok_or("Saída da avaliação indisponível")?;
    let mut stderr = child.stderr.take().ok_or("Erros da avaliação indisponíveis")?;
    let report_name = report.file_name().and_then(|n| n.to_str()).unwrap_or_default().to_string();
    let run = report_name.clone();
    std::thread::spawn(move || {
        let errors = std::thread::spawn(move || {
            let mut tail: Vec<u8> = Vec::new();
            let mut buffer = [0u8; 4096];
            while let Ok(read) = stderr.read(&mut buffer) {
                if read == 0 {
                    break;
                }
                tail.extend_from_slice(&buffer[..read]);
                if tail.len() > 4000 {
                    tail.drain(..tail.len() - 4000);
                }
            }
            String::from_utf8_lossy(&tail).into_owned()
        });
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if let Ok(mut event) = serde_json::from_str::<serde_json::Value>(&line) {
                if event.is_object() {
                    event["run"] = run.clone().into();
                    let _ = app.emit("evaluation-event", event);
                }
            }
        }
        let code = child.wait().ok().and_then(|status| status.code()).unwrap_or(-1);
        let stderr_tail = errors.join().unwrap_or_default();
        let _ = app.emit("evaluation-event", serde_json::json!({ "type": "exit", "run": run, "code": code, "stderr": stderr_tail }));
    });
    Ok(report_name)
}

#[tauri::command]
pub fn stop_evaluation(state: tauri::State<'_, EvaluationState>) -> Result<(), String> {
    state.0.lock().map_err(|_| "Estado da avaliação indisponível".to_string())?.take();
    Ok(())
}

#[tauri::command]
pub fn read_evaluation_report(app: tauri::AppHandle, name: String) -> Result<String, String> {
    if !(name.starts_with("relatorio-") && name.ends_with(".md")) || name.contains(['/', '\\']) {
        return Err("Relatório inválido.".into());
    }
    std::fs::read_to_string(folder(&app)?.join(name)).map_err(|e| format!("Relatório ainda não disponível: {e}"))
}
