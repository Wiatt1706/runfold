//! Fast Win32 window enumeration, DWM extended bounds, and studio-aware window matching.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct WindowRect {
    pub left: i32,
    pub top: i32,
    pub right: i32,
    pub bottom: i32,
    pub width: i32,
    pub height: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WindowInfo {
    pub hwnd: isize,
    pub title: String,
    pub class_name: String,
    pub pid: u32,
    pub process: String,
    pub rect: WindowRect,
    pub minimized: bool,
    pub foreground: bool,
}

pub fn is_runfold_overlay_title(title: &str) -> bool {
    title.contains("Runfold 录制")
        || title.contains("Runfold 运行")
        || title.contains("Runfold 悬浮")
        || title.contains("Runfold 区域框选")
        || title.contains("Runfold 屏幕拾取")
        || title.contains("Runfold · Runo")
        || title.contains("Runfold · 语音胶囊")
}

pub fn is_runfold_studio_title(title: &str) -> bool {
    title.contains("Runfold · 工作台")
}

pub(crate) fn extract_app_suffix(title: &str) -> &str {
    for sep in [" - ", " — ", " – ", " | "] {
        if let Some((_, tail)) = title.rsplit_once(sep) {
            let trimmed = tail.trim();
            if trimmed.chars().count() >= 2 {
                return trimmed;
            }
        }
    }
    ""
}

#[cfg(windows)]
mod imp {
    use super::*;
    use crate::{NativeError, Result};
    use std::ffi::OsString;
    use std::os::windows::ffi::OsStringExt;
    use windows::core::PWSTR;
    use windows::Win32::Foundation::{BOOL, HWND, LPARAM, RECT};
    use windows::Win32::Graphics::Dwm::{
        DwmGetWindowAttribute, DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS,
    };
    use windows::Win32::System::Threading::{
        OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32,
        PROCESS_QUERY_LIMITED_INFORMATION,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetClassNameW, GetForegroundWindow, GetWindowRect, GetWindowTextLengthW,
        GetWindowTextW, GetWindowThreadProcessId, IsIconic, IsWindowVisible, SetForegroundWindow,
        ShowWindow, SW_RESTORE,
    };

    fn get_window_rect(hwnd: HWND) -> WindowRect {
        let mut rect = RECT::default();
        // SAFETY: `rect` is valid stack memory sized for `RECT`.
        let hr = unsafe {
            DwmGetWindowAttribute(
                hwnd,
                DWMWA_EXTENDED_FRAME_BOUNDS,
                (&mut rect as *mut RECT).cast(),
                std::mem::size_of::<RECT>() as u32,
            )
        };
        if hr.is_err() {
            // SAFETY: Fallback to standard GetWindowRect when DWM attribute is unavailable.
            unsafe {
                let _ = GetWindowRect(hwnd, &mut rect);
            }
        }
        WindowRect {
            left: rect.left,
            top: rect.top,
            right: rect.right,
            bottom: rect.bottom,
            width: (rect.right - rect.left).max(0),
            height: (rect.bottom - rect.top).max(0),
        }
    }

    fn is_cloaked(hwnd: HWND) -> bool {
        let mut cloaked: u32 = 0;
        // SAFETY: `cloaked` is a valid u32 out parameter.
        let hr = unsafe {
            DwmGetWindowAttribute(
                hwnd,
                DWMWA_CLOAKED,
                (&mut cloaked as *mut u32).cast(),
                std::mem::size_of::<u32>() as u32,
            )
        };
        hr.is_ok() && cloaked != 0
    }

    fn get_window_title(hwnd: HWND) -> String {
        // SAFETY: Querying text length and buffer on a valid HWND.
        let len = unsafe { GetWindowTextLengthW(hwnd) };
        if len <= 0 {
            return String::new();
        }
        let mut buf = vec![0u16; (len as usize) + 1];
        // SAFETY: `buf` is allocated with `len + 1` code units.
        let read = unsafe { GetWindowTextW(hwnd, &mut buf) };
        if read <= 0 {
            return String::new();
        }
        OsString::from_wide(&buf[..read as usize])
            .to_string_lossy()
            .into_owned()
    }

    fn get_class_name(hwnd: HWND) -> String {
        let mut buf = [0u16; 256];
        // SAFETY: Fixed stack buffer of 256 UTF-16 code units.
        let read = unsafe { GetClassNameW(hwnd, &mut buf) };
        if read <= 0 {
            return String::new();
        }
        OsString::from_wide(&buf[..read as usize])
            .to_string_lossy()
            .into_owned()
    }

    fn get_pid_and_process(hwnd: HWND) -> (u32, String) {
        let mut pid: u32 = 0;
        // SAFETY: `pid` out pointer is valid.
        unsafe {
            GetWindowThreadProcessId(hwnd, Some(&mut pid));
        }
        if pid == 0 {
            return (0, String::new());
        }
        // SAFETY: Open process with limited query right and close handle immediately after reading image name.
        let Ok(handle) = (unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) })
        else {
            return (pid, String::new());
        };
        let mut buf = [0u16; 512];
        let mut size = buf.len() as u32;
        // SAFETY: `buf` has `size` capacity and `CloseHandle` frees `handle`.
        let ok = unsafe {
            let res = QueryFullProcessImageNameW(
                handle,
                PROCESS_NAME_WIN32,
                PWSTR(buf.as_mut_ptr()),
                &mut size,
            );
            let _ = windows::Win32::Foundation::CloseHandle(handle);
            res.is_ok()
        };
        if !ok || size == 0 {
            return (pid, String::new());
        }
        let full = OsString::from_wide(&buf[..size as usize])
            .to_string_lossy()
            .into_owned();
        let name = full.rsplit(['\\', '/']).next().unwrap_or(&full).to_string();
        (pid, name)
    }

    struct EnumState {
        include_empty_title: bool,
        fg_hwnd: isize,
        windows: Vec<WindowInfo>,
    }

    unsafe extern "system" fn enum_cb(hwnd: HWND, lparam: LPARAM) -> BOOL {
        // SAFETY: `lparam` points to `EnumState` on the stack of `list_windows` for the duration of `EnumWindows`.
        let state = unsafe { &mut *(lparam.0 as *mut EnumState) };
        if !unsafe { IsWindowVisible(hwnd) }.as_bool() || is_cloaked(hwnd) {
            return BOOL(1);
        }
        let title = get_window_title(hwnd);
        if !state.include_empty_title && title.trim().is_empty() {
            return BOOL(1);
        }
        let rect = get_window_rect(hwnd);
        let iconic = unsafe { IsIconic(hwnd) }.as_bool();
        if (rect.width < 20 || rect.height < 20) && !iconic {
            return BOOL(1);
        }
        let (pid, process) = get_pid_and_process(hwnd);
        state.windows.push(WindowInfo {
            hwnd: hwnd.0 as isize,
            title,
            class_name: get_class_name(hwnd),
            pid,
            process,
            rect,
            minimized: iconic,
            foreground: (hwnd.0 as isize) == state.fg_hwnd,
        });
        BOOL(1)
    }

    pub fn list_windows(include_empty_title: bool) -> Vec<WindowInfo> {
        // SAFETY: `GetForegroundWindow` has no side effects.
        let fg = unsafe { GetForegroundWindow() }.0 as isize;
        let mut state = EnumState {
            include_empty_title,
            fg_hwnd: fg,
            windows: Vec::with_capacity(32),
        };
        // SAFETY: `EnumWindows` invokes `enum_cb` synchronously before returning.
        unsafe {
            let _ = EnumWindows(
                Some(enum_cb),
                LPARAM((&mut state as *mut EnumState) as isize),
            );
        }
        state.windows
    }

    pub fn activate_hwnd(hwnd_val: isize) -> Result<()> {
        let hwnd = HWND(hwnd_val as *mut _);
        // SAFETY: Restoring iconic window and requesting foreground focus on valid HWND.
        unsafe {
            if IsIconic(hwnd).as_bool() {
                let _ = ShowWindow(hwnd, SW_RESTORE);
            }
            if !SetForegroundWindow(hwnd).as_bool() {
                return Err(NativeError::Win32(format!(
                    "SetForegroundWindow denied for hwnd={hwnd_val}"
                )));
            }
        }
        Ok(())
    }
}

#[cfg(not(windows))]
mod imp {
    use super::*;
    use crate::{NativeError, Result};

    pub fn list_windows(_include_empty_title: bool) -> Vec<WindowInfo> {
        Vec::new()
    }

    pub fn activate_hwnd(_hwnd_val: isize) -> Result<()> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }
}

pub use imp::{activate_hwnd, list_windows};

fn contains_ci(haystack: &str, needle: &str) -> bool {
    if needle.is_empty() {
        return true;
    }
    haystack.to_lowercase().contains(&needle.to_lowercase())
}

fn rank_key(w: &WindowInfo) -> (u8, u8, i64) {
    let area = (w.rect.width.max(0) as i64) * (w.rect.height.max(0) as i64);
    (u8::from(w.foreground), u8::from(!w.minimized), area)
}

pub fn active_non_studio_window() -> Option<WindowInfo> {
    let mut visible: Vec<WindowInfo> = list_windows(false)
        .into_iter()
        .filter(|w| !is_runfold_overlay_title(&w.title) && !is_runfold_studio_title(&w.title))
        .collect();
    if let Some(fg) = visible.iter().find(|w| w.foreground) {
        return Some(fg.clone());
    }
    visible.sort_by_key(|w| std::cmp::Reverse(rank_key(w)));
    visible.into_iter().next()
}

/// Select the best target window for zero-focus parallel execution.
/// When `prefer_non_foreground` is true and at least one visible non-foreground app window exists
/// (e.g. browser/mail on the right while the user types in an IDE on the left), returns that background window
/// so the user's active editor focus and cursor are never disturbed.
pub fn find_parallel_target_window(
    title_pattern: &str,
    process_pattern: &str,
    prefer_non_foreground: bool,
) -> Option<WindowInfo> {
    if !title_pattern.trim().is_empty() || !process_pattern.trim().is_empty() {
        return find_window(title_pattern, process_pattern, None, false);
    }
    let mut visible: Vec<WindowInfo> = list_windows(false)
        .into_iter()
        .filter(|w| {
            !w.minimized
                && !is_runfold_overlay_title(&w.title)
                && !is_runfold_studio_title(&w.title)
        })
        .collect();
    if prefer_non_foreground {
        let mut bg: Vec<WindowInfo> = visible.iter().filter(|w| !w.foreground).cloned().collect();
        if !bg.is_empty() {
            bg.sort_by_key(|w| std::cmp::Reverse(rank_key(w)));
            return bg.into_iter().next();
        }
    }
    visible.sort_by_key(|w| std::cmp::Reverse(rank_key(w)));
    visible.into_iter().next().or_else(active_non_studio_window)
}

pub fn find_window(
    title_pattern: &str,
    process_pattern: &str,
    hwnd: Option<isize>,
    allow_studio_host: bool,
) -> Option<WindowInfo> {
    let all = list_windows(!process_pattern.is_empty() || hwnd.is_some());
    if let Some(target_hwnd) = hwnd {
        return all.into_iter().find(|w| w.hwnd == target_hwnd);
    }

    let tp = title_pattern.trim();
    let pp = process_pattern.trim();

    let not_overlay = |w: &WindowInfo| !is_runfold_overlay_title(&w.title);
    let not_studio = |w: &WindowInfo| {
        not_overlay(w) && (allow_studio_host || !is_runfold_studio_title(&w.title))
    };

    let mut tier1: Vec<WindowInfo> = all
        .iter()
        .filter(|w| not_overlay(w) && contains_ci(&w.title, tp) && contains_ci(&w.process, pp))
        .cloned()
        .collect();
    if !tier1.is_empty() {
        let non_studio: Vec<WindowInfo> = tier1
            .iter()
            .filter(|w| allow_studio_host || !is_runfold_studio_title(&w.title))
            .cloned()
            .collect();
        if !non_studio.is_empty() {
            tier1 = non_studio;
        }
        tier1.sort_by_key(|w| std::cmp::Reverse(rank_key(w)));
        return tier1.into_iter().next();
    }

    let suffix = extract_app_suffix(tp);
    if !suffix.is_empty() {
        let mut tier2: Vec<WindowInfo> = all
            .iter()
            .filter(|w| {
                not_studio(w) && contains_ci(&w.title, suffix) && contains_ci(&w.process, pp)
            })
            .cloned()
            .collect();
        if !tier2.is_empty() {
            tier2.sort_by_key(|w| std::cmp::Reverse(rank_key(w)));
            return tier2.into_iter().next();
        }
    }

    if !pp.is_empty() {
        let mut tier3: Vec<WindowInfo> = all
            .iter()
            .filter(|w| not_studio(w) && contains_ci(&w.process, pp) && !w.title.trim().is_empty())
            .cloned()
            .collect();
        if tier3.is_empty() {
            tier3 = all
                .iter()
                .filter(|w| not_studio(w) && contains_ci(&w.process, pp))
                .cloned()
                .collect();
        }
        if !tier3.is_empty() {
            tier3.sort_by_key(|w| std::cmp::Reverse(rank_key(w)));
            return tier3.into_iter().next();
        }
    }

    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extracts_app_suffix_and_filters_studio_markers() {
        assert_eq!(
            extract_app_suffix("订单详情 - Google Chrome"),
            "Google Chrome"
        );
        assert_eq!(
            extract_app_suffix("文档 | Microsoft Edge"),
            "Microsoft Edge"
        );
        assert!(is_runfold_studio_title("Runfold · 工作台"));
        assert!(is_runfold_overlay_title("Runfold 悬浮调试"));
    }
}
