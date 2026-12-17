import httpx

from kardecagent.llm.ollama_service import OllamaServiceManager, OllamaRecoveryResult


def test_service_manager_does_not_start_when_endpoint_is_remote(monkeypatch):
    manager = OllamaServiceManager("https://ollama.example.com")
    monkeypatch.setattr(manager, "_healthy", lambda: False)
    monkeypatch.setattr("kardecagent.llm.ollama_service.shutil.which", lambda _: "/usr/bin/ollama")
    result = manager.ensure_running()
    assert result.started is False
    assert result.executable_found is False


def test_service_manager_reports_already_running(monkeypatch):
    manager = OllamaServiceManager("http://127.0.0.1:11434")
    monkeypatch.setattr(manager, "_healthy", lambda: True)
    monkeypatch.setattr("kardecagent.llm.ollama_service.shutil.which",
                        lambda _: (_ for _ in ()).throw(AssertionError("must not spawn")))
    result = manager.ensure_running()
    assert result.already_running is True
    assert result.started is False


def test_service_manager_starts_and_waits_for_health(monkeypatch):
    class Process:
        def poll(self):
            return None

    calls = []
    manager = OllamaServiceManager(
        "http://localhost:11434", startup_timeout=1, poll_interval=0.01,
        popen=lambda *args, **kwargs: calls.append((args, kwargs)) or Process(),
    )
    health = iter([False, False, True])
    monkeypatch.setattr(manager, "_healthy", lambda: next(health, True))
    monkeypatch.setattr("kardecagent.llm.ollama_service.shutil.which",
                        lambda _: "/usr/bin/ollama")
    result = manager.ensure_running()
    assert result.started is True
    assert len(calls) == 1
    assert calls[0][0][0] == ["/usr/bin/ollama", "serve"]


def test_service_manager_reports_missing_executable(monkeypatch):
    manager = OllamaServiceManager("http://127.0.0.1:11434")
    monkeypatch.setattr(manager, "_healthy", lambda: False)
    monkeypatch.setattr("kardecagent.llm.ollama_service.shutil.which", lambda _: None)
    result = manager.ensure_running()
    assert result.started is False
    assert result.executable_found is False
    assert "not found" in result.detail


def test_ollama_client_retries_original_request_after_service_recovery(monkeypatch):
    from kardecagent.llm import ollama

    class Recovery:
        def __init__(self):
            self.calls = 0

        def ensure_running(self):
            self.calls += 1
            return OllamaRecoveryResult(True, False, True, "started")

    recovery = Recovery()
    attempts = []

    class Response:
        def raise_for_status(self):
            return None

    def post(url, **kwargs):
        attempts.append(url)
        if len(attempts) == 1:
            raise httpx.ConnectError("connection refused")
        return Response()

    monkeypatch.setattr(ollama.httpx, "post", post)
    client = ollama.OllamaClient(service_manager=recovery)
    response = client._post("/api/chat", json={"model": "test"})
    assert isinstance(response, Response)
    assert recovery.calls == 1
    assert attempts == [
        "http://127.0.0.1:11434/api/chat",
        "http://127.0.0.1:11434/api/chat",
    ]
