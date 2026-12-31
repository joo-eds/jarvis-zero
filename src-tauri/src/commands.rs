use jarvis_core::{
    capture_foreground_hwnd, get_cursor_monitor_work_area, set_windows_autostart, ActionLogEntry,
    JarvisDb, JarvisPaths, JarvisSettings, SettingsStore, TelemetryCollector, TelemetrySnapshot,
    VaultCard, WorkerInfo, WorkerSupervisor,
};
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, State, WebviewWindow};

pub struct AppState {
    pub paths: JarvisPaths,
    pub settings: Mutex<SettingsStore>,
    pub db: Mutex<JarvisDb>,
    pub supervisor: Arc<WorkerSupervisor>,
    pub telemetry: Mutex<TelemetryCollector>,
    pub prev_hwnd: Mutex<isize>,
    pub current_tray_state: Mutex<String>,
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
            let w = 1140;
            let h = 720;
            let pos_x = rect.x + (rect.width - w).max(0) / 2;
            let pos_y = rect.y + (rect.height - h).max(0) / 2;
            let _ = win.set_position(PhysicalPosition::new(pos_x, pos_y));
        }
        let _ = win.show();
        let _ = win.set_focus();
        let _ = state.supervisor.send_request(
            "audio_wake",
            "audio.set_fft_streaming",
            json!({"enabled": true}),
            Duration::from_secs(2),
        );
        *state.current_tray_state.lock().unwrap() = "listening".to_string();
        update_tray_icon_state(app, "listening");
        let _ = app.emit("jarvis://summoned", json!({"reason": reason}));
    } else {
        let _ = win.set_focus();
        let _ = app.emit("jarvis://retriggered", json!({"reason": reason}));
    }
}

#[tauri::command]
pub fn get_settings(state: State<'_, AppState>) -> Result<JarvisSettings, String> {
    state.settings.lock().unwrap().load().map_err(|e| e.to_string())
}

#[tauri::command]
pub fn update_settings(
    app: AppHandle,
    state: State<'_, AppState>,
    settings: JarvisSettings,
) -> Result<JarvisSettings, String> {
    let saved = state
        .settings
        .lock()
        .unwrap()
        .save(&settings)
        .map_err(|e| e.to_string())?;

    let _ = state.supervisor.send_request(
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
    let _ = state.supervisor.send_request(
        "audio_wake",
        "audio.set_muted",
        json!({"muted": saved.mic_muted}),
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
    *state.current_tray_state.lock().unwrap() = tray_state.to_string();
    update_tray_icon_state(&app, tray_state);

    let _ = state
        .db
        .lock()
        .unwrap()
        .log_action("update_settings", "ok", 4, None, None);

    Ok(saved)
}

#[tauri::command]
pub fn get_telemetry(state: State<'_, AppState>) -> TelemetrySnapshot {
    let workers = state.supervisor.list_workers();
    state.telemetry.lock().unwrap().collect(workers)
}

#[tauri::command]
pub fn get_workers(state: State<'_, AppState>) -> Vec<WorkerInfo> {
    state.supervisor.list_workers()
}

#[tauri::command]
pub fn restart_worker(state: State<'_, AppState>, name: String) -> Result<u32, String> {
    let t0 = Instant::now();
    let res = state.supervisor.restart_worker(&name);
    let ms = t0.elapsed().as_millis() as i64;
    match res {
        Ok(pid) => {
            let _ = state.db.lock().unwrap().log_action(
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
            let _ = state.db.lock().unwrap().log_action(
                &format!("restart_worker:{name}"),
                "error",
                ms,
                Some(&msg),
                None,
            );
            Err(msg)
        }
    }
}

#[tauri::command]
pub fn send_audio_rpc(
    state: State<'_, AppState>,
    method: String,
    params: Option<Value>,
) -> Result<Value, String> {
    state
        .supervisor
        .send_request(
            "audio_wake",
            &method,
            params.unwrap_or_else(|| json!({})),
            Duration::from_secs(6),
        )
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn show_hud(app: AppHandle, state: State<'_, AppState>) {
    summon_hud(&app, &state, "manual");
}

#[tauri::command]
pub fn hide_hud(app: AppHandle, win: WebviewWindow, state: State<'_, AppState>) {
    let _ = win.hide();
    let _ = state.supervisor.send_request(
        "audio_wake",
        "audio.set_fft_streaming",
        json!({"enabled": false}),
        Duration::from_secs(2),
    );
    let muted = state
        .settings
        .lock()
        .unwrap()
        .load()
        .map(|s| s.mic_muted)
        .unwrap_or(false);
    let next_tray = if muted { "muted" } else { "standby" };
    *state.current_tray_state.lock().unwrap() = next_tray.to_string();
    update_tray_icon_state(&app, next_tray);
}

#[tauri::command]
pub fn toggle_mic_mute(app: AppHandle, state: State<'_, AppState>) -> Result<bool, String> {
    let mut cfg = state.settings.lock().unwrap().load().map_err(|e| e.to_string())?;
    cfg.mic_muted = !cfg.mic_muted;
    let saved = state
        .settings
        .lock()
        .unwrap()
        .save(&cfg)
        .map_err(|e| e.to_string())?;
    let _ = state.supervisor.send_request(
        "audio_wake",
        "audio.set_muted",
        json!({"muted": saved.mic_muted}),
        Duration::from_secs(2),
    );
    let next_tray = if saved.mic_muted { "muted" } else { "standby" };
    *state.current_tray_state.lock().unwrap() = next_tray.to_string();
    update_tray_icon_state(&app, next_tray);
    Ok(saved.mic_muted)
}

#[tauri::command]
pub fn execute_phase1_command(
    app: AppHandle,
    state: State<'_, AppState>,
    command: String,
) -> Result<Value, String> {
    let t0 = Instant::now();
    let lower = command.trim().to_lowercase();
    let (action, message, status) = match lower.as_str() {
        "tutup" | "tidur" | "selesai" | "diam" => {
            if let Some(win) = app.get_webview_window("main") {
                hide_hud(app.clone(), win, state.clone());
            }
            ("hide", "HUD disembunyikan ke System Tray.", "ok")
        }
        "training" | "latih tepuk" | "clap wizard" => {
            ("navigate:trainer", "Membuka Clap Training Wizard.", "ok")
        }
        "settings" | "pengaturan" => ("navigate:settings", "Membuka GUI Settings.", "ok"),
        "workers" | "status" => ("navigate:workers", "Membuka Workers & Diagnostik.", "ok"),
        "test clap" | "simulasi tepuk" => {
            let _ = state.supervisor.send_request(
                "audio_wake",
                "trainer.cancel",
                json!({}),
                Duration::from_secs(2),
            );
            let res = state
                .supervisor
                .send_request(
                    "audio_wake",
                    "audio.inject_test_double_clap",
                    json!({"interval_ms": 280}),
                    Duration::from_secs(5),
                )
                .map_err(|e| e.to_string())?;
            let msg = if res["triggered"] == true {
                "Simulasi tepuk 2x diterima DSP/MFCC!"
            } else {
                "Simulasi tepuk 2x ditolak (cek threshold/cooldown)."
            };
            ("test_clap", msg, "ok")
        }
        _ => (
            "unrecognized_p1",
            "Parser suara penuh (3-lapis + Whisper) masuk Fase 2. Coba: training, settings, workers, test clap, tutup.",
            "info",
        ),
    };
    let ms = t0.elapsed().as_millis() as i64;
    let _ = state
        .db
        .lock()
        .unwrap()
        .log_action(&command, status, ms, None, None);

    Ok(json!({
        "action": action,
        "message": message,
        "status": status,
        "duration_ms": ms,
        "prev_hwnd": *state.prev_hwnd.lock().unwrap(),
    }))
}

#[tauri::command]
pub fn get_action_log(state: State<'_, AppState>, limit: Option<usize>) -> Result<Vec<ActionLogEntry>, String> {
    state
        .db
        .lock()
        .unwrap()
        .recent_actions(limit.unwrap_or(25))
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn get_vault_cards(state: State<'_, AppState>, limit: Option<usize>) -> Result<Vec<VaultCard>, String> {
    let cards = state
        .db
        .lock()
        .unwrap()
        .list_vault_cards(limit.unwrap_or(12))
        .map_err(|e| e.to_string())?;
    Ok(cards)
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
