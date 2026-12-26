//! Cached Windows UI Automation traversal (`IUIAutomationCacheRequest`) and silent Pattern motor.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Default)]
pub struct ControlTarget<'a> {
    pub window_title: &'a str,
    pub process_name: &'a str,
    pub control_name: &'a str,
    pub automation_id: &'a str,
    pub control_type: &'a str,
    pub class_name: &'a str,
    pub index: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UiaElement {
    pub id: usize,
    pub name: String,
    pub control_type: String,
    pub automation_id: String,
    pub class_name: String,
    pub cx: i32,
    pub cy: i32,
    pub editable: bool,
    pub is_password: bool,
    pub supports_silent: bool,
    pub supports_scroll: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UiaActionResult {
    pub name: String,
    pub control_type: String,
    pub automation_id: String,
    pub cx: i32,
    pub cy: i32,
    pub silent: bool,
    pub is_password: bool,
}

pub fn control_type_name(id: i32) -> &'static str {
    match id {
        50000 => "ButtonControl",
        50001 => "CalendarControl",
        50002 => "CheckBoxControl",
        50003 => "ComboBoxControl",
        50004 => "EditControl",
        50005 => "HyperlinkControl",
        50006 => "ImageControl",
        50007 => "ListItemControl",
        50008 => "ListControl",
        50009 => "MenuControl",
        50010 => "MenuBarControl",
        50011 => "MenuItemControl",
        50012 => "ProgressBarControl",
        50013 => "RadioButtonControl",
        50014 => "ScrollBarControl",
        50015 => "SliderControl",
        50016 => "SpinnerControl",
        50017 => "StatusBarControl",
        50018 => "TabControl",
        50019 => "TabItemControl",
        50020 => "TextControl",
        50021 => "ToolBarControl",
        50022 => "ToolTipControl",
        50023 => "TreeControl",
        50024 => "TreeItemControl",
        50025 => "CustomControl",
        50026 => "GroupControl",
        50027 => "ThumbControl",
        50028 => "DataGridControl",
        50029 => "DataItemControl",
        50030 => "DocumentControl",
        50031 => "SplitButtonControl",
        50032 => "WindowControl",
        50033 => "PaneControl",
        50034 => "HeaderControl",
        50035 => "HeaderItemControl",
        50036 => "TableControl",
        50037 => "TitleBarControl",
        50038 => "SeparatorControl",
        _ => "Control",
    }
}

pub fn is_interactive_control_type(name: &str) -> bool {
    matches!(
        name,
        "ButtonControl"
            | "CheckBoxControl"
            | "ComboBoxControl"
            | "EditControl"
            | "HyperlinkControl"
            | "ListItemControl"
            | "MenuItemControl"
            | "RadioButtonControl"
            | "SplitButtonControl"
            | "TabItemControl"
            | "TreeItemControl"
            | "DocumentControl"
    )
}

#[cfg(windows)]
mod imp {
    use super::*;
    use crate::window::{activate_hwnd, find_window};
    use crate::{ComScope, NativeError, Result};
    use std::collections::{HashSet, VecDeque};
    use windows::core::{BSTR, VARIANT};
    use windows::Win32::Foundation::{HWND, LPARAM, POINT, WPARAM};
    use windows::Win32::Graphics::Gdi::ScreenToClient;
    use windows::Win32::System::Com::{CoCreateInstance, CLSCTX_INPROC_SERVER};
    use windows::Win32::UI::Accessibility::{
        CUIAutomation, IUIAutomation, IUIAutomationCacheRequest, IUIAutomationElement,
        IUIAutomationInvokePattern, IUIAutomationLegacyIAccessiblePattern,
        IUIAutomationSelectionItemPattern, IUIAutomationTogglePattern, IUIAutomationValuePattern,
        TreeScope_Descendants, TreeScope_Element, UIA_AutomationIdPropertyId,
        UIA_BoundingRectanglePropertyId, UIA_ClassNamePropertyId, UIA_ControlTypePropertyId,
        UIA_InvokePatternId, UIA_IsEnabledPropertyId, UIA_IsInvokePatternAvailablePropertyId,
        UIA_IsLegacyIAccessiblePatternAvailablePropertyId, UIA_IsOffscreenPropertyId,
        UIA_IsPasswordPropertyId, UIA_IsScrollPatternAvailablePropertyId,
        UIA_IsSelectionItemPatternAvailablePropertyId, UIA_IsTogglePatternAvailablePropertyId,
        UIA_IsValuePatternAvailablePropertyId, UIA_LegacyIAccessiblePatternId, UIA_NamePropertyId,
        UIA_SelectionItemPatternId, UIA_TogglePatternId, UIA_ValuePatternId,
    };
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT, KEYEVENTF_KEYUP,
        MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_MOVE,
        MOUSEEVENTF_VIRTUALDESK, MOUSEINPUT, VK_DOWN, VK_END, VK_ESCAPE, VK_HOME, VK_LEFT, VK_NEXT,
        VK_PRIOR, VK_RETURN, VK_RIGHT, VK_SPACE, VK_TAB, VK_UP,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        ChildWindowFromPointEx, GetSystemMetrics, GetWindowRect, IsWindow, PostMessageW,
        CWP_SKIPDISABLED, CWP_SKIPINVISIBLE, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN,
        SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, WM_KEYDOWN, WM_KEYUP, WM_LBUTTONDOWN, WM_LBUTTONUP,
        WM_MOUSEWHEEL, WM_RBUTTONDOWN, WM_RBUTTONUP,
    };

    fn create_automation_and_cache() -> Result<(IUIAutomation, IUIAutomationCacheRequest)> {
        // SAFETY: `CUIAutomation` is a standard Windows COM class supporting `IUIAutomation`.
        let uia: IUIAutomation =
            unsafe { CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER) }.map_err(
                |e| NativeError::Win32(format!("CoCreateInstance(CUIAutomation) failed: {e}")),
            )?;
        let req = unsafe { uia.CreateCacheRequest() }
            .map_err(|e| NativeError::Win32(format!("CreateCacheRequest failed: {e}")))?;
        unsafe {
            let _ = req.SetTreeScope(TreeScope_Element);
            for prop in [
                UIA_NamePropertyId,
                UIA_ControlTypePropertyId,
                UIA_AutomationIdPropertyId,
                UIA_ClassNamePropertyId,
                UIA_BoundingRectanglePropertyId,
                UIA_IsEnabledPropertyId,
                UIA_IsOffscreenPropertyId,
                UIA_IsPasswordPropertyId,
                UIA_IsInvokePatternAvailablePropertyId,
                UIA_IsTogglePatternAvailablePropertyId,
                UIA_IsSelectionItemPatternAvailablePropertyId,
                UIA_IsValuePatternAvailablePropertyId,
                UIA_IsLegacyIAccessiblePatternAvailablePropertyId,
                UIA_IsScrollPatternAvailablePropertyId,
            ] {
                let _ = req.AddProperty(prop);
            }
        }
        Ok((uia, req))
    }

    fn cached_bool_prop(
        el: &IUIAutomationElement,
        prop_id: windows::Win32::UI::Accessibility::UIA_PROPERTY_ID,
    ) -> bool {
        // SAFETY: Reading cached VARIANT property from `IUIAutomationElement`.
        let Ok(val) = (unsafe { el.GetCachedPropertyValue(prop_id) }) else {
            return false;
        };
        bool::try_from(&val).unwrap_or(false)
    }

    fn collect_cached(
        hwnd_val: isize,
        max_depth: usize,
        max_nodes: usize,
    ) -> Result<Vec<(IUIAutomationElement, UiaElement)>> {
        let _com = ComScope::init()?;
        let (uia, req) = create_automation_and_cache()?;
        let walker = unsafe { uia.ControlViewWalker() }
            .map_err(|e| NativeError::Win32(format!("ControlViewWalker failed: {e}")))?;
        let root = unsafe { uia.ElementFromHandleBuildCache(HWND(hwnd_val as *mut _), &req) }
            .map_err(|e| {
                NativeError::NotFound(format!("ElementFromHandleBuildCache failed: {e}"))
            })?;

        let mut out = Vec::new();
        let mut queue = VecDeque::new();
        queue.push_back((root, 0usize));
        let mut visited = 0usize;
        let mut seen = HashSet::new();

        while let Some((curr, depth)) = queue.pop_front() {
            visited += 1;
            if visited > max_nodes {
                break;
            }
            if let Ok(rect) = unsafe { curr.CachedBoundingRectangle() } {
                let w = rect.right - rect.left;
                let h = rect.bottom - rect.top;
                let enabled = unsafe { curr.CachedIsEnabled() }
                    .map(|b| b.as_bool())
                    .unwrap_or(true);
                let offscreen = unsafe { curr.CachedIsOffscreen() }
                    .map(|b| b.as_bool())
                    .unwrap_or(false);
                if enabled && !offscreen && (10..=1800).contains(&w) && (10..=1000).contains(&h) {
                    let name = unsafe { curr.CachedName() }
                        .map(|s| s.to_string())
                        .unwrap_or_default();
                    let aid = unsafe { curr.CachedAutomationId() }
                        .map(|s| s.to_string())
                        .unwrap_or_default();
                    let cls = unsafe { curr.CachedClassName() }
                        .map(|s| s.to_string())
                        .unwrap_or_default();
                    let ctype_id = unsafe { curr.CachedControlType() }
                        .map(|c| c.0)
                        .unwrap_or(0);
                    let ctype = control_type_name(ctype_id).to_string();

                    if is_interactive_control_type(&ctype)
                        || (!name.trim().is_empty() && !aid.trim().is_empty())
                    {
                        let cx = rect.left + w / 2;
                        let cy = rect.top + h / 2;
                        let dedup = (cx / 4, cy / 4, ctype.clone());
                        if seen.insert(dedup) {
                            let is_password = cached_bool_prop(&curr, UIA_IsPasswordPropertyId);
                            let supports_scroll =
                                cached_bool_prop(&curr, UIA_IsScrollPatternAvailablePropertyId);
                            let silent_ok =
                                cached_bool_prop(&curr, UIA_IsInvokePatternAvailablePropertyId)
                                    || cached_bool_prop(
                                        &curr,
                                        UIA_IsTogglePatternAvailablePropertyId,
                                    )
                                    || cached_bool_prop(
                                        &curr,
                                        UIA_IsSelectionItemPatternAvailablePropertyId,
                                    )
                                    || cached_bool_prop(
                                        &curr,
                                        UIA_IsValuePatternAvailablePropertyId,
                                    )
                                    || cached_bool_prop(
                                        &curr,
                                        UIA_IsLegacyIAccessiblePatternAvailablePropertyId,
                                    );
                            let id = out.len() + 1;
                            let info = UiaElement {
                                id,
                                name: name.trim().chars().take(60).collect(),
                                control_type: ctype.clone(),
                                automation_id: aid.trim().chars().take(60).collect(),
                                class_name: cls.trim().chars().take(40).collect(),
                                cx,
                                cy,
                                editable: matches!(
                                    ctype.as_str(),
                                    "EditControl" | "DocumentControl" | "ComboBoxControl"
                                ),
                                is_password,
                                supports_silent: silent_ok,
                                supports_scroll,
                            };
                            out.push((curr.clone(), info));
                        }
                    }
                }
            }

            if depth < max_depth {
                if let Ok(mut child) = unsafe { walker.GetFirstChildElementBuildCache(&curr, &req) }
                {
                    loop {
                        queue.push_back((child.clone(), depth + 1));
                        match unsafe { walker.GetNextSiblingElementBuildCache(&child, &req) } {
                            Ok(next) => child = next,
                            Err(_) => break,
                        }
                    }
                }
            }
        }
        Ok(out)
    }

    fn build_uia_info(el: &IUIAutomationElement, id: usize) -> UiaElement {
        // SAFETY: Reading cached UIA properties requested via `create_automation_and_cache`.
        unsafe {
            let rect = el.CachedBoundingRectangle().unwrap_or_default();
            let w = (rect.right - rect.left).max(0);
            let h = (rect.bottom - rect.top).max(0);
            let name = el.CachedName().map(|s| s.to_string()).unwrap_or_default();
            let aid = el
                .CachedAutomationId()
                .map(|s| s.to_string())
                .unwrap_or_default();
            let cls = el
                .CachedClassName()
                .map(|s| s.to_string())
                .unwrap_or_default();
            let ctype_id = el.CachedControlType().map(|c| c.0).unwrap_or(0);
            let ctype = control_type_name(ctype_id).to_string();
            let is_password = cached_bool_prop(el, UIA_IsPasswordPropertyId);
            let supports_scroll = cached_bool_prop(el, UIA_IsScrollPatternAvailablePropertyId);
            let silent_ok = cached_bool_prop(el, UIA_IsInvokePatternAvailablePropertyId)
                || cached_bool_prop(el, UIA_IsTogglePatternAvailablePropertyId)
                || cached_bool_prop(el, UIA_IsSelectionItemPatternAvailablePropertyId)
                || cached_bool_prop(el, UIA_IsValuePatternAvailablePropertyId)
                || cached_bool_prop(el, UIA_IsLegacyIAccessiblePatternAvailablePropertyId);
            UiaElement {
                id,
                name: name.trim().chars().take(120).collect(),
                control_type: ctype.clone(),
                automation_id: aid.trim().chars().take(120).collect(),
                class_name: cls.trim().chars().take(80).collect(),
                cx: rect.left + w / 2,
                cy: rect.top + h / 2,
                editable: matches!(
                    ctype.as_str(),
                    "EditControl" | "DocumentControl" | "ComboBoxControl"
                ),
                is_password,
                supports_silent: silent_ok,
                supports_scroll,
            }
        }
    }

    fn is_element_actionable(el: &IUIAutomationElement) -> bool {
        // SAFETY: Reading cached enabled/offscreen/bounding-rect properties from a live element.
        unsafe {
            let enabled = el.CachedIsEnabled().map(|b| b.as_bool()).unwrap_or(true);
            let offscreen = el.CachedIsOffscreen().map(|b| b.as_bool()).unwrap_or(false);
            if !enabled || offscreen {
                return false;
            }
            if let Ok(rect) = el.CachedBoundingRectangle() {
                rect.right > rect.left && rect.bottom > rect.top
            } else {
                false
            }
        }
    }

    fn find_matching_control(
        hwnd_val: isize,
        target: ControlTarget<'_>,
        require_actionable: bool,
    ) -> Result<(IUIAutomationElement, UiaElement)> {
        let _com = ComScope::init()?;
        let (uia, req) = create_automation_and_cache()?;
        // SAFETY: `hwnd_val` is a live top-level HWND resolved by `find_window`.
        let root = unsafe { uia.ElementFromHandleBuildCache(HWND(hwnd_val as *mut _), &req) }
            .map_err(|e| {
                NativeError::NotFound(format!("ElementFromHandleBuildCache failed: {e}"))
            })?;

        // Fast COM path when an exact AutomationId is supplied: delegate tree scan to Windows UIA.
        if !target.automation_id.is_empty() {
            let cond_val = VARIANT::from(BSTR::from(target.automation_id));
            // SAFETY: Creating a standard AutomationId property condition and querying descendants with cache.
            if let Ok(cond) =
                unsafe { uia.CreatePropertyCondition(UIA_AutomationIdPropertyId, &cond_val) }
            {
                if let Ok(arr) =
                    unsafe { root.FindAllBuildCache(TreeScope_Descendants, &cond, &req) }
                {
                    let len = unsafe { arr.Length() }.unwrap_or(0);
                    let mut match_idx = 0usize;
                    for i in 0..len {
                        let Ok(el) = (unsafe { arr.GetElement(i) }) else {
                            continue;
                        };
                        let info = build_uia_info(&el, match_idx + 1);
                        if matches_target(&info, target) {
                            if match_idx == target.index {
                                if require_actionable && !is_element_actionable(&el) {
                                    return Err(NativeError::NotFound(format!(
                                        "UIA control matched index {} but is disabled or offscreen (id='{}')",
                                        target.index, target.automation_id
                                    )));
                                }
                                return Ok((el, info));
                            }
                            match_idx += 1;
                        }
                    }
                }
            }
        }

        // Deep cached BFS fallback: no `is_interactive_control_type` restriction so Text/Group/Custom match.
        const MAX_DEPTH: usize = 18;
        const MAX_NODES: usize = 5000;
        let walker = unsafe { uia.ControlViewWalker() }
            .map_err(|e| NativeError::Win32(format!("ControlViewWalker failed: {e}")))?;
        let mut queue = VecDeque::new();
        queue.push_back((root, 0usize));
        let mut visited = 0usize;
        let mut match_idx = 0usize;

        while let Some((curr, depth)) = queue.pop_front() {
            visited += 1;
            if visited > MAX_NODES {
                break;
            }
            if depth > 0 {
                let info = build_uia_info(&curr, match_idx + 1);
                if matches_target(&info, target) {
                    if match_idx == target.index {
                        if require_actionable && !is_element_actionable(&curr) {
                            return Err(NativeError::NotFound(format!(
                                "UIA control matched index {} but is disabled or offscreen (name='{}', id='{}', type='{}')",
                                target.index, target.control_name, target.automation_id, target.control_type
                            )));
                        }
                        return Ok((curr, info));
                    }
                    match_idx += 1;
                }
            }
            if depth < MAX_DEPTH {
                if let Ok(mut child) = unsafe { walker.GetFirstChildElementBuildCache(&curr, &req) }
                {
                    loop {
                        queue.push_back((child.clone(), depth + 1));
                        match unsafe { walker.GetNextSiblingElementBuildCache(&child, &req) } {
                            Ok(next) => child = next,
                            Err(_) => break,
                        }
                    }
                }
            }
        }

        Err(NativeError::NotFound(format!(
            "UIA control not found (name='{}', id='{}', type='{}', class='{}', index={})",
            target.control_name,
            target.automation_id,
            target.control_type,
            target.class_name,
            target.index
        )))
    }

    pub fn probe_control_exists(target: ControlTarget<'_>) -> bool {
        if target.control_name.is_empty()
            && target.automation_id.is_empty()
            && target.control_type.is_empty()
            && target.class_name.is_empty()
        {
            return false;
        }
        let Some(win) = find_window(target.window_title, target.process_name, None, false) else {
            return false;
        };
        find_matching_control(win.hwnd, target, true).is_ok()
    }

    pub fn get_control_text(target: ControlTarget<'_>) -> Result<String> {
        let win = find_window(target.window_title, target.process_name, None, false).ok_or_else(
            || NativeError::NotFound(format!("Window not found: '{}'", target.window_title)),
        )?;
        let (el, info) = find_matching_control(win.hwnd, target, false)?;
        // SAFETY: Querying ValuePattern, LegacyIAccessiblePattern, then cached Name on a live UIA element.
        unsafe {
            if let Ok(vp) = el.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            {
                if let Ok(val) = vp.CurrentValue() {
                    return Ok(val.to_string());
                }
            }
            if let Ok(leg) = el.GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(
                UIA_LegacyIAccessiblePatternId,
            ) {
                if let Ok(val) = leg.CurrentValue() {
                    let s = val.to_string();
                    if !s.is_empty() {
                        return Ok(s);
                    }
                }
            }
            if let Ok(name) = el.CachedName() {
                let s = name.to_string();
                if !s.is_empty() {
                    return Ok(s);
                }
            }
        }
        Ok(info.name)
    }

    pub fn snapshot_actionable_controls(
        hwnd_val: isize,
        max_depth: usize,
        max_nodes: usize,
        max_elements: usize,
    ) -> Result<Vec<UiaElement>> {
        let items = collect_cached(hwnd_val, max_depth, max_nodes)?;
        Ok(items
            .into_iter()
            .take(max_elements)
            .map(|(_, info)| info)
            .collect())
    }

    fn send_left_click_xy(x: i32, y: i32) -> Result<()> {
        // SAFETY: Reading virtual screen metrics and sending hardware mouse click via `SendInput`.
        unsafe {
            let vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
            let vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
            let vw = GetSystemMetrics(SM_CXVIRTUALSCREEN).max(1);
            let vh = GetSystemMetrics(SM_CYVIRTUALSCREEN).max(1);
            let norm_x = ((x - vx) as i64 * 65535 / (vw - 1).max(1) as i64) as i32;
            let norm_y = ((y - vy) as i64 * 65535 / (vh - 1).max(1) as i64) as i32;
            let mk = |flags| INPUT {
                r#type: INPUT_MOUSE,
                Anonymous: INPUT_0 {
                    mi: MOUSEINPUT {
                        dx: norm_x,
                        dy: norm_y,
                        mouseData: 0,
                        dwFlags: flags,
                        time: 0,
                        dwExtraInfo: 0,
                    },
                },
            };
            let seq = [
                mk(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK),
                mk(MOUSEEVENTF_LEFTDOWN),
                mk(MOUSEEVENTF_LEFTUP),
            ];
            let sent = SendInput(&seq, std::mem::size_of::<INPUT>() as i32);
            if sent != seq.len() as u32 {
                return Err(NativeError::Win32(
                    "SendInput mouse click incomplete".into(),
                ));
            }
        }
        Ok(())
    }

    fn try_silent_pattern_click(el: &IUIAutomationElement) -> bool {
        // SAFETY: Querying standard UIA invocation/toggle/selection/legacy patterns on a live cached element.
        unsafe {
            if let Ok(inv) =
                el.GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
            {
                if inv.Invoke().is_ok() {
                    return true;
                }
            }
            if let Ok(tog) =
                el.GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
            {
                if tog.Toggle().is_ok() {
                    return true;
                }
            }
            if let Ok(sel) = el.GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(
                UIA_SelectionItemPatternId,
            ) {
                if sel.Select().is_ok() {
                    return true;
                }
            }
            if let Ok(leg) = el.GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(
                UIA_LegacyIAccessiblePatternId,
            ) {
                if leg.DoDefaultAction().is_ok() {
                    return true;
                }
            }
        }
        false
    }

    fn pack_client_lparam(x: i32, y: i32) -> LPARAM {
        let lx = (x as i16 as u16) as usize;
        let ly = (y as i16 as u16) as usize;
        LPARAM(((ly << 16) | lx) as isize)
    }

    /// Resolve deepest visible child HWND under `(screen_x, screen_y)` inside `root_hwnd` and return `(child_hwnd, client_pt)`.
    fn resolve_child_target(
        root_hwnd: HWND,
        screen_x: i32,
        screen_y: i32,
    ) -> Result<(HWND, POINT)> {
        // SAFETY: Traversing valid child HWNDs inside `root_hwnd` using `ScreenToClient` + `ChildWindowFromPointEx`.
        unsafe {
            if !IsWindow(root_hwnd).as_bool() {
                return Err(NativeError::NotFound(
                    "Target HWND is no longer valid".into(),
                ));
            }
            let mut curr = root_hwnd;
            for _ in 0..12 {
                let mut pt = POINT {
                    x: screen_x,
                    y: screen_y,
                };
                if !ScreenToClient(curr, &mut pt).as_bool() {
                    break;
                }
                let child = ChildWindowFromPointEx(curr, pt, CWP_SKIPINVISIBLE | CWP_SKIPDISABLED);
                if child.is_invalid() || child == curr {
                    return Ok((curr, pt));
                }
                curr = child;
            }
            let mut pt = POINT {
                x: screen_x,
                y: screen_y,
            };
            let _ = ScreenToClient(curr, &mut pt);
            Ok((curr, pt))
        }
    }

    /// Zero-focus background click via Win32 `PostMessageW` to the deepest child HWND at `(screen_x, screen_y)`.
    /// Never moves the physical system cursor and never calls `SetForegroundWindow`.
    pub fn background_click_point(
        hwnd_val: isize,
        screen_x: i32,
        screen_y: i32,
        right_button: bool,
    ) -> Result<bool> {
        let (target_hwnd, client_pt) =
            resolve_child_target(HWND(hwnd_val as *mut _), screen_x, screen_y)?;
        let lparam = pack_client_lparam(client_pt.x, client_pt.y);
        let (down_msg, up_msg, mk_flag) = if right_button {
            (WM_RBUTTONDOWN, WM_RBUTTONUP, 0x0002usize)
        } else {
            (WM_LBUTTONDOWN, WM_LBUTTONUP, 0x0001usize)
        };
        // SAFETY: `PostMessageW` queues mouse button down/up asynchronously without blocking or stealing focus.
        unsafe {
            PostMessageW(target_hwnd, down_msg, WPARAM(mk_flag), lparam)
                .map_err(|e| NativeError::Win32(format!("PostMessage button down failed: {e}")))?;
            PostMessageW(target_hwnd, up_msg, WPARAM(0), lparam)
                .map_err(|e| NativeError::Win32(format!("PostMessage button up failed: {e}")))?;
        }
        Ok(true)
    }

    /// Zero-focus background mouse-wheel scroll (`delta_clicks < 0` scrolls down, `> 0` scrolls up).
    pub fn background_scroll_window(
        hwnd_val: isize,
        delta_clicks: i32,
        screen_x: Option<i32>,
        screen_y: Option<i32>,
    ) -> Result<bool> {
        let root = HWND(hwnd_val as *mut _);
        // SAFETY: Reading window bounds and posting `WM_MOUSEWHEEL` to target child window without moving cursor.
        unsafe {
            if !IsWindow(root).as_bool() {
                return Err(NativeError::NotFound(
                    "Target HWND is no longer valid".into(),
                ));
            }
            let mut rect = Default::default();
            let _ = GetWindowRect(root, &mut rect);
            let sx = screen_x.unwrap_or(rect.left + (rect.right - rect.left) / 2);
            let sy = screen_y.unwrap_or(rect.top + (rect.bottom - rect.top) / 2);
            let (target_hwnd, _) = resolve_child_target(root, sx, sy)?;
            let wheel_delta: i16 = (delta_clicks.clamp(-20, 20) * 120) as i16;
            let wparam = WPARAM((wheel_delta as u16 as usize) << 16);
            let lparam = pack_client_lparam(sx, sy);
            PostMessageW(target_hwnd, WM_MOUSEWHEEL, wparam, lparam).map_err(|e| {
                NativeError::Win32(format!("PostMessage WM_MOUSEWHEEL failed: {e}"))
            })?;
        }
        Ok(true)
    }

    /// Zero-focus background navigation key dispatch (`PageDown`, `PageUp`, `Home`, `End`, arrows, `Escape`, `Tab`, `Enter`).
    pub fn background_send_key(hwnd_val: isize, key_name: &str) -> Result<bool> {
        let vk = match key_name.trim().to_ascii_lowercase().as_str() {
            "pagedown" | "pgdn" | "next" => VK_NEXT.0 as usize,
            "pageup" | "pgup" | "prior" => VK_PRIOR.0 as usize,
            "home" => VK_HOME.0 as usize,
            "end" => VK_END.0 as usize,
            "up" | "arrowup" => VK_UP.0 as usize,
            "down" | "arrowdown" => VK_DOWN.0 as usize,
            "left" | "arrowleft" => VK_LEFT.0 as usize,
            "right" | "arrowright" => VK_RIGHT.0 as usize,
            "esc" | "escape" => VK_ESCAPE.0 as usize,
            "tab" => VK_TAB.0 as usize,
            "space" => VK_SPACE.0 as usize,
            "enter" | "return" => VK_RETURN.0 as usize,
            _ => {
                return Err(NativeError::SilentUnsupported(format!(
                    "Unsupported background key: '{key_name}'"
                )))
            }
        };
        let root = HWND(hwnd_val as *mut _);
        // SAFETY: Posting key down/up directly to valid target HWND without changing foreground focus.
        unsafe {
            if !IsWindow(root).as_bool() {
                return Err(NativeError::NotFound(
                    "Target HWND is no longer valid".into(),
                ));
            }
            let mut rect = Default::default();
            let _ = GetWindowRect(root, &mut rect);
            let cx = rect.left + (rect.right - rect.left) / 2;
            let cy = rect.top + (rect.bottom - rect.top) / 2;
            let (target_hwnd, _) =
                resolve_child_target(root, cx, cy).unwrap_or((root, POINT::default()));
            PostMessageW(target_hwnd, WM_KEYDOWN, WPARAM(vk), LPARAM(1))
                .map_err(|e| NativeError::Win32(format!("PostMessage WM_KEYDOWN failed: {e}")))?;
            PostMessageW(
                target_hwnd,
                WM_KEYUP,
                WPARAM(vk),
                LPARAM(0xC000_0001u32 as isize),
            )
            .map_err(|e| NativeError::Win32(format!("PostMessage WM_KEYUP failed: {e}")))?;
        }
        Ok(true)
    }

    fn try_silent_toggle_state(el: &IUIAutomationElement, toggle_state: &str) -> Option<bool> {
        let want = match toggle_state.trim().to_ascii_lowercase().as_str() {
            "check" => 1i32,
            "uncheck" => 0i32,
            _ => return None,
        };
        // SAFETY: Querying `IUIAutomationTogglePattern` to idempotently read/set checkbox state.
        unsafe {
            let tog = el
                .GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                .ok()?;
            if let Ok(cur) = tog.CurrentToggleState() {
                if cur.0 == want {
                    return Some(true);
                }
            }
            Some(tog.Toggle().is_ok())
        }
    }

    pub fn click_control(
        target: ControlTarget<'_>,
        silent: bool,
        use_invoke: bool,
        toggle_state: &str,
    ) -> Result<UiaActionResult> {
        let win = find_window(target.window_title, target.process_name, None, false).ok_or_else(
            || NativeError::NotFound(format!("Window not found: '{}'", target.window_title)),
        )?;
        if !silent {
            let _ = activate_hwnd(win.hwnd);
        }
        let (el, info) = find_matching_control(win.hwnd, target, true)?;

        if let Some(true) = try_silent_toggle_state(&el, toggle_state) {
            return Ok(UiaActionResult {
                name: info.name,
                control_type: info.control_type,
                automation_id: info.automation_id,
                cx: info.cx,
                cy: info.cy,
                silent: true,
                is_password: info.is_password,
            });
        }

        if (silent || use_invoke) && try_silent_pattern_click(&el) {
            return Ok(UiaActionResult {
                name: info.name,
                control_type: info.control_type,
                automation_id: info.automation_id,
                cx: info.cx,
                cy: info.cy,
                silent: true,
                is_password: info.is_password,
            });
        }
        if silent {
            if background_click_point(win.hwnd, info.cx, info.cy, false).unwrap_or(false) {
                return Ok(UiaActionResult {
                    name: info.name,
                    control_type: info.control_type,
                    automation_id: info.automation_id,
                    cx: info.cx,
                    cy: info.cy,
                    silent: true,
                    is_password: info.is_password,
                });
            }
            return Err(NativeError::SilentUnsupported(
                "Target control does not support Invoke/Toggle/SelectionItem Pattern".into(),
            ));
        }
        send_left_click_xy(info.cx, info.cy)?;
        Ok(UiaActionResult {
            name: info.name,
            control_type: info.control_type,
            automation_id: info.automation_id,
            cx: info.cx,
            cy: info.cy,
            silent: false,
            is_password: info.is_password,
        })
    }

    pub fn send_enter_key() -> Result<()> {
        // SAFETY: Sending virtual key down/up for VK_RETURN via Win32 `SendInput`.
        unsafe {
            let mk = |flags| INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT {
                        wVk: VK_RETURN,
                        wScan: 0,
                        dwFlags: flags,
                        time: 0,
                        dwExtraInfo: 0,
                    },
                },
            };
            let seq = [mk(Default::default()), mk(KEYEVENTF_KEYUP)];
            let sent = SendInput(&seq, std::mem::size_of::<INPUT>() as i32);
            if sent != seq.len() as u32 {
                return Err(NativeError::Win32("SendInput Enter failed".into()));
            }
        }
        Ok(())
    }

    pub fn set_control_text(
        text: &str,
        target: ControlTarget<'_>,
        silent: bool,
        press_enter: bool,
    ) -> Result<UiaActionResult> {
        if silent && press_enter {
            return Err(NativeError::SilentUnsupported(
                "Background silent input cannot also press Enter".into(),
            ));
        }
        let win = find_window(target.window_title, target.process_name, None, false).ok_or_else(
            || NativeError::NotFound(format!("Window not found: '{}'", target.window_title)),
        )?;
        if !silent {
            let _ = activate_hwnd(win.hwnd);
        }
        let (el, info) = find_matching_control(win.hwnd, target, true)?;

        // SAFETY: Querying `IUIAutomationValuePattern` and setting BSTR value on non-readonly control.
        let set_ok = unsafe {
            if let Ok(vp) = el.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            {
                let readonly = vp.CurrentIsReadOnly().map(|b| b.as_bool()).unwrap_or(true);
                if !readonly {
                    if !silent {
                        let _ = el.SetFocus();
                    }
                    vp.SetValue(&BSTR::from(text)).is_ok()
                } else {
                    false
                }
            } else {
                false
            }
        };
        if !set_ok {
            return Err(NativeError::SilentUnsupported(
                "Target control lacks writable ValuePattern".into(),
            ));
        }
        if press_enter && !silent {
            send_enter_key()?;
        }
        Ok(UiaActionResult {
            name: info.name,
            control_type: info.control_type,
            automation_id: info.automation_id,
            cx: info.cx,
            cy: info.cy,
            silent,
            is_password: info.is_password,
        })
    }
}

#[cfg(not(windows))]
mod imp {
    use super::*;
    use crate::{NativeError, Result};

    fn build_uia_info(el: &IUIAutomationElement, id: usize) -> UiaElement {
        // SAFETY: Reading cached UIA properties requested via `create_automation_and_cache`.
        unsafe {
            let rect = el.CachedBoundingRectangle().unwrap_or_default();
            let w = (rect.right - rect.left).max(0);
            let h = (rect.bottom - rect.top).max(0);
            let name = el.CachedName().map(|s| s.to_string()).unwrap_or_default();
            let aid = el
                .CachedAutomationId()
                .map(|s| s.to_string())
                .unwrap_or_default();
            let cls = el
                .CachedClassName()
                .map(|s| s.to_string())
                .unwrap_or_default();
            let ctype_id = el.CachedControlType().map(|c| c.0).unwrap_or(0);
            let ctype = control_type_name(ctype_id).to_string();
            let is_password = cached_bool_prop(el, UIA_IsPasswordPropertyId);
            let supports_scroll = cached_bool_prop(el, UIA_IsScrollPatternAvailablePropertyId);
            let silent_ok = cached_bool_prop(el, UIA_IsInvokePatternAvailablePropertyId)
                || cached_bool_prop(el, UIA_IsTogglePatternAvailablePropertyId)
                || cached_bool_prop(el, UIA_IsSelectionItemPatternAvailablePropertyId)
                || cached_bool_prop(el, UIA_IsValuePatternAvailablePropertyId)
                || cached_bool_prop(el, UIA_IsLegacyIAccessiblePatternAvailablePropertyId);
            UiaElement {
                id,
                name: name.trim().chars().take(120).collect(),
                control_type: ctype.clone(),
                automation_id: aid.trim().chars().take(120).collect(),
                class_name: cls.trim().chars().take(80).collect(),
                cx: rect.left + w / 2,
                cy: rect.top + h / 2,
                editable: matches!(
                    ctype.as_str(),
                    "EditControl" | "DocumentControl" | "ComboBoxControl"
                ),
                is_password,
                supports_silent: silent_ok,
                supports_scroll,
            }
        }
    }

    fn is_element_actionable(el: &IUIAutomationElement) -> bool {
        // SAFETY: Reading cached enabled/offscreen/bounding-rect properties from a live element.
        unsafe {
            let enabled = el.CachedIsEnabled().map(|b| b.as_bool()).unwrap_or(true);
            let offscreen = el.CachedIsOffscreen().map(|b| b.as_bool()).unwrap_or(false);
            if !enabled || offscreen {
                return false;
            }
            if let Ok(rect) = el.CachedBoundingRectangle() {
                rect.right > rect.left && rect.bottom > rect.top
            } else {
                false
            }
        }
    }

    fn find_matching_control(
        hwnd_val: isize,
        target: ControlTarget<'_>,
        require_actionable: bool,
    ) -> Result<(IUIAutomationElement, UiaElement)> {
        let _com = ComScope::init()?;
        let (uia, req) = create_automation_and_cache()?;
        // SAFETY: `hwnd_val` is a live top-level HWND resolved by `find_window`.
        let root = unsafe { uia.ElementFromHandleBuildCache(HWND(hwnd_val as *mut _), &req) }
            .map_err(|e| {
                NativeError::NotFound(format!("ElementFromHandleBuildCache failed: {e}"))
            })?;

        // Fast COM path when an exact AutomationId is supplied: delegate tree scan to Windows UIA.
        if !target.automation_id.is_empty() {
            let cond_val = VARIANT::from(BSTR::from(target.automation_id));
            // SAFETY: Creating a standard AutomationId property condition and querying descendants with cache.
            if let Ok(cond) =
                unsafe { uia.CreatePropertyCondition(UIA_AutomationIdPropertyId, &cond_val) }
            {
                if let Ok(arr) =
                    unsafe { root.FindAllBuildCache(TreeScope_Descendants, &cond, &req) }
                {
                    let len = unsafe { arr.Length() }.unwrap_or(0);
                    let mut match_idx = 0usize;
                    for i in 0..len {
                        let Ok(el) = (unsafe { arr.GetElement(i) }) else {
                            continue;
                        };
                        let info = build_uia_info(&el, match_idx + 1);
                        if matches_target(&info, target) {
                            if match_idx == target.index {
                                if require_actionable && !is_element_actionable(&el) {
                                    return Err(NativeError::NotFound(format!(
                                        "UIA control matched index {} but is disabled or offscreen (id='{}')",
                                        target.index, target.automation_id
                                    )));
                                }
                                return Ok((el, info));
                            }
                            match_idx += 1;
                        }
                    }
                }
            }
        }

        // Deep cached BFS fallback: no `is_interactive_control_type` restriction so Text/Group/Custom match.
        const MAX_DEPTH: usize = 18;
        const MAX_NODES: usize = 5000;
        let walker = unsafe { uia.ControlViewWalker() }
            .map_err(|e| NativeError::Win32(format!("ControlViewWalker failed: {e}")))?;
        let mut queue = VecDeque::new();
        queue.push_back((root, 0usize));
        let mut visited = 0usize;
        let mut match_idx = 0usize;

        while let Some((curr, depth)) = queue.pop_front() {
            visited += 1;
            if visited > MAX_NODES {
                break;
            }
            if depth > 0 {
                let info = build_uia_info(&curr, match_idx + 1);
                if matches_target(&info, target) {
                    if match_idx == target.index {
                        if require_actionable && !is_element_actionable(&curr) {
                            return Err(NativeError::NotFound(format!(
                                "UIA control matched index {} but is disabled or offscreen (name='{}', id='{}', type='{}')",
                                target.index, target.control_name, target.automation_id, target.control_type
                            )));
                        }
                        return Ok((curr, info));
                    }
                    match_idx += 1;
                }
            }
            if depth < MAX_DEPTH {
                if let Ok(mut child) = unsafe { walker.GetFirstChildElementBuildCache(&curr, &req) }
                {
                    loop {
                        queue.push_back((child.clone(), depth + 1));
                        match unsafe { walker.GetNextSiblingElementBuildCache(&child, &req) } {
                            Ok(next) => child = next,
                            Err(_) => break,
                        }
                    }
                }
            }
        }

        Err(NativeError::NotFound(format!(
            "UIA control not found (name='{}', id='{}', type='{}', class='{}', index={})",
            target.control_name,
            target.automation_id,
            target.control_type,
            target.class_name,
            target.index
        )))
    }

    pub fn probe_control_exists(target: ControlTarget<'_>) -> bool {
        if target.control_name.is_empty()
            && target.automation_id.is_empty()
            && target.control_type.is_empty()
            && target.class_name.is_empty()
        {
            return false;
        }
        let Some(win) = find_window(target.window_title, target.process_name, None, false) else {
            return false;
        };
        find_matching_control(win.hwnd, target, true).is_ok()
    }

    pub fn get_control_text(target: ControlTarget<'_>) -> Result<String> {
        let win = find_window(target.window_title, target.process_name, None, false).ok_or_else(
            || NativeError::NotFound(format!("Window not found: '{}'", target.window_title)),
        )?;
        let (el, info) = find_matching_control(win.hwnd, target, false)?;
        // SAFETY: Querying ValuePattern, LegacyIAccessiblePattern, then cached Name on a live UIA element.
        unsafe {
            if let Ok(vp) = el.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
            {
                if let Ok(val) = vp.CurrentValue() {
                    return Ok(val.to_string());
                }
            }
            if let Ok(leg) = el.GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(
                UIA_LegacyIAccessiblePatternId,
            ) {
                if let Ok(val) = leg.CurrentValue() {
                    let s = val.to_string();
                    if !s.is_empty() {
                        return Ok(s);
                    }
                }
            }
            if let Ok(name) = el.CachedName() {
                let s = name.to_string();
                if !s.is_empty() {
                    return Ok(s);
                }
            }
        }
        Ok(info.name)
    }

    pub fn snapshot_actionable_controls(
        _hwnd_val: isize,
        _max_depth: usize,
        _max_nodes: usize,
        _max_elements: usize,
    ) -> Result<Vec<UiaElement>> {
        Ok(Vec::new())
    }

    pub fn click_control(
        _target: ControlTarget<'_>,
        _silent: bool,
        _use_invoke: bool,
        _toggle_state: &str,
    ) -> Result<UiaActionResult> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn probe_control_exists(_target: ControlTarget<'_>) -> bool {
        false
    }

    pub fn get_control_text(_target: ControlTarget<'_>) -> Result<String> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn set_control_text(
        _text: &str,
        _target: ControlTarget<'_>,
        _silent: bool,
        _press_enter: bool,
    ) -> Result<UiaActionResult> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn background_click_point(
        _hwnd_val: isize,
        _screen_x: i32,
        _screen_y: i32,
        _right_button: bool,
    ) -> Result<bool> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn background_scroll_window(
        _hwnd_val: isize,
        _delta_clicks: i32,
        _screen_x: Option<i32>,
        _screen_y: Option<i32>,
    ) -> Result<bool> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn background_send_key(_hwnd_val: isize, _key_name: &str) -> Result<bool> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }
}

pub use imp::{
    background_click_point, background_scroll_window, background_send_key, click_control,
    get_control_text, probe_control_exists, set_control_text, snapshot_actionable_controls,
};

pub fn matches_target(info: &UiaElement, target: ControlTarget<'_>) -> bool {
    if !target.automation_id.is_empty() && info.automation_id != target.automation_id {
        return false;
    }
    if !target.control_type.is_empty()
        && !info
            .control_type
            .to_ascii_lowercase()
            .contains(&target.control_type.to_ascii_lowercase())
    {
        return false;
    }
    if !target.class_name.is_empty()
        && !info
            .class_name
            .to_ascii_lowercase()
            .contains(&target.class_name.to_ascii_lowercase())
    {
        return false;
    }
    if !target.control_name.is_empty()
        && !info
            .name
            .to_lowercase()
            .contains(&target.control_name.to_lowercase())
    {
        return false;
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn maps_standard_uia_control_types() {
        assert_eq!(control_type_name(50000), "ButtonControl");
        assert_eq!(control_type_name(50004), "EditControl");
        assert!(is_interactive_control_type("ButtonControl"));
        assert!(!is_interactive_control_type("TextControl"));
    }

    #[test]
    fn matches_target_supports_class_and_case_insensitive_filters() {
        let info = UiaElement {
            id: 1,
            name: "确定保存".into(),
            control_type: "ButtonControl".into(),
            automation_id: "btnSave".into(),
            class_name: "Qt5QWindowIcon".into(),
            cx: 100,
            cy: 200,
            editable: false,
            is_password: false,
            supports_silent: true,
            supports_scroll: false,
        };
        assert!(matches_target(
            &info,
            ControlTarget {
                control_name: "保存",
                automation_id: "btnSave",
                control_type: "button",
                class_name: "qwindow",
                ..Default::default()
            }
        ));
        assert!(!matches_target(
            &info,
            ControlTarget {
                automation_id: "btnSave2",
                ..Default::default()
            }
        ));
        assert!(!matches_target(
            &info,
            ControlTarget {
                class_name: "Win32Edit",
                ..Default::default()
            }
        ));
    }
}
