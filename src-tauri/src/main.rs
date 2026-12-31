#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod commands;

use commands::{
    execute_command, execute_phase1_command, fill_command_slot, get_action_log, get_paths_info,
    get_settings, get_sticky_card, get_telemetry, get_vault_cards, get_workers, hide_hud,
    open_local_path, open_sticky_card, resolve_disambiguation, restart_worker, send_audio_rpc,
    send_worker_rpc, show_hud, summon_hud, toggle_mic_mute, toggle_mic_mute_blocking,
    undo_last_action, update_settings, AppState,
};
use jarvis_core::{
    start_local_rpc_bridge, JarvisDb, JarvisPaths, NotificationCallback, SettingsStore,
    TelemetryCollector, WorkerSupervisor,
};
use serde_json::json;
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{Emitter, Manager};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

fn find_repo_root_and_python() -> (PathBuf, PathBuf) {
    let cwd = std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()));

    let mut root_candidates: Vec<PathBuf> = Vec::new();
    if let Ok(env_root) = std::env::var("JARVIS_REPO_ROOT") {
        let trimmed = env_root.trim();
        if !trimmed.is_empty() {
            root_candidates.push(PathBuf::from(trimmed));
        }
    }
    root_candidates.push(cwd.clone());
    if let Some(ref dir) = exe_dir {
        root_candidates.push(dir.clone());
        root_candidates.push(dir.join("resources"));
        root_candidates.push(dir.join("_up_"));
    }

    let candidate = root_candidates
        .into_iter()
        .find(|p| p.join("workers").is_dir())
        .unwrap_or_else(|| {
            PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .parent()
                .unwrap_or(&cwd)
                .to_path_buf()
        });

    let python_bin = if let Ok(env_py) = std::env::var("JARVIS_PYTHON") {
        let trimmed = env_py.trim();
        if !trimmed.is_empty() {
            PathBuf::from(trimmed)
        } else if cfg!(target_os = "windows") {
            PathBuf::from("python")
        } else {
            PathBuf::from("python3")
        }
    } else {
        let candidate_venv = if cfg!(target_os = "windows") {
            candidate.join(".venv").join("Scripts").join("python.exe")
        } else {
            candidate.join(".venv").join("bin").join("python3")
        };
        let cwd_venv = if cfg!(target_os = "windows") {
            cwd.join(".venv").join("Scripts").join("python.exe")
        } else {
            cwd.join(".venv").join("bin").join("python3")
        };
        if candidate_venv.exists() {
            candidate_venv
        } else if cwd_venv.exists() {
            cwd_venv
        } else if cfg!(target_os = "windows") {
            PathBuf::from("python")
        } else {
            PathBuf::from("python3")
        }
    };
    (candidate, python_bin)
}

fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::from_default_env())
        .init();

    let paths = JarvisPaths::resolve().expect("failed to resolve Jarvis local directories");
    let settings_store =
        SettingsStore::open(&paths.settings_db).expect("failed to open settings.sqlite");
    let initial_settings = settings_store.load().unwrap_or_default();
    let db = JarvisDb::open(&paths.jarvis_db).expect("failed to open jarvis.db");

    // Seed an honest empty Vault welcome entry only if Vault index is empty.
    if db.list_vault_cards(1).map(|c| c.is_empty()).unwrap_or(false) {
        let _ = db.upsert_file_entry(
            "Jarvis Zero Local Vault",
            &paths.vault_dir.to_string_lossy(),
            "vault",
            0,
        );
    }

    let app_handle_slot: Arc<Mutex<Option<tauri::AppHandle>>> = Arc::new(Mutex::new(None));
    let cb_slot = Arc::clone(&app_handle_slot);
    let notify_cb: NotificationCallback = Arc::new(move |worker, method, params| {
        if let Some(app) = cb_slot.lock().unwrap().as_ref() {
            let _ = app.emit(
                "jarvis://worker_event",
                json!({"worker": worker, "method": method, "params": params}),
            );
            if worker == "audio_wake" && method == "clap.detected" {
                let state = app.state::<AppState>();
                summon_hud(app, &state, "clap.detected");
            }
        }
    });

    let supervisor = Arc::new(WorkerSupervisor::new(notify_cb));
    let bridge_env: Vec<(String, String)> = match start_local_rpc_bridge(Arc::clone(&supervisor)) {
        Ok((port, token)) => {
            tracing::info!("Singleton supervisor RPC bridge listening on 127.0.0.1:{port}");
            vec![
                ("JARVIS_SUPERVISOR_PORT".to_string(), port.to_string()),
                ("JARVIS_SUPERVISOR_TOKEN".to_string(), token),
            ]
        }
        Err(err) => {
            tracing::warn!("Could not start singleton RPC bridge: {err}");
            Vec::new()
        }
    };

    let (repo_root, python_bin) = find_repo_root_and_python();

    // Eager core workers (keep boot RAM/CPU light & receive all real-time notifications!)
    let eager_workers = [
        (
            "audio_wake",
            "Fase 1",
            "Hybrid DSP + MFCC double-clap wake worker, speaker ID & gestures",
            "workers.audio_wake.worker",
            Vec::new(),
        ),
        (
            "stt_parser",
            "Fase 2",
            "Faster-Whisper INT8, Silero VAD 2s, super-NLU & context stack",
            "workers.stt_parser.worker",
            Vec::new(),
        ),
        (
            "productivity",
            "Fase 3",
            "Tasks, timers, notes, reminders, clipboard, Vault, Everything-CLI & Win controls",
            "workers.productivity.worker",
            Vec::new(),
        ),
        (
            "automation",
            "Fase 6",
            "Proactive triggers, Focus Shield Pomodoro, workspaces & simple Routines",
            "workers.automation.worker",
            Vec::new(),
        ),
        (
            "dispatcher",
            "Fase 2-7",
            "Central command dispatcher routed via singleton Rust supervisor",
            "workers.common.dispatcher_worker",
            bridge_env,
        ),
    ];

    for (name, phase, desc, module_name, env) in eager_workers {
        if let Err(err) = supervisor.register_and_start_python_worker_with_env(
            name,
            phase,
            desc,
            python_bin.clone(),
            module_name,
            repo_root.clone(),
            Some(paths.root.clone()),
            false,
            env,
        ) {
            tracing::error!("Could not launch {name} worker: {err}");
        }
    }

    // Lazy on-demand workers (started automatically on first RPC — saves >50% idle RAM!)
    let lazy_workers = [
        (
            "vision",
            "Fase 3",
            "Windows.Media.Ocr screen reader & QR/barcode scanner",
            "workers.vision.worker",
        ),
        (
            "web_oauth",
            "Fase 4",
            "Web monitor, fetch, Google Calendar/Docs, Spotify OAuth2 & YouTube",
            "workers.web_oauth.worker",
        ),
        (
            "knowledge",
            "Fase 5",
            "Second Brain hybrid BM25+SVD RAG, extractive QA & knowledge graph",
            "workers.knowledge.worker",
        ),
        (
            "devtools",
            "Fase 7",
            "Git status/log/diff, listening ports, processes & safe script runner",
            "workers.devtools.worker",
        ),
    ];

    for (name, phase, desc, module_name) in lazy_workers {
        supervisor.register_lazy_python_worker(
            name,
            phase,
            desc,
            python_bin.clone(),
            module_name,
            repo_root.clone(),
            Some(paths.root.clone()),
            false,
            Vec::new(),
        );
    }

    let app_state = AppState {
        paths,
        settings: Arc::new(Mutex::new(settings_store)),
        db: Arc::new(Mutex::new(db)),
        supervisor,
        telemetry: Arc::new(Mutex::new(TelemetryCollector::new())),
        prev_hwnd: Arc::new(Mutex::new(0)),
        current_tray_state: Arc::new(Mutex::new(if initial_settings.mic_muted {
            "muted".to_string()
        } else {
            "standby".to_string()
        })),
        sticky_cards: Arc::new(Mutex::new(HashMap::new())),
    };

    tauri::Builder::default()
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .manage(app_state)
        .setup(move |app| {
            *app_handle_slot.lock().unwrap() = Some(app.handle().clone());

            // System Tray setup (Green=Standby, Cyan=Listening, Gray=Muted per Q17)
            let open_item = MenuItem::with_id(app, "open", "Buka HUD", true, None::<&str>)?;
            let mute_item =
                MenuItem::with_id(app, "mute", "Toggle Mute Mic", true, None::<&str>)?;
            let trainer_item =
                MenuItem::with_id(app, "trainer", "Clap Training Wizard", true, None::<&str>)?;
            let settings_item =
                MenuItem::with_id(app, "settings", "Settings", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Keluar", true, None::<&str>)?;
            let menu = Menu::with_items(
                app,
                &[&open_item, &mute_item, &trainer_item, &settings_item, &quit_item],
            )?;

            let tray_bytes: &[u8] = if initial_settings.mic_muted {
                include_bytes!("../icons/tray-muted.png")
            } else {
                include_bytes!("../icons/tray-standby.png")
            };
            let tray_img = tauri::image::Image::from_bytes(tray_bytes)?;

            TrayIconBuilder::with_id("jarvis-tray")
                .icon(tray_img)
                .menu(&menu)
                .tooltip("JARVIS Zero — Standby (Tepuk 2x / Ctrl+Alt+Space)")
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        let app = tray.app_handle();
                        let state = app.state::<AppState>();
                        summon_hud(app, &state, "tray");
                    }
                })
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "open" => {
                        let state = app.state::<AppState>();
                        summon_hud(app, &state, "tray_menu");
                    }
                    "mute" => {
                        let app_clone = app.clone();
                        let state = app.state::<AppState>();
                        let settings = Arc::clone(&state.settings);
                        let supervisor = Arc::clone(&state.supervisor);
                        let tray_slot = Arc::clone(&state.current_tray_state);
                        std::thread::spawn(move || {
                            let _ = toggle_mic_mute_blocking(
                                &app_clone,
                                &settings,
                                &supervisor,
                                &tray_slot,
                            );
                        });
                    }
                    "trainer" => {
                        let state = app.state::<AppState>();
                        summon_hud(app, &state, "tray_menu");
                        let _ = app.emit("jarvis://navigate", json!({"view": "trainer"}));
                    }
                    "settings" => {
                        let state = app.state::<AppState>();
                        summon_hud(app, &state, "tray_menu");
                        let _ = app.emit("jarvis://navigate", json!({"view": "settings"}));
                    }
                    "quit" => {
                        let state = app.state::<AppState>();
                        state.supervisor.shutdown_all();
                        app.exit(0);
                    }
                    _ => {}
                })
                .build(app)?;

            // Fallback global hotkey (Ctrl+Alt+Space per Q14)
            let shortcut = "Ctrl+Alt+Space";
            let _ = app.global_shortcut().on_shortcut(shortcut, |app, _sc, ev| {
                if ev.state() == ShortcutState::Pressed {
                    let state = app.state::<AppState>();
                    summon_hud(app, &state, "hotkey");
                }
            });

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_settings,
            update_settings,
            get_telemetry,
            get_workers,
            restart_worker,
            send_audio_rpc,
            send_worker_rpc,
            show_hud,
            hide_hud,
            toggle_mic_mute,
            execute_command,
            execute_phase1_command,
            undo_last_action,
            resolve_disambiguation,
            fill_command_slot,
            open_sticky_card,
            get_sticky_card,
            open_local_path,
            get_action_log,
            get_vault_cards,
            get_paths_info,
        ])
        .run(tauri::generate_context!())
        .expect("error while running JARVIS Zero Tauri application");
}
