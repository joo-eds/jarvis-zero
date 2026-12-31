use crate::supervisor::WorkerInfo;
use serde::{Deserialize, Serialize};
use std::time::Instant;
use sysinfo::{Components, Networks, Pid, System};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TelemetrySnapshot {
    pub cpu_percent: f32,
    pub ram_used_mb: f64,
    pub ram_total_mb: f64,
    pub jarvis_ram_mb: f64,
    pub gpu_percent: Option<f32>,
    pub temp_celsius: Option<f32>,
    pub battery_percent: Option<f32>,
    pub net_rx_kbps: f64,
    pub net_tx_kbps: f64,
    pub online: bool,
    pub workers: Vec<WorkerInfo>,
}

pub struct TelemetryCollector {
    sys: System,
    networks: Networks,
    components: Components,
    last_poll: Instant,
    last_rx_bytes: u64,
    last_tx_bytes: u64,
}

impl Default for TelemetryCollector {
    fn default() -> Self {
        Self::new()
    }
}

impl TelemetryCollector {
    pub fn new() -> Self {
        let mut sys = System::new_all();
        sys.refresh_cpu_usage();
        sys.refresh_memory();
        let networks = Networks::new_with_refreshed_list();
        let components = Components::new_with_refreshed_list();
        let (rx, tx) = Self::sum_net_bytes(&networks);
        Self {
            sys,
            networks,
            components,
            last_poll: Instant::now(),
            last_rx_bytes: rx,
            last_tx_bytes: tx,
        }
    }

    fn sum_net_bytes(networks: &Networks) -> (u64, u64) {
        networks
            .iter()
            .filter(|(name, _)| !name.starts_with("lo"))
            .fold((0u64, 0u64), |(rx, tx), (_, data)| {
                (rx + data.total_received(), tx + data.total_transmitted())
            })
    }

    pub fn collect(&mut self, workers: Vec<WorkerInfo>) -> TelemetrySnapshot {
        self.sys.refresh_cpu_usage();
        self.sys.refresh_memory();
        self.networks.refresh();
        self.components.refresh();

        let self_pid = Pid::from_u32(std::process::id());
        self.sys
            .refresh_processes(sysinfo::ProcessesToUpdate::Some(&[self_pid]), true);
        let mut jarvis_bytes = self
            .sys
            .process(self_pid)
            .map(|p| p.memory())
            .unwrap_or(0);

        // Sum worker subprocess memory too so RAM telemetry reflects true total budget.
        let worker_pids: Vec<Pid> = workers
            .iter()
            .filter_map(|w| w.pid.map(Pid::from_u32))
            .collect();
        if !worker_pids.is_empty() {
            self.sys
                .refresh_processes(sysinfo::ProcessesToUpdate::Some(&worker_pids), true);
            for pid in worker_pids {
                if let Some(proc_info) = self.sys.process(pid) {
                    jarvis_bytes += proc_info.memory();
                }
            }
        }

        let elapsed = self.last_poll.elapsed().as_secs_f64().max(0.05);
        let (rx_now, tx_now) = Self::sum_net_bytes(&self.networks);
        let net_rx_kbps = ((rx_now.saturating_sub(self.last_rx_bytes)) as f64 / 1024.0) / elapsed;
        let net_tx_kbps = ((tx_now.saturating_sub(self.last_tx_bytes)) as f64 / 1024.0) / elapsed;
        self.last_rx_bytes = rx_now;
        self.last_tx_bytes = tx_now;
        self.last_poll = Instant::now();

        let temp_celsius = self
            .components
            .iter()
            .map(|c| c.temperature())
            .filter(|t| t.is_finite() && *t > 0.0 && *t < 120.0)
            .reduce(f32::max);

        let online = self
            .networks
            .iter()
            .any(|(name, data)| !name.starts_with("lo") && data.total_received() > 0);

        let cpu_raw = self.sys.global_cpu_usage();
        let cpu_percent = if cpu_raw.is_finite() {
            cpu_raw.clamp(0.0, 100.0)
        } else {
            0.0
        };

        TelemetrySnapshot {
            cpu_percent,
            ram_used_mb: self.sys.used_memory() as f64 / (1024.0 * 1024.0),
            ram_total_mb: self.sys.total_memory() as f64 / (1024.0 * 1024.0),
            jarvis_ram_mb: jarvis_bytes as f64 / (1024.0 * 1024.0),
            gpu_percent: None, // Honest null when no NVML/PDH GPU sensor is wired (see DEFERRALS.md).
            temp_celsius,
            battery_percent: read_battery_percent(),
            net_rx_kbps,
            net_tx_kbps,
            online,
            workers,
        }
    }
}

#[cfg(target_os = "linux")]
fn read_battery_percent() -> Option<f32> {
    let entries = std::fs::read_dir("/sys/class/power_supply").ok()?;
    for entry in entries.flatten() {
        let path = entry.path();
        let cap = path.join("capacity");
        if cap.exists() {
            if let Ok(text) = std::fs::read_to_string(cap) {
                if let Ok(val) = text.trim().parse::<f32>() {
                    return Some(val.clamp(0.0, 100.0));
                }
            }
        }
    }
    None
}

#[cfg(not(target_os = "linux"))]
fn read_battery_percent() -> Option<f32> {
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn collects_valid_real_system_telemetry() {
        let mut collector = TelemetryCollector::new();
        let snap = collector.collect(Vec::new());
        assert!(snap.cpu_percent.is_finite());
        assert!(snap.ram_total_mb > 100.0);
        assert!(snap.ram_used_mb > 0.0);
        assert!(snap.jarvis_ram_mb >= 0.0);
        assert!(snap.net_rx_kbps >= 0.0);
        assert!(snap.net_tx_kbps >= 0.0);
    }
}
