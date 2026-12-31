use crate::ipc::{parse_inbound_line, InboundRpcMessage, RpcRequest, RpcResponse};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use thiserror::Error;

#[derive(Debug, Error)]
pub enum SupervisorError {
    #[error("Worker not found: {0}")]
    NotFound(String),
    #[error("Worker is not active: {0}")]
    NotActive(String),
    #[error("I/O error: {0}")]
    Io(#[from] std::io::Error),
    #[error("Serialization error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("RPC timeout waiting for {0}")]
    Timeout(String),
    #[error("Worker returned error ({code}): {message}")]
    Rpc { code: i64, message: String },
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum WorkerState {
    Running,
    Starting,
    Crashed,
    Stopped,
    Planned,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WorkerInfo {
    pub name: String,
    pub phase: String,
    pub description: String,
    pub state: WorkerState,
    pub pid: Option<u32>,
    pub uptime_s: u64,
    pub restart_count: u32,
    pub last_error: Option<String>,
}

pub type NotificationCallback = Arc<dyn Fn(&str, &str, &Value) + Send + Sync>;

struct ActiveWorker {
    child: Child,
    stdin: Arc<Mutex<ChildStdin>>,
    pending: Arc<Mutex<HashMap<u64, mpsc::Sender<RpcResponse>>>>,
    started_at: Instant,
    next_id: AtomicU64,
}

struct ManagedSlot {
    info: WorkerInfo,
    python_bin: PathBuf,
    module_name: String,
    repo_root: PathBuf,
    data_dir: Option<PathBuf>,
    headless: bool,
    extra_env: Vec<(String, String)>,
    active: Option<ActiveWorker>,
}

pub struct WorkerSupervisor {
    slots: Arc<Mutex<HashMap<String, ManagedSlot>>>,
    stop_flag: Arc<AtomicBool>,
    on_notification: NotificationCallback,
    monitor_handle: Option<thread::JoinHandle<()>>,
}

impl WorkerSupervisor {
    pub fn new(on_notification: NotificationCallback) -> Self {
        let mut map = HashMap::new();
        let initial_slots = [
            (
                "audio_wake",
                "Fase 1",
                "Hybrid DSP + MFCC double-clap wake worker, speaker ID & gestures",
            ),
            (
                "stt_parser",
                "Fase 2",
                "Faster-Whisper INT8, Silero VAD 2s, parser 3-lapis & context stack",
            ),
            (
                "productivity",
                "Fase 3",
                "Notes Markdown, reminders, clipboard, Vault, DOCX, analytics & Win controls",
            ),
            (
                "vision",
                "Fase 3",
                "Windows.Media.Ocr screen reader & QR/barcode scanner",
            ),
            (
                "web_oauth",
                "Fase 4",
                "Web monitor, fetch, Google Calendar/Docs, Spotify OAuth2 & YouTube",
            ),
            (
                "knowledge",
                "Fase 5",
                "Second Brain hybrid BM25+SVD RAG, extractive QA & knowledge graph",
            ),
            (
                "automation",
                "Fase 6",
                "Proactive triggers, Focus Shield Pomodoro, workspaces & DAG workflows",
            ),
            (
                "devtools",
                "Fase 7",
                "Git status/log/diff, listening ports, processes & safe script runner",
            ),
            (
                "dispatcher",
                "Fase 2-7",
                "Central command dispatcher, macro expander, safety gates & Undo executor",
            ),
        ];
        for (name, phase, desc) in initial_slots {
            map.insert(
                name.to_string(),
                ManagedSlot {
                    info: WorkerInfo {
                        name: name.to_string(),
                        phase: phase.to_string(),
                        description: desc.to_string(),
                        state: WorkerState::Planned,
                        pid: None,
                        uptime_s: 0,
                        restart_count: 0,
                        last_error: None,
                    },
                    python_bin: PathBuf::new(),
                    module_name: String::new(),
                    repo_root: PathBuf::new(),
                    data_dir: None,
                    headless: false,
                    extra_env: Vec::new(),
                    active: None,
                },
            );
        }

        let slots = Arc::new(Mutex::new(map));
        let stop_flag = Arc::new(AtomicBool::new(false));
        let monitor_slots = Arc::clone(&slots);
        let monitor_stop = Arc::clone(&stop_flag);
        let monitor_cb = Arc::clone(&on_notification);

        let monitor_handle = thread::spawn(move || {
            let mut backoff_ms: HashMap<String, u64> = HashMap::new();
            let mut next_retry: HashMap<String, Instant> = HashMap::new();
            while !monitor_stop.load(Ordering::Relaxed) {
                thread::sleep(Duration::from_millis(250));
                let mut crashed_names: Vec<String> = Vec::new();
                {
                    let mut guard = monitor_slots.lock().unwrap();
                    for (name, slot) in guard.iter_mut() {
                        if slot.info.state == WorkerState::Planned
                            || slot.info.state == WorkerState::Stopped
                        {
                            continue;
                        }
                        if let Some(active) = slot.active.as_mut() {
                            match active.child.try_wait() {
                                Ok(Some(status)) => {
                                    slot.info.state = WorkerState::Crashed;
                                    slot.info.pid = None;
                                    slot.info.last_error =
                                        Some(format!("Exited unexpectedly with {status}"));
                                    slot.active = None;
                                    crashed_names.push(name.clone());
                                }
                                Ok(None) => {
                                    slot.info.uptime_s = active.started_at.elapsed().as_secs();
                                }
                                Err(err) => {
                                    slot.info.last_error = Some(err.to_string());
                                }
                            }
                        } else if slot.info.state == WorkerState::Crashed {
                            crashed_names.push(name.clone());
                        }
                    }
                }

                for name in crashed_names {
                    let now = Instant::now();
                    if let Some(due) = next_retry.get(&name) {
                        if now < *due {
                            continue;
                        }
                    }
                    let delay = backoff_ms.get(&name).copied().unwrap_or(200);
                    next_retry.insert(name.clone(), now + Duration::from_millis(delay));
                    backoff_ms.insert(name.clone(), (delay * 2).min(5000));

                    if let Err(err) = Self::spawn_slot(&monitor_slots, &name, &monitor_cb, true) {
                        tracing::error!("Failed to restart worker {name}: {err}");
                    } else {
                        backoff_ms.insert(name, 200);
                    }
                }
            }
        });

        Self {
            slots,
            stop_flag,
            on_notification,
            monitor_handle: Some(monitor_handle),
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub fn register_and_start_python_worker(
        &self,
        name: &str,
        phase: &str,
        description: &str,
        python_bin: PathBuf,
        module_name: &str,
        repo_root: PathBuf,
        data_dir: Option<PathBuf>,
        headless: bool,
    ) -> Result<u32, SupervisorError> {
        self.register_and_start_python_worker_with_env(
            name,
            phase,
            description,
            python_bin,
            module_name,
            repo_root,
            data_dir,
            headless,
            Vec::new(),
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn register_and_start_python_worker_with_env(
        &self,
        name: &str,
        phase: &str,
        description: &str,
        python_bin: PathBuf,
        module_name: &str,
        repo_root: PathBuf,
        data_dir: Option<PathBuf>,
        headless: bool,
        extra_env: Vec<(String, String)>,
    ) -> Result<u32, SupervisorError> {
        {
            let mut guard = self.slots.lock().unwrap();
            guard.insert(
                name.to_string(),
                ManagedSlot {
                    info: WorkerInfo {
                        name: name.to_string(),
                        phase: phase.to_string(),
                        description: description.to_string(),
                        state: WorkerState::Starting,
                        pid: None,
                        uptime_s: 0,
                        restart_count: 0,
                        last_error: None,
                    },
                    python_bin,
                    module_name: module_name.to_string(),
                    repo_root,
                    data_dir,
                    headless,
                    extra_env,
                    active: None,
                },
            );
        }
        Self::spawn_slot(&self.slots, name, &self.on_notification, false)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn register_lazy_python_worker(
        &self,
        name: &str,
        phase: &str,
        description: &str,
        python_bin: PathBuf,
        module_name: &str,
        repo_root: PathBuf,
        data_dir: Option<PathBuf>,
        headless: bool,
        extra_env: Vec<(String, String)>,
    ) {
        let mut guard = self.slots.lock().unwrap();
        guard.insert(
            name.to_string(),
            ManagedSlot {
                info: WorkerInfo {
                    name: name.to_string(),
                    phase: phase.to_string(),
                    description: description.to_string(),
                    state: WorkerState::Stopped,
                    pid: None,
                    uptime_s: 0,
                    restart_count: 0,
                    last_error: None,
                },
                python_bin,
                module_name: module_name.to_string(),
                repo_root,
                data_dir,
                headless,
                extra_env,
                active: None,
            },
        );
    }

    fn spawn_slot(
        slots: &Arc<Mutex<HashMap<String, ManagedSlot>>>,
        name: &str,
        callback: &NotificationCallback,
        is_restart: bool,
    ) -> Result<u32, SupervisorError> {
        let (python_bin, module_name, repo_root, data_dir, headless, extra_env) = {
            let mut guard = slots.lock().unwrap();
            let slot = guard
                .get_mut(name)
                .ok_or_else(|| SupervisorError::NotFound(name.to_string()))?;
            if slot.info.state == WorkerState::Planned {
                return Err(SupervisorError::NotActive(name.to_string()));
            }
            if is_restart {
                slot.info.restart_count += 1;
            }
            slot.info.state = WorkerState::Starting;
            (
                slot.python_bin.clone(),
                slot.module_name.clone(),
                slot.repo_root.clone(),
                slot.data_dir.clone(),
                slot.headless,
                slot.extra_env.clone(),
            )
        };

        let mut cmd = Command::new(&python_bin);
        cmd.arg("-u")
            .arg("-m")
            .arg(&module_name)
            .current_dir(&repo_root)
            .env("PYTHONPATH", &repo_root)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        for (k, v) in extra_env {
            cmd.env(k, v);
        }

        if let Some(dir) = data_dir {
            cmd.env("JARVIS_DATA_DIR", dir);
        }
        if headless {
            cmd.env("JARVIS_AUDIO_HEADLESS", "1");
            cmd.env("JARVIS_PRODUCTIVITY_HEADLESS", "1");
            cmd.env("JARVIS_VISION_HEADLESS", "1");
            cmd.env("JARVIS_DISPATCHER_HEADLESS", "1");
            cmd.env("JARVIS_CLIPBOARD_DISABLED", "1");
            cmd.env("JARVIS_WEB_MONITOR_POLL", "0");
        }

        #[cfg(target_os = "windows")]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd.spawn()?;
        let pid = child.id();
        let stdin = Arc::new(Mutex::new(child.stdin.take().ok_or_else(|| {
            std::io::Error::new(std::io::ErrorKind::BrokenPipe, "missing worker stdin")
        })?));
        let stdout = child.stdout.take().ok_or_else(|| {
            std::io::Error::new(std::io::ErrorKind::BrokenPipe, "missing worker stdout")
        })?;
        let stderr = child.stderr.take();
        let pending: Arc<Mutex<HashMap<u64, mpsc::Sender<RpcResponse>>>> =
            Arc::new(Mutex::new(HashMap::new()));

        let reader_pending = Arc::clone(&pending);
        let reader_cb = Arc::clone(callback);
        let worker_name = name.to_string();
        thread::spawn(move || {
            let reader = BufReader::new(stdout);
            for line in reader.lines() {
                let Ok(line) = line else { break };
                let trimmed = line.trim();
                if trimmed.is_empty() {
                    continue;
                }
                match parse_inbound_line(trimmed) {
                    Ok(InboundRpcMessage::Response(resp)) => {
                        if let Some(id) = resp.id {
                            if let Some(tx) = reader_pending.lock().unwrap().remove(&id) {
                                let _ = tx.send(resp);
                            }
                        }
                    }
                    Ok(InboundRpcMessage::Notification(notif)) => {
                        reader_cb(&worker_name, &notif.method, &notif.params);
                    }
                    Err(err) => {
                        tracing::warn!("Invalid NDJSON from {worker_name}: {err}");
                    }
                }
            }
        });

        if let Some(err_stream) = stderr {
            let err_worker = name.to_string();
            let err_slots = Arc::clone(slots);
            thread::spawn(move || {
                let reader = BufReader::new(err_stream);
                for line in reader.lines() {
                    let Ok(line) = line else { break };
                    if !line.trim().is_empty() {
                        tracing::debug!("[{err_worker}] {line}");
                        if line.to_lowercase().contains("exception")
                            || line.to_lowercase().contains("error")
                        {
                            if let Some(slot) = err_slots.lock().unwrap().get_mut(&err_worker) {
                                slot.info.last_error = Some(line);
                            }
                        }
                    }
                }
            });
        }

        let mut guard = slots.lock().unwrap();
        if let Some(slot) = guard.get_mut(name) {
            slot.info.state = WorkerState::Running;
            slot.info.pid = Some(pid);
            slot.info.uptime_s = 0;
            slot.active = Some(ActiveWorker {
                child,
                stdin,
                pending,
                started_at: Instant::now(),
                next_id: AtomicU64::new(1),
            });
        }
        Ok(pid)
    }

    pub fn send_request(
        &self,
        name: &str,
        method: &str,
        params: Value,
        timeout: Duration,
    ) -> Result<Value, SupervisorError> {
        let needs_lazy_spawn = {
            let guard = self.slots.lock().unwrap();
            let slot = guard
                .get(name)
                .ok_or_else(|| SupervisorError::NotFound(name.to_string()))?;
            slot.active.is_none()
                && !slot.module_name.is_empty()
                && slot.info.state != WorkerState::Planned
        };
        if needs_lazy_spawn {
            Self::spawn_slot(&self.slots, name, &self.on_notification, false)?;
        }

        let (stdin, pending, id) = {
            let guard = self.slots.lock().unwrap();
            let slot = guard
                .get(name)
                .ok_or_else(|| SupervisorError::NotFound(name.to_string()))?;
            let active = slot
                .active
                .as_ref()
                .ok_or_else(|| SupervisorError::NotActive(name.to_string()))?;
            let id = active.next_id.fetch_add(1, Ordering::Relaxed);
            (Arc::clone(&active.stdin), Arc::clone(&active.pending), id)
        };

        let (tx, rx) = mpsc::channel();
        pending.lock().unwrap().insert(id, tx);

        let payload = RpcRequest::new(id, method, params).to_ndjson_line()?;
        {
            let mut writer = stdin.lock().unwrap();
            writer.write_all(payload.as_bytes())?;
            writer.flush()?;
        }

        let resp = rx.recv_timeout(timeout).map_err(|_| {
            pending.lock().unwrap().remove(&id);
            SupervisorError::Timeout(method.to_string())
        })?;

        if let Some(err) = resp.error {
            return Err(SupervisorError::Rpc {
                code: err.code,
                message: err.message,
            });
        }
        Ok(resp.result.unwrap_or(Value::Null))
    }

    pub fn restart_worker(&self, name: &str) -> Result<u32, SupervisorError> {
        {
            let mut guard = self.slots.lock().unwrap();
            let slot = guard
                .get_mut(name)
                .ok_or_else(|| SupervisorError::NotFound(name.to_string()))?;
            if slot.info.state == WorkerState::Planned {
                return Err(SupervisorError::NotActive(name.to_string()));
            }
            if let Some(mut active) = slot.active.take() {
                let _ = active.child.kill();
                let _ = active.child.wait();
            }
        }
        Self::spawn_slot(&self.slots, name, &self.on_notification, true)
    }

    pub fn list_workers(&self) -> Vec<WorkerInfo> {
        let guard = self.slots.lock().unwrap();
        let mut items: Vec<WorkerInfo> = guard.values().map(|s| s.info.clone()).collect();
        items.sort_by(|a, b| a.phase.cmp(&b.phase).then_with(|| a.name.cmp(&b.name)));
        items
    }

    pub fn shutdown_all(&self) {
        self.stop_flag.store(true, Ordering::Relaxed);
        let mut guard = self.slots.lock().unwrap();
        for slot in guard.values_mut() {
            if let Some(mut active) = slot.active.take() {
                let line = RpcRequest::new(99999, "shutdown", Value::Object(Default::default()))
                    .to_ndjson_line();
                if let Ok(req) = line {
                    if let Ok(mut w) = active.stdin.lock() {
                        let _ = w.write_all(req.as_bytes());
                        let _ = w.flush();
                    }
                }
                thread::sleep(Duration::from_millis(80));
                let _ = active.child.kill();
                let _ = active.child.wait();
                slot.info.state = WorkerState::Stopped;
                slot.info.pid = None;
            }
        }
    }
}

/// Starts a lightweight localhost HTTP RPC bridge so `dispatcher_worker.py` can route
/// calls through the single Rust `WorkerSupervisor` (zero duplicate Python workers!).
pub fn start_local_rpc_bridge(supervisor: Arc<WorkerSupervisor>) -> std::io::Result<(u16, String)> {
    use std::collections::hash_map::RandomState;
    use std::hash::{BuildHasher, Hasher};
    use std::io::Read;
    use std::net::TcpListener;

    let mut hasher1 = RandomState::new().build_hasher();
    hasher1.write_u32(std::process::id());
    hasher1.write_u128(
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0),
    );
    let mut hasher2 = RandomState::new().build_hasher();
    hasher2.write_u64(hasher1.finish().rotate_left(17));
    let token = format!("{:016x}{:016x}", hasher1.finish(), hasher2.finish());

    let listener = TcpListener::bind("127.0.0.1:0")?;
    let port = listener.local_addr()?.port();
    let auth_header_val = format!("Bearer {token}");

    thread::spawn(move || {
        for stream_res in listener.incoming() {
            let Ok(mut stream) = stream_res else {
                continue;
            };
            let sup = Arc::clone(&supervisor);
            let expected_auth = auth_header_val.clone();
            thread::spawn(move || {
                let _ = stream.set_read_timeout(Some(Duration::from_secs(10)));
                let _ = stream.set_write_timeout(Some(Duration::from_secs(10)));

                let mut buf = vec![0u8; 4096];
                let mut raw: Vec<u8> = Vec::with_capacity(2048);
                let header_end = loop {
                    match stream.read(&mut buf) {
                        Ok(0) => return,
                        Ok(n) => {
                            raw.extend_from_slice(&buf[..n]);
                            if let Some(pos) = raw.windows(4).position(|w| w == b"\r\n\r\n") {
                                break pos;
                            }
                            if raw.len() > 64 * 1024 {
                                let _ = write_http_json(
                                    &mut stream,
                                    "400 Bad Request",
                                    &serde_json::json!({"ok": false, "error": "Headers too large"}),
                                );
                                return;
                            }
                        }
                        Err(_) => return,
                    }
                };

                let head_str = String::from_utf8_lossy(&raw[..header_end]);
                let mut lines = head_str.lines();
                let req_line = lines.next().unwrap_or("");
                if !req_line.starts_with("POST /rpc ") {
                    let _ = write_http_json(
                        &mut stream,
                        "404 Not Found",
                        &serde_json::json!({"ok": false, "error": "Not found"}),
                    );
                    return;
                }

                let mut content_length: usize = 0;
                let mut authorized = false;
                for line in lines {
                    if let Some((k, v)) = line.split_once(':') {
                        let key = k.trim().to_ascii_lowercase();
                        let val = v.trim();
                        if key == "content-length" {
                            content_length = val.parse::<usize>().unwrap_or(0);
                        } else if key == "authorization" && val == expected_auth {
                            authorized = true;
                        }
                    }
                }

                if !authorized {
                    let _ = write_http_json(
                        &mut stream,
                        "401 Unauthorized",
                        &serde_json::json!({"ok": false, "error": "Unauthorized"}),
                    );
                    return;
                }

                if content_length > 4 * 1024 * 1024 {
                    let _ = write_http_json(
                        &mut stream,
                        "413 Payload Too Large",
                        &serde_json::json!({"ok": false, "error": "Body too large"}),
                    );
                    return;
                }

                let body_start = header_end + 4;
                while raw.len() < body_start + content_length {
                    match stream.read(&mut buf) {
                        Ok(0) => break,
                        Ok(n) => raw.extend_from_slice(&buf[..n]),
                        Err(_) => return,
                    }
                }
                let body_end = (body_start + content_length).min(raw.len());
                let body_bytes = &raw[body_start..body_end];
                let payload: Value = match serde_json::from_slice(body_bytes) {
                    Ok(v) => v,
                    Err(err) => {
                        let _ = write_http_json(
                            &mut stream,
                            "400 Bad Request",
                            &serde_json::json!({"ok": false, "error": err.to_string()}),
                        );
                        return;
                    }
                };

                let worker = payload["worker"].as_str().unwrap_or("");
                let method = payload["method"].as_str().unwrap_or("");
                let params = payload
                    .get("params")
                    .cloned()
                    .unwrap_or_else(|| serde_json::json!({}));
                let timeout_ms = payload
                    .get("timeout_ms")
                    .and_then(|v| v.as_u64())
                    .unwrap_or(20_000)
                    .clamp(500, 60_000);

                if worker.is_empty() || method.is_empty() {
                    let _ = write_http_json(
                        &mut stream,
                        "400 Bad Request",
                        &serde_json::json!({"ok": false, "error": "Missing worker or method"}),
                    );
                    return;
                }

                let resp = match sup.send_request(
                    worker,
                    method,
                    params,
                    Duration::from_millis(timeout_ms),
                ) {
                    Ok(result) => serde_json::json!({"ok": true, "result": result}),
                    Err(err) => serde_json::json!({"ok": false, "error": err.to_string()}),
                };
                let _ = write_http_json(&mut stream, "200 OK", &resp);
            });
        }
    });

    Ok((port, token))
}

fn write_http_json(
    stream: &mut std::net::TcpStream,
    status: &str,
    body: &Value,
) -> std::io::Result<()> {
    let bytes = serde_json::to_vec(body).unwrap_or_else(|_| b"{}".to_vec());
    let head = format!(
        "HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        bytes.len()
    );
    stream.write_all(head.as_bytes())?;
    stream.write_all(&bytes)?;
    stream.flush()
}

impl Drop for WorkerSupervisor {
    fn drop(&mut self) {
        self.shutdown_all();
        if let Some(handle) = self.monitor_handle.take() {
            let _ = handle.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn repo_and_python() -> (PathBuf, PathBuf) {
        let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        let repo = manifest
            .ancestors()
            .nth(3)
            .expect("repo root 3 levels above jarvis-core")
            .to_path_buf();
        let py = if cfg!(target_os = "windows") {
            repo.join(".venv").join("Scripts").join("python.exe")
        } else {
            repo.join(".venv").join("bin").join("python3")
        };
        (repo, py)
    }

    #[test]
    fn spawns_real_audio_worker_propagates_clap_and_recovers_from_crash() {
        let (repo, py) = repo_and_python();
        if !py.exists() {
            panic!("Expected venv python at {}", py.display());
        }
        let tmp =
            std::env::temp_dir().join(format!("jarvis_sup_test_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(&tmp).unwrap();

        let (evt_tx, evt_rx) = mpsc::channel::<(String, String)>();
        let cb: NotificationCallback = Arc::new(move |worker, method, _params| {
            let _ = evt_tx.send((worker.to_string(), method.to_string()));
        });

        let sup = WorkerSupervisor::new(cb);
        assert_eq!(sup.list_workers().len(), 9);
        let pid1 = sup
            .register_and_start_python_worker(
                "audio_wake",
                "Fase 1",
                "DSP + MFCC double-clap wake worker",
                py,
                "workers.audio_wake.worker",
                repo,
                Some(tmp.clone()),
                true,
            )
            .expect("spawn audio_wake");

        let ping = sup
            .send_request("audio_wake", "ping", json!({}), Duration::from_secs(5))
            .expect("ping worker");
        assert_eq!(ping["status"], "ok");

        let inj = sup
            .send_request(
                "audio_wake",
                "audio.inject_test_double_clap",
                json!({"interval_ms": 280}),
                Duration::from_secs(5),
            )
            .expect("inject double clap");
        assert_eq!(inj["triggered"], true);

        let mut saw_clap = false;
        while let Ok((w, m)) = evt_rx.recv_timeout(Duration::from_millis(500)) {
            if w == "audio_wake" && m == "clap.detected" {
                saw_clap = true;
                break;
            }
        }
        assert!(saw_clap, "expected clap.detected notification from worker");

        // Crash test: kill child PID directly and verify supervisor auto-restarts it.
        #[cfg(unix)]
        {
            let _ = Command::new("kill").arg("-9").arg(pid1.to_string()).status();
        }
        #[cfg(windows)]
        {
            let _ = Command::new("taskkill")
                .args(["/F", "/PID", &pid1.to_string()])
                .status();
        }

        let mut recovered = false;
        let deadline = Instant::now() + Duration::from_secs(8);
        while Instant::now() < deadline {
            thread::sleep(Duration::from_millis(200));
            let workers = sup.list_workers();
            if let Some(info) = workers.iter().find(|w| w.name == "audio_wake") {
                if info.state == WorkerState::Running && info.restart_count >= 1 {
                    if let Ok(res) = sup.send_request(
                        "audio_wake",
                        "ping",
                        json!({}),
                        Duration::from_secs(2),
                    ) {
                        if res["status"] == "ok" && info.pid != Some(pid1) {
                            recovered = true;
                            break;
                        }
                    }
                }
            }
        }
        assert!(recovered, "supervisor did not recover crashed worker");

        sup.shutdown_all();
        let _ = std::fs::remove_dir_all(&tmp);
    }
}
