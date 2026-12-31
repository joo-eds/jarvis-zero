pub mod config;
pub mod db;
pub mod ipc;
pub mod paths;
pub mod supervisor;
pub mod telemetry;
pub mod window_win;

pub use config::{JarvisSettings, SettingsStore};
pub use db::{ActionLogEntry, JarvisDb, VaultCard};
pub use ipc::{RpcError, RpcNotification, RpcRequest, RpcResponse};
pub use paths::JarvisPaths;
pub use supervisor::{
    start_local_rpc_bridge, NotificationCallback, WorkerInfo, WorkerState, WorkerSupervisor,
};
pub use telemetry::{TelemetryCollector, TelemetrySnapshot};
pub use window_win::{
    capture_foreground_hwnd, get_cursor_monitor_work_area, restore_foreground_hwnd,
    set_windows_autostart, MonitorRect,
};
