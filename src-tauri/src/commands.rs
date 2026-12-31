use jarvis_core::{
    capture_foreground_hwnd, get_cursor_monitor_work_area, restore_foreground_hwnd,
    set_windows_autostart, ActionLogEntry, JarvisDb, JarvisPaths, JarvisSettings, SettingsStore,
    TelemetryCollector, TelemetrySnapshot, VaultCard, WorkerInfo, WorkerSupervisor,
};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{
    AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, State, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder,
};

pub struct AppState {
    pub paths: JarvisPaths,
    pub settings: Arc<Mutex<SettingsStore>>,
    pub db: Arc<Mutex<JarvisDb>>,
    pub supervisor: Arc<WorkerSupervisor>,
    pub telemetry: Arc<Mutex<TelemetryCollector>>,
    pub prev_hwnd: Arc<Mutex<isize>>,
    pub current_tray_state: Arc<Mutex<String>>,
    pub sticky_cards: Arc<Mutex<HashMap<String, Value>>>,
}

pub fn update_tray_icon_state(app: &AppHandle, state: &str) {
    let icon_bytes: &[u8] = match state {
        "listening" => include_bytes!("../icons/tray-listening.png"),
        "muted" => include_bytes!("../icons/tray-muted.png"),
        _ => include_bytes!("../icons/tray-standby.png"),
    };
    if let Some(tray) = app.tray_by_id("jarvis-tray") {
        if let Ok(img) = tauri::image::Image::from_bytes(icon_bytes) {
            let _ = tray.set_icon(Some(img));
        }
        let tip = match state {
            "listening" => "JARVIS Zero — Mendengarkan",
            "muted" => "JARVIS Zero — Mic Mute",
            _ => "JARVIS Zero — Standby (Tepuk 2x / Ctrl+Alt+Space)",
        };
        let _ = tray.set_tooltip(Some(tip));
    }
}

pub fn summon_hud(app: &AppHandle, state: &AppState, reason: &str) {
    let Some(win) = app.get_webview_window("main") else {
        return;
    };
    let already_visible = win.is_visible().unwrap_or(false);

    if !already_visible {
        // Critical (ADR-004): capture previously active window handle BEFORE HUD steals focus (Q46 + Phase 3 Auto-Type).
        let hwnd = capture_foreground_hwnd();
        *state.prev_hwnd.lock().unwrap() = hwnd;

        if let Some(rect) = get_cursor_monitor_work_area() {
            // v3.0 Full-Screen Cyber-Vignette Display over cursor monitor
            let w = rect.width.max(900) as u32;
            let h = rect.height.max(580) as u32;
            let _ = win.set_position(PhysicalPosition::new(rect.x, rect.y));
            let _ = win.set_size(PhysicalSize::new(w, h));
        }
        let _ = win.show();
        let _ = win.set_focus();

        // Non-blocking FFT streaming toggle so HUD summon stays instant (<5ms).
        let sup = Arc::clone(&state.supervisor);
        std::thread::spawn(move || {
            let _ = sup.send_request(
                "audio_wake",
                "audio.set_fft_streaming",
                json!({"enabled": true}),
                Duration::from_secs(2),
            );
        });

        *state.current_tray_state.lock().unwrap() = "listening".to_string();
        update_tray_icon_state(app, "listening");
        let _ = app.emit("jarvis://summoned", json!({"reason": reason}));
    } else {
        let _ = win.set_focus();
        let _ = app.emit("jarvis://retriggered", json!({"reason": reason}));
    }
}

pub fn toggle_mic_mute_blocking(
    app: &AppHandle,
    settings: &Arc<Mutex<SettingsStore>>,
    supervisor: &Arc<WorkerSupervisor>,
    current_tray_state: &Arc<Mutex<String>>,
) -> Result<bool, String> {
    let mut cfg = settings.lock().unwrap().load().map_err(|e| e.to_string())?;
    cfg.mic_muted = !cfg.mic_muted;
    let saved = settings
        .lock()
        .unwrap()
        .save(&cfg)
        .map_err(|e| e.to_string())?;
    let _ = supervisor.send_request(
        "audio_wake",
        "audio.set_muted",
        json!({"muted": saved.mic_muted}),
        Duration::from_secs(2),
    );
    let next_tray = if saved.mic_muted { "muted" } else { "standby" };
    *current_tray_state.lock().unwrap() = next_tray.to_string();
    update_tray_icon_state(app, next_tray);
    Ok(saved.mic_muted)
}

#[tauri::command]
pub async fn get_settings(state: State<'_, AppState>) -> Result<JarvisSettings, String> {
    let settings = Arc::clone(&state.settings);
    tauri::async_runtime::spawn_blocking(move || {
        settings.lock().unwrap().load().map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn update_settings(
    app: AppHandle,
    state: State<'_, AppState>,
    settings: JarvisSettings,
) -> Result<JarvisSettings, String> {
    let settings_store = Arc::clone(&state.settings);
    let supervisor = Arc::clone(&state.supervisor);
    let db = Arc::clone(&state.db);
    let tray_slot = Arc::clone(&state.current_tray_state);

    tauri::async_runtime::spawn_blocking(move || {
        let saved = settings_store
            .lock()
            .unwrap()
            .save(&settings)
            .map_err(|e| e.to_string())?;

        let _ = supervisor.send_request(
            "audio_wake",
            "audio.update_config",
            json!({
                "sensitivity_multiplier": saved.sensitivity_multiplier,
                "adaptive_noise_floor": saved.adaptive_noise_floor,
                "min_interval_ms": saved.min_interval_ms,
                "max_interval_ms": saved.max_interval_ms,
                "cooldown_ms": saved.cooldown_ms,
                "loopback_suppression": saved.loopback_suppression,
            }),
            Duration::from_secs(2),
        );
        let _ = supervisor.send_request(
            "audio_wake",
            "audio.set_muted",
            json!({"muted": saved.mic_muted}),
            Duration::from_secs(2),
        );
        let _ = supervisor.send_request(
            "audio_wake",
            "gesture.configure",
            json!({
                "triple_clap_enabled": saved.triple_clap_enabled,
                "triple_clap_command": saved.triple_clap_command,
            }),
            Duration::from_secs(2),
        );
        let _ = supervisor.send_request(
            "stt_parser",
            "tts.set_muted",
            json!({"muted": saved.tts_muted}),
            Duration::from_secs(2),
        );

        if let Ok(exe) = std::env::current_exe() {
            let _ = set_windows_autostart(saved.autostart_windows, &exe.to_string_lossy());
        }

        let tray_state = if saved.mic_muted {
            "muted"
        } else {
            "standby"
        };
        *tray_slot.lock().unwrap() = tray_state.to_string();
        update_tray_icon_state(&app, tray_state);

        let _ = db
            .lock()
            .unwrap()
            .log_action("update_settings", "ok", 4, None, None);

        Ok(saved)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn get_telemetry(state: State<'_, AppState>) -> Result<TelemetrySnapshot, String> {
    let supervisor = Arc::clone(&state.supervisor);
    let telemetry = Arc::clone(&state.telemetry);
    tauri::async_runtime::spawn_blocking(move || {
        let workers = supervisor.list_workers();
        telemetry.lock().unwrap().collect(workers)
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn get_workers(state: State<'_, AppState>) -> Result<Vec<WorkerInfo>, String> {
    let supervisor = Arc::clone(&state.supervisor);
    tauri::async_runtime::spawn_blocking(move || supervisor.list_workers())
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn restart_worker(state: State<'_, AppState>, name: String) -> Result<u32, String> {
    let supervisor = Arc::clone(&state.supervisor);
    let db = Arc::clone(&state.db);
    tauri::async_runtime::spawn_blocking(move || {
        let t0 = Instant::now();
        let res = supervisor.restart_worker(&name);
        let ms = t0.elapsed().as_millis() as i64;
        match res {
            Ok(pid) => {
                let _ = db.lock().unwrap().log_action(
                    &format!("restart_worker:{name}"),
                    "ok",
                    ms,
                    None,
                    None,
                );
                Ok(pid)
            }
            Err(err) => {
                let msg = err.to_string();
                let _ = db.lock().unwrap().log_action(
                    &format!("restart_worker:{name}"),
                    "error",
                    ms,
                    Some(&msg),
                    None,
                );
                Err(msg)
            }
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn send_audio_rpc(
    state: State<'_, AppState>,
    method: String,
    params: Option<Value>,
) -> Result<Value, String> {
    let supervisor = Arc::clone(&state.supervisor);
    tauri::async_runtime::spawn_blocking(move || {
        supervisor
            .send_request(
                "audio_wake",
                &method,
                params.unwrap_or_else(|| json!({})),
                Duration::from_secs(6),
            )
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn send_worker_rpc(
    state: State<'_, AppState>,
    worker: String,
    method: String,
    params: Option<Value>,
) -> Result<Value, String> {
    let supervisor = Arc::clone(&state.supervisor);
    tauri::async_runtime::spawn_blocking(move || {
        supervisor
            .send_request(
                &worker,
                &method,
                params.unwrap_or_else(|| json!({})),
                Duration::from_secs(18),
            )
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub fn show_hud(app: AppHandle, state: State<'_, AppState>) {
    summon_hud(&app, &state, "manual");
}

#[tauri::command]
pub fn hide_hud(app: AppHandle, win: WebviewWindow, state: State<'_, AppState>) {
    let _ = win.hide();
    let sup = Arc::clone(&state.supervisor);
    std::thread::spawn(move || {
        let _ = sup.send_request(
            "audio_wake",
            "audio.set_fft_streaming",
            json!({"enabled": false}),
            Duration::from_secs(2),
        );
    });
    let settings = Arc::clone(&state.settings);
    let tray_slot = Arc::clone(&state.current_tray_state);
    std::thread::spawn(move || {
        let muted = settings
            .lock()
            .unwrap()
            .load()
            .map(|s| s.mic_muted)
            .unwrap_or(false);
        let next_tray = if muted { "muted" } else { "standby" };
        *tray_slot.lock().unwrap() = next_tray.to_string();
        update_tray_icon_state(&app, next_tray);
    });
}

#[tauri::command]
pub async fn toggle_mic_mute(app: AppHandle, state: State<'_, AppState>) -> Result<bool, String> {
    let settings = Arc::clone(&state.settings);
    let supervisor = Arc::clone(&state.supervisor);
    let tray_slot = Arc::clone(&state.current_tray_state);
    tauri::async_runtime::spawn_blocking(move || {
        toggle_mic_mute_blocking(&app, &settings, &supervisor, &tray_slot)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn execute_command(
    app: AppHandle,
    state: State<'_, AppState>,
    command: String,
    confirmed: Option<bool>,
    region: Option<Value>,
) -> Result<Value, String> {
    let prev_hwnd = *state.prev_hwnd.lock().unwrap();
    let supervisor = Arc::clone(&state.supervisor);
    let settings = Arc::clone(&state.settings);
    let tray_slot = Arc::clone(&state.current_tray_state);
    let lower = command.trim().to_lowercase();

    let is_screenshot = lower.contains("screenshot")
        || lower == "ss"
        || lower.starts_with("ss ")
        || lower.contains("tangkap layar")
        || lower.contains("capture screen")
        || lower.contains("capture full screen")
        || lower.contains("jepret layar");

    let main_win = app.get_webview_window("main");
    if is_screenshot {
        if let Some(ref win) = main_win {
            let _ = win.hide();
        }
    }

    let app_clone = app.clone();
    let res = tauri::async_runtime::spawn_blocking(move || {
        if is_screenshot {
            std::thread::sleep(Duration::from_millis(150));
        }

        if confirmed == Some(true)
            && (lower.contains("ketik") || lower.contains("autotype") || lower.contains("auto type"))
            && prev_hwnd != 0
        {
            let _ = restore_foreground_hwnd(prev_hwnd);
        }

        let rpc_res = supervisor.send_request(
            "dispatcher",
            "dispatcher.execute",
            json!({
                "command": command,
                "prev_hwnd": prev_hwnd,
                "confirmed": confirmed.unwrap_or(false),
                "region": region,
                "skip_screenshot_delay": true,
            }),
            Duration::from_secs(25),
        );

        rpc_res.map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?;

    if is_screenshot {
        if let Some(ref win) = main_win {
            let _ = win.show();
            let _ = win.set_focus();
        }
    }

    let payload = res?;

    if payload["action"] == "hide" {
        if let Some(win) = main_win {
            let _ = win.hide();
            let sup = Arc::clone(&state.supervisor);
            std::thread::spawn(move || {
                let _ = sup.send_request(
                    "audio_wake",
                    "audio.set_fft_streaming",
                    json!({"enabled": false}),
                    Duration::from_secs(2),
                );
            });
            std::thread::spawn(move || {
                let muted = settings
                    .lock()
                    .unwrap()
                    .load()
                    .map(|s| s.mic_muted)
                    .unwrap_or(false);
                let next_tray = if muted { "muted" } else { "standby" };
                *tray_slot.lock().unwrap() = next_tray.to_string();
                update_tray_icon_state(&app_clone, next_tray);
            });
        }
    }

    Ok(payload)
}

#[tauri::command]
pub async fn execute_phase1_command(
    app: AppHandle,
    state: State<'_, AppState>,
    command: String,
) -> Result<Value, String> {
    execute_command(app, state, command, None, None).await
}

#[tauri::command]
pub async fn undo_last_action(
    state: State<'_, AppState>,
    action_id: Option<i64>,
) -> Result<Value, String> {
    let supervisor = Arc::clone(&state.supervisor);
    tauri::async_runtime::spawn_blocking(move || {
        supervisor
            .send_request(
                "dispatcher",
                "dispatcher.undo",
                json!({"action_id": action_id}),
                Duration::from_secs(12),
            )
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn resolve_disambiguation(
    state: State<'_, AppState>,
    choice: Value,
    confirmed: Option<bool>,
) -> Result<Value, String> {
    let prev_hwnd = *state.prev_hwnd.lock().unwrap();
    let supervisor = Arc::clone(&state.supervisor);
    tauri::async_runtime::spawn_blocking(move || {
        supervisor
            .send_request(
                "dispatcher",
                "dispatcher.disambiguate",
                json!({
                    "choice": choice,
                    "prev_hwnd": prev_hwnd,
                    "confirmed": confirmed.unwrap_or(false),
                }),
                Duration::from_secs(18),
            )
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn fill_command_slot(
    state: State<'_, AppState>,
    intent: String,
    slot_name: String,
    value: String,
    slots: Option<Value>,
    confirmed: Option<bool>,
) -> Result<Value, String> {
    let prev_hwnd = *state.prev_hwnd.lock().unwrap();
    let supervisor = Arc::clone(&state.supervisor);
    tauri::async_runtime::spawn_blocking(move || {
        supervisor
            .send_request(
                "dispatcher",
                "dispatcher.fill_slot",
                json!({
                    "intent": intent,
                    "slot_name": slot_name,
                    "value": value,
                    "slots": slots,
                    "prev_hwnd": prev_hwnd,
                    "confirmed": confirmed.unwrap_or(false),
                }),
                Duration::from_secs(18),
            )
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

fn percent_encode(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    for b in input.as_bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(*b as char);
            }
            b' ' => out.push_str("%20"),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

#[tauri::command]
pub fn open_sticky_card(
    app: AppHandle,
    state: State<'_, AppState>,
    card_id: String,
    title: String,
    content: String,
) -> Result<String, String> {
    let sanitized: String = card_id
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_')
        .collect();
    let safe_id = if sanitized.is_empty() {
        "holo".to_string()
    } else {
        sanitized
    };
    let label = format!("sticky-{safe_id}");
    let card_payload = json!({
        "card_id": safe_id,
        "title": title,
        "content": content,
    });
    state
        .sticky_cards
        .lock()
        .unwrap()
        .insert(safe_id.clone(), card_payload.clone());

    if let Some(existing) = app.get_webview_window(&label) {
        let _ = existing.show();
        let _ = existing.set_focus();
        let _ = existing.emit("jarvis://sticky_update", card_payload);
        return Ok(label);
    }

    let url_path = format!(
        "index.html?sticky={safe_id}&title={}&content={}",
        percent_encode(&title),
        percent_encode(&content),
    );
    WebviewWindowBuilder::new(&app, &label, WebviewUrl::App(url_path.into()))
        .title(&title)
        .inner_size(360.0, 260.0)
        .min_inner_size(240.0, 160.0)
        .decorations(false)
        .transparent(true)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(true)
        .build()
        .map_err(|e| e.to_string())?;

    let _ = app.emit("jarvis://sticky_update", card_payload);

    Ok(label)
}

#[tauri::command]
pub fn get_sticky_card(state: State<'_, AppState>, card_id: String) -> Option<Value> {
    state.sticky_cards.lock().unwrap().get(&card_id).cloned()
}

#[tauri::command]
pub async fn get_action_log(
    state: State<'_, AppState>,
    limit: Option<usize>,
) -> Result<Vec<ActionLogEntry>, String> {
    let db = Arc::clone(&state.db);
    tauri::async_runtime::spawn_blocking(move || {
        db.lock()
            .unwrap()
            .recent_actions(limit.unwrap_or(25))
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn get_vault_cards(
    state: State<'_, AppState>,
    limit: Option<usize>,
) -> Result<Vec<VaultCard>, String> {
    let db = Arc::clone(&state.db);
    tauri::async_runtime::spawn_blocking(move || {
        db.lock()
            .unwrap()
            .list_vault_cards(limit.unwrap_or(12))
            .map_err(|e| e.to_string())
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn open_local_path(path: String) -> Result<bool, String> {
    let clean = path.trim().to_string();
    if clean.is_empty() {
        return Err("Path kosong.".to_string());
    }
    tauri::async_runtime::spawn_blocking(move || {
        #[cfg(target_os = "windows")]
        {
            if clean.starts_with("http://") || clean.starts_with("https://") {
                std::process::Command::new("cmd")
                    .args(["/C", "start", "", &clean])
                    .spawn()
                    .map_err(|e| e.to_string())?;
                return Ok(true);
            }
            std::process::Command::new("explorer")
                .arg(&clean)
                .spawn()
                .map_err(|e| e.to_string())?;
            Ok(true)
        }
        #[cfg(not(target_os = "windows"))]
        {
            let _ = clean;
            Ok(false)
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub fn get_paths_info(state: State<'_, AppState>) -> Value {
    json!({
        "root": state.paths.root.to_string_lossy(),
        "vault_dir": state.paths.vault_dir.to_string_lossy(),
        "clap_profile": state.paths.clap_profile.to_string_lossy(),
        "skills_dir": state.paths.skills_dir.to_string_lossy(),
    })
}
