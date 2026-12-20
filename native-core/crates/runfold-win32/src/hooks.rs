//! GIL-free Win32 low-level keyboard/mouse hooks for double-Esc / F12 emergency stop and human intervention detection.

use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, AtomicU64, AtomicU8, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

pub const AUTOFORGE_SYNTHETIC_TAG: usize = 0xAF0F_6E01;
pub const DOUBLE_ESC_WINDOW_MS: u64 = 380;
pub const VK_ESCAPE_U32: u32 = 0x1B;
pub const VK_F12_U32: u32 = 0x7B;

const STOP_REASON_NONE: u8 = 0;
const STOP_REASON_F12: u8 = 1;
const STOP_REASON_DOUBLE_ESC: u8 = 2;

#[derive(Debug)]
pub struct HookState {
    pub emergency_stop: AtomicBool,
    pub human_intervened: AtomicBool,
    stop_reason_code: AtomicU8,
    esc_held: AtomicBool,
    last_esc_down_ms: AtomicU64,
    epoch: Instant,
}

impl Default for HookState {
    fn default() -> Self {
        Self {
            emergency_stop: AtomicBool::new(false),
            human_intervened: AtomicBool::new(false),
            stop_reason_code: AtomicU8::new(STOP_REASON_NONE),
            esc_held: AtomicBool::new(false),
            last_esc_down_ms: AtomicU64::new(0),
            epoch: Instant::now(),
        }
    }
}

impl HookState {
    pub fn is_stop_requested(&self) -> bool {
        self.emergency_stop.load(Ordering::Acquire)
    }

    pub fn stop_reason(&self) -> &'static str {
        match self.stop_reason_code.load(Ordering::Acquire) {
            STOP_REASON_F12 => "f12",
            STOP_REASON_DOUBLE_ESC => "double_esc",
            _ => "",
        }
    }

    pub fn reset_stop(&self) {
        self.emergency_stop.store(false, Ordering::Release);
        self.stop_reason_code
            .store(STOP_REASON_NONE, Ordering::Release);
        self.esc_held.store(false, Ordering::Release);
        self.last_esc_down_ms.store(0, Ordering::Release);
    }

    pub fn has_human_intervened(&self) -> bool {
        self.human_intervened.load(Ordering::Acquire)
    }

    pub fn reset_human_intervened(&self) {
        self.human_intervened.store(false, Ordering::Release);
    }

    pub fn now_ms(&self) -> u64 {
        self.epoch.elapsed().as_millis() as u64 + 1
    }

    /// Evaluate a physical keyboard edge in `<1 us` without locks.
    /// Single `Esc` passes through cleanly; two distinct `Esc` presses within `380 ms` (or `F12`) latch emergency stop.
    pub fn record_physical_key(&self, is_down: bool, vk_code: u32, now_ms: u64) -> bool {
        if vk_code == VK_F12_U32 {
            if is_down {
                self.stop_reason_code
                    .store(STOP_REASON_F12, Ordering::Release);
                self.emergency_stop.store(true, Ordering::Release);
                return true;
            }
            return false;
        }
        if vk_code == VK_ESCAPE_U32 {
            if !is_down {
                self.esc_held.store(false, Ordering::Release);
                return false;
            }
            let prev_ms = self.last_esc_down_ms.load(Ordering::Acquire);
            // Suppress auto-repeat while Esc is continuously held down.
            if self.esc_held.swap(true, Ordering::AcqRel) && now_ms.saturating_sub(prev_ms) < 900 {
                return false;
            }
            self.last_esc_down_ms.store(now_ms, Ordering::Release);
            if prev_ms > 0 && now_ms.saturating_sub(prev_ms) <= DOUBLE_ESC_WINDOW_MS {
                self.last_esc_down_ms.store(0, Ordering::Release);
                self.stop_reason_code
                    .store(STOP_REASON_DOUBLE_ESC, Ordering::Release);
                self.emergency_stop.store(true, Ordering::Release);
                return true;
            }
            return false;
        }
        if is_down {
            self.human_intervened.store(true, Ordering::Release);
        }
        false
    }
}

/// Platform-neutral state machine mirroring Runfold's `HumanInterventionGuard`.
pub struct InterventionState {
    epoch: Instant,
    active: AtomicBool,
    paused: AtomicBool,
    grace_until_ms: AtomicU64,
    esc_held: AtomicBool,
    last_esc_down_ms: AtomicU64,
    move_threshold_px: f64,
    overlay_pids: Mutex<Vec<u32>>,
    move_anchor: Mutex<Option<(i32, i32, u64)>>,
    events: Mutex<VecDeque<(String, String)>>,
}

impl InterventionState {
    pub fn new(move_threshold_px: u32) -> Self {
        Self {
            epoch: Instant::now(),
            active: AtomicBool::new(true),
            paused: AtomicBool::new(false),
            grace_until_ms: AtomicU64::new(0),
            esc_held: AtomicBool::new(false),
            last_esc_down_ms: AtomicU64::new(0),
            move_threshold_px: move_threshold_px.max(8) as f64,
            overlay_pids: Mutex::new(Vec::new()),
            move_anchor: Mutex::new(None),
            events: Mutex::new(VecDeque::with_capacity(16)),
        }
    }

    fn now_ms(&self) -> u64 {
        self.epoch.elapsed().as_millis() as u64
    }

    pub fn arm_grace(&self, seconds: f64) {
        let add_ms = (seconds.max(0.0) * 1000.0).round() as u64;
        self.grace_until_ms
            .store(self.now_ms().saturating_add(add_ms), Ordering::Release);
        if let Ok(mut anchor) = self.move_anchor.try_lock() {
            *anchor = None;
        }
    }

    pub fn set_paused(&self, paused: bool) {
        self.paused.store(paused, Ordering::Release);
        if paused {
            if let Ok(mut anchor) = self.move_anchor.try_lock() {
                *anchor = None;
            }
        }
    }

    pub fn set_active(&self, active: bool) {
        self.active.store(active, Ordering::Release);
    }

    pub fn set_overlay_pids(&self, pids: Vec<u32>) {
        if let Ok(mut guard) = self.overlay_pids.lock() {
            *guard = pids;
        }
    }

    pub fn is_pid_overlay(&self, pid: u32) -> bool {
        if pid == 0 {
            return false;
        }
        self.overlay_pids
            .try_lock()
            .map(|list| list.contains(&pid))
            .unwrap_or(false)
    }

    pub fn has_overlay_pids(&self) -> bool {
        self.overlay_pids
            .try_lock()
            .map(|list| !list.is_empty())
            .unwrap_or(false)
    }

    pub fn push_event(&self, kind: &str, detail: &str) {
        if let Ok(mut q) = self.events.try_lock() {
            if q.len() >= 32 {
                q.pop_front();
            }
            q.push_back((kind.to_string(), detail.to_string()));
        }
    }

    pub fn poll_event(&self) -> Option<(String, String)> {
        self.events.lock().ok()?.pop_front()
    }

    pub fn should_ignore_now(&self) -> bool {
        if !self.active.load(Ordering::Acquire) || self.paused.load(Ordering::Acquire) {
            return true;
        }
        self.now_ms() < self.grace_until_ms.load(Ordering::Acquire)
    }

    /// Evaluate a mouse hook sample (returns Some("mouse_click"|"mouse_move", detail) or None).
    /// `on_overlay_fn` is called lazily only when a real click or >=threshold movement occurs.
    pub fn evaluate_mouse<F>(
        &self,
        is_button_down: bool,
        is_move: bool,
        px: i32,
        py: i32,
        injected_or_tagged: bool,
        on_overlay_fn: F,
    ) -> Option<(&'static str, &'static str)>
    where
        F: FnOnce(i32, i32) -> bool,
    {
        if !self.active.load(Ordering::Acquire) || self.paused.load(Ordering::Acquire) {
            if let Ok(mut anchor) = self.move_anchor.try_lock() {
                *anchor = None;
            }
            return None;
        }
        let now = self.now_ms();
        if now < self.grace_until_ms.load(Ordering::Acquire) || injected_or_tagged {
            return None;
        }
        if is_button_down {
            if !on_overlay_fn(px, py) {
                if let Ok(mut anchor) = self.move_anchor.try_lock() {
                    *anchor = None;
                }
                return Some(("mouse_click", "检测到人工点击鼠标"));
            }
            return None;
        }
        if is_move {
            if let Ok(mut anchor) = self.move_anchor.try_lock() {
                match *anchor {
                    None => *anchor = Some((px, py, now)),
                    Some((_, _, ts)) if now.saturating_sub(ts) > 320 => {
                        *anchor = Some((px, py, now));
                    }
                    Some((ax, ay, _)) => {
                        let dist = (((px - ax) as f64).powi(2) + ((py - ay) as f64).powi(2)).sqrt();
                        if dist >= self.move_threshold_px {
                            if !on_overlay_fn(px, py) {
                                *anchor = None;
                                return Some(("mouse_move", "检测到人工移动鼠标"));
                            }
                            *anchor = Some((px, py, now));
                        }
                    }
                }
            }
        }
        None
    }

    pub fn evaluate_key(
        &self,
        is_key_down: bool,
        vk_code: u32,
        injected_or_tagged: bool,
    ) -> Option<(&'static str, &'static str)> {
        self.evaluate_key_at(is_key_down, vk_code, injected_or_tagged, self.now_ms() + 1)
    }

    pub fn evaluate_key_at(
        &self,
        is_key_down: bool,
        vk_code: u32,
        injected_or_tagged: bool,
        now_ms: u64,
    ) -> Option<(&'static str, &'static str)> {
        if injected_or_tagged || vk_code == VK_F12_U32 {
            return None;
        }
        if vk_code == VK_ESCAPE_U32 {
            if !is_key_down {
                self.esc_held.store(false, Ordering::Release);
                return None;
            }
            let prev_ms = self.last_esc_down_ms.load(Ordering::Acquire);
            if self.esc_held.swap(true, Ordering::AcqRel) && now_ms.saturating_sub(prev_ms) < 900 {
                return None;
            }
            self.last_esc_down_ms.store(now_ms, Ordering::Release);
            if prev_ms > 0 && now_ms.saturating_sub(prev_ms) <= DOUBLE_ESC_WINDOW_MS {
                self.last_esc_down_ms.store(0, Ordering::Release);
                return Some(("emergency_stop", "检测到双击 Esc 紧急叫停"));
            }
            if self.should_ignore_now() {
                return None;
            }
            return Some(("key_press", "检测到人工键盘操作"));
        }
        if self.should_ignore_now() {
            return None;
        }
        if is_key_down {
            return Some(("key_press", "检测到人工键盘操作"));
        }
        None
    }
}

#[cfg(windows)]
mod imp {
    use super::*;
    use std::sync::OnceLock;
    use std::thread;
    use windows::Win32::Foundation::{LPARAM, LRESULT, POINT, WPARAM};
    use windows::Win32::UI::WindowsAndMessaging::{
        CallNextHookEx, DispatchMessageW, GetAncestor, GetMessageW, GetWindowThreadProcessId,
        PeekMessageW, PostThreadMessageW, SetWindowsHookExW, TranslateMessage, UnhookWindowsHookEx,
        WindowFromPoint, GA_ROOT, HOOKPROC, KBDLLHOOKSTRUCT, LLKHF_INJECTED, LLMHF_INJECTED, MSG,
        MSLLHOOKSTRUCT, PM_NOREMOVE, WH_KEYBOARD_LL, WH_MOUSE_LL, WM_KEYDOWN, WM_KEYUP,
        WM_LBUTTONDOWN, WM_MBUTTONDOWN, WM_MOUSEMOVE, WM_QUIT, WM_RBUTTONDOWN, WM_SYSKEYDOWN,
        WM_SYSKEYUP,
    };

    static GLOBAL_HOOK_STATE: OnceLock<Arc<HookState>> = OnceLock::new();
    static INTERVENTION_SLOT: OnceLock<Mutex<Option<Arc<InterventionState>>>> = OnceLock::new();

    struct HookThreadPump {
        thread_id: u32,
        stopped: Arc<AtomicBool>,
        handle: Option<thread::JoinHandle<()>>,
    }

    impl HookThreadPump {
        fn spawn(name: &str, kb_proc: HOOKPROC, mouse_proc: HOOKPROC) -> Self {
            let stopped = Arc::new(AtomicBool::new(false));
            let stopped_bg = stopped.clone();
            let (tx, rx) = std::sync::mpsc::channel::<u32>();
            let join = thread::Builder::new()
                .name(name.into())
                .spawn(move || {
                    let mut msg = MSG::default();
                    // Force Windows to allocate this thread's message queue BEFORE publishing `tid`
                    // so an immediate `Drop` -> `PostThreadMessageW(WM_QUIT)` is never dropped.
                    // SAFETY: Initializing thread message queue and installing scoped LL hooks.
                    unsafe {
                        let _ = PeekMessageW(&mut msg, None, 0, 0, PM_NOREMOVE);
                    }
                    let kh = unsafe { SetWindowsHookExW(WH_KEYBOARD_LL, kb_proc, None, 0) }.ok();
                    let mh = unsafe { SetWindowsHookExW(WH_MOUSE_LL, mouse_proc, None, 0) }.ok();
                    let tid = unsafe { windows::Win32::System::Threading::GetCurrentThreadId() };
                    let _ = tx.send(tid);

                    // SAFETY: Standard Win32 message pump until `WM_QUIT` or `stopped`.
                    while !stopped_bg.load(Ordering::Acquire)
                        && unsafe { GetMessageW(&mut msg, None, 0, 0) }.as_bool()
                    {
                        if stopped_bg.load(Ordering::Acquire) {
                            break;
                        }
                        unsafe {
                            let _ = TranslateMessage(&msg);
                            DispatchMessageW(&msg);
                        }
                    }
                    if let Some(h) = kh {
                        unsafe {
                            let _ = UnhookWindowsHookEx(h);
                        }
                    }
                    if let Some(h) = mh {
                        unsafe {
                            let _ = UnhookWindowsHookEx(h);
                        }
                    }
                })
                .ok();
            let thread_id = rx.recv().unwrap_or(0);
            Self {
                thread_id,
                stopped,
                handle: join,
            }
        }
    }

    impl Drop for HookThreadPump {
        fn drop(&mut self) {
            self.stopped.store(true, Ordering::Release);
            if let Some(j) = self.handle.take() {
                for _ in 0..40 {
                    if self.thread_id != 0 {
                        // SAFETY: Signal dedicated hook thread message pump to exit cleanly.
                        unsafe {
                            let _ =
                                PostThreadMessageW(self.thread_id, WM_QUIT, WPARAM(0), LPARAM(0));
                        }
                    }
                    if j.is_finished() {
                        break;
                    }
                    thread::sleep(Duration::from_millis(5));
                }
                if j.is_finished() {
                    let _ = j.join();
                } else if self.thread_id != 0 {
                    unsafe {
                        let _ = PostThreadMessageW(self.thread_id, WM_QUIT, WPARAM(0), LPARAM(0));
                    }
                }
            }
        }
    }

    unsafe extern "system" fn kb_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
        if code >= 0 {
            // SAFETY: `lparam` points to `KBDLLHOOKSTRUCT` while inside `WH_KEYBOARD_LL` callback.
            let info = unsafe { &*(lparam.0 as *const KBDLLHOOKSTRUCT) };
            let injected = (info.flags.0 & LLKHF_INJECTED.0) != 0
                || info.dwExtraInfo == AUTOFORGE_SYNTHETIC_TAG;
            if !injected {
                let msg = wparam.0 as u32;
                let is_down = msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN;
                let is_up = msg == WM_KEYUP || msg == WM_SYSKEYUP;
                if is_down || is_up {
                    if let Some(st) = GLOBAL_HOOK_STATE.get() {
                        let _ = st.record_physical_key(is_down, info.vkCode, st.now_ms());
                    }
                }
            }
        }
        // SAFETY: Always forward to next hook in chain.
        unsafe { CallNextHookEx(None, code, wparam, lparam) }
    }

    unsafe extern "system" fn mouse_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
        if code >= 0 {
            // SAFETY: `lparam` points to `MSLLHOOKSTRUCT` while inside `WH_MOUSE_LL` callback.
            let info = unsafe { &*(lparam.0 as *const MSLLHOOKSTRUCT) };
            let injected =
                (info.flags & LLMHF_INJECTED) != 0 || info.dwExtraInfo == AUTOFORGE_SYNTHETIC_TAG;
            if !injected {
                let msg = wparam.0 as u32;
                if msg == WM_LBUTTONDOWN || msg == WM_RBUTTONDOWN {
                    if let Some(st) = GLOBAL_HOOK_STATE.get() {
                        st.human_intervened.store(true, Ordering::Release);
                    }
                }
            }
        }
        // SAFETY: Always forward to next hook in chain.
        unsafe { CallNextHookEx(None, code, wparam, lparam) }
    }

    pub struct NativeHookGuard {
        _pump: HookThreadPump,
        pub state: Arc<HookState>,
    }

    impl NativeHookGuard {
        pub fn start() -> Self {
            let state = GLOBAL_HOOK_STATE
                .get_or_init(|| Arc::new(HookState::default()))
                .clone();
            state.reset_stop();
            state.reset_human_intervened();
            let pump = HookThreadPump::spawn("RunfoldNativeHooks", Some(kb_proc), Some(mouse_proc));
            Self { _pump: pump, state }
        }
    }

    fn is_point_on_overlay(st: &InterventionState, px: i32, py: i32) -> bool {
        if !st.has_overlay_pids() {
            return false;
        }
        // SAFETY: Querying root window owner PID at pointer coordinates.
        unsafe {
            let hwnd = WindowFromPoint(POINT { x: px, y: py });
            if hwnd.is_invalid() {
                return false;
            }
            let root = GetAncestor(hwnd, GA_ROOT);
            let target = if root.is_invalid() { hwnd } else { root };
            let mut pid: u32 = 0;
            GetWindowThreadProcessId(target, Some(&mut pid));
            st.is_pid_overlay(pid)
        }
    }

    unsafe extern "system" fn intervention_kb_proc(
        code: i32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        if code >= 0 {
            let info = unsafe { &*(lparam.0 as *const KBDLLHOOKSTRUCT) };
            let injected = (info.flags.0 & LLKHF_INJECTED.0) != 0
                || info.dwExtraInfo == AUTOFORGE_SYNTHETIC_TAG;
            let msg = wparam.0 as u32;
            let is_down = msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN;
            let is_up = msg == WM_KEYUP || msg == WM_SYSKEYUP;
            if is_down || is_up {
                if let Some(slot) = INTERVENTION_SLOT.get() {
                    if let Ok(guard) = slot.try_lock() {
                        if let Some(ref st) = *guard {
                            if let Some((kind, detail)) =
                                st.evaluate_key(is_down, info.vkCode, injected)
                            {
                                st.push_event(kind, detail);
                            }
                        }
                    }
                }
            }
        }
        unsafe { CallNextHookEx(None, code, wparam, lparam) }
    }

    unsafe extern "system" fn intervention_mouse_proc(
        code: i32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        if code >= 0 {
            let info = unsafe { &*(lparam.0 as *const MSLLHOOKSTRUCT) };
            let injected =
                (info.flags & LLMHF_INJECTED) != 0 || info.dwExtraInfo == AUTOFORGE_SYNTHETIC_TAG;
            let msg = wparam.0 as u32;
            let is_btn = msg == WM_LBUTTONDOWN || msg == WM_RBUTTONDOWN || msg == WM_MBUTTONDOWN;
            let is_move = msg == WM_MOUSEMOVE;
            if (is_btn || is_move) && !injected {
                if let Some(slot) = INTERVENTION_SLOT.get() {
                    if let Ok(guard) = slot.try_lock() {
                        if let Some(ref st) = *guard {
                            if let Some((kind, detail)) = st.evaluate_mouse(
                                is_btn,
                                is_move,
                                info.pt.x,
                                info.pt.y,
                                injected,
                                |x, y| is_point_on_overlay(st, x, y),
                            ) {
                                st.push_event(kind, detail);
                            }
                        }
                    }
                }
            }
        }
        unsafe { CallNextHookEx(None, code, wparam, lparam) }
    }

    pub struct NativeInterventionGuard {
        _pump: HookThreadPump,
        pub state: Arc<InterventionState>,
    }

    impl NativeInterventionGuard {
        pub fn start(move_threshold_px: u32) -> Self {
            let state = Arc::new(InterventionState::new(move_threshold_px));
            let slot = INTERVENTION_SLOT.get_or_init(|| Mutex::new(None));
            if let Ok(mut g) = slot.lock() {
                *g = Some(state.clone());
            }
            let pump = HookThreadPump::spawn(
                "RunfoldInterventionHooks",
                Some(intervention_kb_proc),
                Some(intervention_mouse_proc),
            );
            Self { _pump: pump, state }
        }
    }

    impl Drop for NativeInterventionGuard {
        fn drop(&mut self) {
            self.state.set_active(false);
            if let Some(slot) = INTERVENTION_SLOT.get() {
                if let Ok(mut g) = slot.lock() {
                    if g.as_ref().is_some_and(|s| Arc::ptr_eq(s, &self.state)) {
                        *g = None;
                    }
                }
            }
        }
    }

    #[cfg(test)]
    mod win_tests {
        use super::*;

        #[test]
        fn rapid_start_and_drop_never_deadlocks() {
            for _ in 0..20 {
                let g = NativeHookGuard::start();
                assert!(!g.state.is_stop_requested());
                drop(g);
            }
        }
    }
}

#[cfg(not(windows))]
mod imp {
    use super::*;

    pub struct NativeHookGuard {
        pub state: Arc<HookState>,
    }

    impl NativeHookGuard {
        pub fn start() -> Self {
            Self {
                state: Arc::new(HookState::default()),
            }
        }
    }

    pub struct NativeInterventionGuard {
        pub state: Arc<InterventionState>,
    }

    impl NativeInterventionGuard {
        pub fn start(move_threshold_px: u32) -> Self {
            Self {
                state: Arc::new(InterventionState::new(move_threshold_px)),
            }
        }
    }
}

pub use imp::{NativeHookGuard, NativeInterventionGuard};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn intervention_filter_respects_synthetic_tag_grace_and_move_threshold() {
        let st = InterventionState::new(58);
        assert!(st.evaluate_key(true, 0x41, true).is_none()); // synthetic ignored
        assert!(st.evaluate_key(true, 0x7B, false).is_none()); // VK_F12 ignored
        assert_eq!(
            st.evaluate_key(true, 0x41, false).map(|e| e.0),
            Some("key_press")
        );

        // Grace period suppresses immediate physical clicks/moves
        st.arm_grace(0.5);
        assert!(st
            .evaluate_mouse(true, false, 100, 100, false, |_, _| false)
            .is_none());

        st.grace_until_ms.store(0, Ordering::Release);
        // Click inside overlay PID is ignored; outside overlay fires
        assert!(st
            .evaluate_mouse(true, false, 100, 100, false, |_, _| true)
            .is_none());
        assert_eq!(
            st.evaluate_mouse(true, false, 100, 100, false, |_, _| false)
                .map(|e| e.0),
            Some("mouse_click")
        );

        // Movement below threshold sets anchor without firing; >=58px fires
        assert!(st
            .evaluate_mouse(false, true, 10, 10, false, |_, _| false)
            .is_none());
        assert!(st
            .evaluate_mouse(false, true, 30, 10, false, |_, _| false)
            .is_none());
        assert_eq!(
            st.evaluate_mouse(false, true, 80, 10, false, |_, _| false)
                .map(|e| e.0),
            Some("mouse_move")
        );
    }

    #[test]
    fn double_esc_triggers_stop_without_false_positive_on_single_or_held_esc() {
        let hook = HookState::default();
        // Single Esc must NOT latch emergency_stop or human_intervened
        assert!(!hook.record_physical_key(true, VK_ESCAPE_U32, 100));
        assert!(!hook.is_stop_requested());
        assert!(!hook.has_human_intervened());

        // Auto-repeat while holding Esc down must NOT trigger double-Esc
        assert!(!hook.record_physical_key(true, VK_ESCAPE_U32, 140));
        assert!(!hook.record_physical_key(true, VK_ESCAPE_U32, 180));
        assert!(!hook.is_stop_requested());

        // Release Esc, wait > 380ms, press again -> still single Esc
        assert!(!hook.record_physical_key(false, VK_ESCAPE_U32, 200));
        assert!(!hook.record_physical_key(true, VK_ESCAPE_U32, 650));
        assert!(!hook.is_stop_requested());

        // Release and press a second time within 380ms -> latches double_esc emergency stop!
        assert!(!hook.record_physical_key(false, VK_ESCAPE_U32, 700));
        assert!(hook.record_physical_key(true, VK_ESCAPE_U32, 860));
        assert!(hook.is_stop_requested());
        assert_eq!(hook.stop_reason(), "double_esc");

        hook.reset_stop();
        assert!(!hook.is_stop_requested());
        assert_eq!(hook.stop_reason(), "");

        // F12 continues to work as single-key emergency stop
        assert!(hook.record_physical_key(true, VK_F12_U32, 1000));
        assert!(hook.is_stop_requested());
        assert_eq!(hook.stop_reason(), "f12");

        // InterventionState also emits emergency_stop on double-Esc even inside grace period
        let iv = InterventionState::new(40);
        iv.arm_grace(2.0);
        assert!(iv
            .evaluate_key_at(true, VK_ESCAPE_U32, false, 100)
            .is_none());
        assert!(iv
            .evaluate_key_at(false, VK_ESCAPE_U32, false, 130)
            .is_none());
        assert_eq!(
            iv.evaluate_key_at(true, VK_ESCAPE_U32, false, 280)
                .map(|e| e.0),
            Some("emergency_stop")
        );
    }
}
