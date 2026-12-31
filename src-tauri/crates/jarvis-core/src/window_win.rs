use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
pub struct MonitorRect {
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
}

#[cfg(target_os = "windows")]
pub fn capture_foreground_hwnd() -> isize {
    use windows_sys::Win32::UI::WindowsAndMessaging::GetForegroundWindow;
    // SAFETY: GetForegroundWindow takes no pointers and returns null (0) if none.
    unsafe { GetForegroundWindow() as isize }
}

#[cfg(not(target_os = "windows"))]
pub fn capture_foreground_hwnd() -> isize {
    0
}

#[cfg(target_os = "windows")]
pub fn restore_foreground_hwnd(hwnd: isize) -> bool {
    use windows_sys::Win32::Foundation::HWND;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        IsWindow, SetForegroundWindow, ShowWindow, SW_RESTORE,
    };
    if hwnd == 0 {
        return false;
    }
    let handle = hwnd as HWND;
    // SAFETY: Win32 handle validity is checked with IsWindow before restoring focus.
    unsafe {
        if IsWindow(handle) == 0 {
            return false;
        }
        let _ = ShowWindow(handle, SW_RESTORE);
        SetForegroundWindow(handle) != 0
    }
}

#[cfg(not(target_os = "windows"))]
pub fn restore_foreground_hwnd(_hwnd: isize) -> bool {
    false
}

#[cfg(target_os = "windows")]
pub fn get_cursor_monitor_work_area() -> Option<MonitorRect> {
    use windows_sys::Win32::Foundation::POINT;
    use windows_sys::Win32::Graphics::Gdi::{
        GetMonitorInfoW, MonitorFromPoint, MONITORINFO, MONITOR_DEFAULTTONEAREST,
    };
    use windows_sys::Win32::UI::WindowsAndMessaging::GetCursorPos;

    // SAFETY: Stack-allocated POINT and MONITORINFO initialized with cbSize before Win32 call.
    unsafe {
        let mut pt = POINT { x: 0, y: 0 };
        if GetCursorPos(&mut pt) == 0 {
            return None;
        }
        let hmon = MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST);
        if hmon.is_null() {
            return None;
        }
        let mut info: MONITORINFO = std::mem::zeroed();
        info.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
        if GetMonitorInfoW(hmon, &mut info) == 0 {
            return None;
        }
        let rc = info.rcWork;
        Some(MonitorRect {
            x: rc.left,
            y: rc.top,
            width: rc.right - rc.left,
            height: rc.bottom - rc.top,
        })
    }
}

#[cfg(not(target_os = "windows"))]
pub fn get_cursor_monitor_work_area() -> Option<MonitorRect> {
    None
}

#[cfg(target_os = "windows")]
pub fn set_windows_autostart(enabled: bool, exe_path: &str) -> Result<(), String> {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::System::Registry::{
        RegCloseKey, RegDeleteValueW, RegOpenKeyExW, RegSetValueExW, HKEY, HKEY_CURRENT_USER,
        KEY_SET_VALUE, REG_SZ,
    };

    fn to_wide(s: &str) -> Vec<u16> {
        OsStr::new(s).encode_wide().chain(Some(0)).collect()
    }

    let subkey = to_wide("Software\\Microsoft\\Windows\\CurrentVersion\\Run");
    let value_name = to_wide("JarvisZero");
    let mut hkey: HKEY = std::ptr::null_mut();

    // SAFETY: Valid null-terminated UTF-16 buffers passed to HKCU Run registry key APIs.
    unsafe {
        let open_res = RegOpenKeyExW(
            HKEY_CURRENT_USER,
            subkey.as_ptr(),
            0,
            KEY_SET_VALUE,
            &mut hkey,
        );
        if open_res != 0 {
            return Err(format!("RegOpenKeyExW failed with code {open_res}"));
        }
        let res = if enabled {
            let quoted = format!("\"{exe_path}\"");
            let data = to_wide(&quoted);
            let byte_len = (data.len() * std::mem::size_of::<u16>()) as u32;
            RegSetValueExW(
                hkey,
                value_name.as_ptr(),
                0,
                REG_SZ,
                data.as_ptr() as *const u8,
                byte_len,
            )
        } else {
            RegDeleteValueW(hkey, value_name.as_ptr())
        };
        let _ = RegCloseKey(hkey);
        if res != 0 && enabled {
            return Err(format!("Registry update failed with code {res}"));
        }
        Ok(())
    }
}

#[cfg(not(target_os = "windows"))]
pub fn set_windows_autostart(_enabled: bool, _exe_path: &str) -> Result<(), String> {
    Ok(())
}

#[cfg(all(test, not(target_os = "windows")))]
mod tests {
    use super::*;

    #[test]
    fn non_windows_stubs_are_safe() {
        let hwnd = capture_foreground_hwnd();
        assert_eq!(hwnd, 0);
        assert!(!restore_foreground_hwnd(0));
        assert!(set_windows_autostart(false, "jarvis-zero.exe").is_ok());
    }
}
