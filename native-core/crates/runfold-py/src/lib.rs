//! PyO3 ABI3 extension exposing Runfold's Rust native sensory/motor implementation.

use pyo3::exceptions::PyRuntimeError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList};
use runfold_win32::audio::{
    analyze_pcm16_frame, audio_input_device_count, encode_pcm16_wav,
    NativeVoiceListener as WinNativeVoiceListener, SegmenterConfig, VadConfig,
    VadUtteranceSegmenter, VoiceEvent,
};
use runfold_win32::capture::{
    capture_dirty_screen, capture_primary_bgra_if_changed, capture_region_bgr, capture_region_bgra,
    capture_screen_region, capture_stats as win_capture_stats, capture_window_surface,
    compute_dhash, diff_luma_tiles as win_diff_luma_tiles, hamming_distance,
    sample_screen_luma as win_sample_screen_luma,
};
use runfold_win32::hooks::{
    NativeHookGuard, NativeInterventionGuard as WinNativeInterventionGuard,
};
use runfold_win32::uia::{
    background_click_point, background_scroll_window, background_send_key, click_control,
    get_control_text, probe_control_exists, set_control_text, snapshot_actionable_controls,
    ControlTarget,
};
use runfold_win32::window::{
    active_non_studio_window, find_parallel_target_window, find_window, list_windows, WindowInfo,
};
use runfold_win32::{ensure_dpi_aware, NativeError};
use std::sync::Mutex;

fn to_py_err(err: NativeError) -> PyErr {
    PyRuntimeError::new_err(err.to_string())
}

fn window_to_dict(py: Python<'_>, w: &WindowInfo) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    d.set_item("hwnd", w.hwnd)?;
    d.set_item("title", &w.title)?;
    d.set_item("class_name", &w.class_name)?;
    d.set_item("pid", w.pid)?;
    d.set_item("process", &w.process)?;
    let r = PyDict::new(py);
    r.set_item("left", w.rect.left)?;
    r.set_item("top", w.rect.top)?;
    r.set_item("right", w.rect.right)?;
    r.set_item("bottom", w.rect.bottom)?;
    r.set_item("width", w.rect.width)?;
    r.set_item("height", w.rect.height)?;
    d.set_item("rect", r)?;
    d.set_item("minimized", w.minimized)?;
    d.set_item("foreground", w.foreground)?;
    Ok(d.unbind())
}

#[pyclass]
pub struct NativeStopGuard {
    inner: NativeHookGuard,
}

#[pymethods]
impl NativeStopGuard {
    #[new]
    fn new() -> Self {
        Self {
            inner: NativeHookGuard::start(),
        }
    }

    fn is_stop_requested(&self) -> bool {
        self.inner.state.is_stop_requested()
    }

    fn stop_reason(&self) -> &'static str {
        self.inner.state.stop_reason()
    }

    fn reset_stop(&self) {
        self.inner.state.reset_stop();
    }

    fn has_human_intervened(&self) -> bool {
        self.inner.state.has_human_intervened()
    }

    fn reset_human_intervened(&self) {
        self.inner.state.reset_human_intervened();
    }
}

/// Native Win32 physical human-intervention detector (replaces Python pynput listeners).
#[pyclass]
pub struct NativeInterventionGuard {
    move_threshold_px: u32,
    inner: Mutex<Option<WinNativeInterventionGuard>>,
}

#[pymethods]
impl NativeInterventionGuard {
    #[new]
    #[pyo3(signature = (move_threshold_px=58))]
    fn new(move_threshold_px: u32) -> Self {
        Self {
            move_threshold_px,
            inner: Mutex::new(None),
        }
    }

    fn start(&self) -> PyResult<()> {
        let mut guard = self
            .inner
            .lock()
            .map_err(|_| PyRuntimeError::new_err("Intervention guard lock poisoned"))?;
        if guard.is_none() {
            *guard = Some(WinNativeInterventionGuard::start(self.move_threshold_px));
        }
        Ok(())
    }

    fn stop(&self, py: Python<'_>) -> PyResult<()> {
        let old = {
            let mut guard = self
                .inner
                .lock()
                .map_err(|_| PyRuntimeError::new_err("Intervention guard lock poisoned"))?;
            guard.take()
        };
        py.allow_threads(move || drop(old));
        Ok(())
    }

    #[pyo3(signature = (seconds=0.70))]
    fn arm_grace(&self, seconds: f64) -> PyResult<()> {
        let guard = self
            .inner
            .lock()
            .map_err(|_| PyRuntimeError::new_err("Intervention guard lock poisoned"))?;
        if let Some(ref g) = *guard {
            g.state.arm_grace(seconds);
        }
        Ok(())
    }

    fn set_paused(&self, paused: bool) -> PyResult<()> {
        let guard = self
            .inner
            .lock()
            .map_err(|_| PyRuntimeError::new_err("Intervention guard lock poisoned"))?;
        if let Some(ref g) = *guard {
            g.state.set_paused(paused);
        }
        Ok(())
    }

    fn set_overlay_pids(&self, pids: Vec<u32>) -> PyResult<()> {
        let guard = self
            .inner
            .lock()
            .map_err(|_| PyRuntimeError::new_err("Intervention guard lock poisoned"))?;
        if let Some(ref g) = *guard {
            g.state.set_overlay_pids(pids);
        }
        Ok(())
    }

    fn poll_event(&self) -> PyResult<Option<(String, String)>> {
        let guard = self
            .inner
            .lock()
            .map_err(|_| PyRuntimeError::new_err("Intervention guard lock poisoned"))?;
        Ok(guard.as_ref().and_then(|g| g.state.poll_event()))
    }
}

/// Native Rust provider matching Runfold's Python `SensoryMotorProvider` protocol.
#[pyclass]
pub struct NativeSensoryMotor;

#[pymethods]
impl NativeSensoryMotor {
    #[new]
    fn new() -> Self {
        ensure_dpi_aware();
        Self
    }

    #[pyo3(signature = (prompt="", max_workflows=5, max_tables=5, max_memories=6))]
    fn capture_context_snapshot(
        &self,
        py: Python<'_>,
        prompt: &str,
        max_workflows: usize,
        max_tables: usize,
        max_memories: usize,
    ) -> PyResult<Py<PyAny>> {
        // Delegate SQLite workflow/table/memory ranking to PythonSensoryMotor, then overlay native active window.
        let sm_mod = py.import("app.core.sensory_motor")?;
        let py_provider = sm_mod.getattr("PythonSensoryMotor")?.call0()?;
        let kwargs = PyDict::new(py);
        kwargs.set_item("max_workflows", max_workflows)?;
        kwargs.set_item("max_tables", max_tables)?;
        kwargs.set_item("max_memories", max_memories)?;
        let snap = py_provider.call_method("capture_context_snapshot", (prompt,), Some(&kwargs))?;
        if let Some(win) = active_non_studio_window() {
            let win_dict = window_to_dict(py, &win)?;
            snap.setattr("active_window", win_dict)?;
        }
        Ok(snap.unbind())
    }

    #[pyo3(signature = (page, max_elements=60, include_screenshot=true))]
    fn observe_web(
        &self,
        py: Python<'_>,
        page: Py<PyAny>,
        max_elements: usize,
        include_screenshot: bool,
    ) -> PyResult<Py<PyAny>> {
        let web_som = py.import("app.core.web_som")?;
        let kwargs = PyDict::new(py);
        kwargs.set_item("max_elements", max_elements)?;
        kwargs.set_item("include_screenshot", include_screenshot)?;
        let res = web_som.call_method("observe_web_som", (page,), Some(&kwargs))?;
        Ok(res.unbind())
    }

    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (window_title="", include_screenshot=true, max_elements=50, max_width=1440, quality=80, prefer_background=false))]
    fn observe_desktop(
        &self,
        py: Python<'_>,
        window_title: &str,
        include_screenshot: bool,
        max_elements: usize,
        max_width: u32,
        quality: u8,
        prefer_background: bool,
    ) -> PyResult<Py<PyDict>> {
        let target = if !window_title.trim().is_empty() {
            find_window(window_title, "", None, false)
        } else if prefer_background {
            find_parallel_target_window("", "", true)
        } else {
            active_non_studio_window()
        };

        let elements = if let Some(ref win) = target {
            snapshot_actionable_controls(win.hwnd, 7, 320, max_elements).unwrap_or_default()
        } else {
            Vec::new()
        };

        let out = PyDict::new(py);
        let elems_list = PyList::empty(py);
        for el in &elements {
            let d = PyDict::new(py);
            d.set_item("id", el.id)?;
            d.set_item("name", &el.name)?;
            d.set_item("control_type", &el.control_type)?;
            d.set_item("automation_id", &el.automation_id)?;
            d.set_item("class_name", &el.class_name)?;
            d.set_item("cx", el.cx)?;
            d.set_item("cy", el.cy)?;
            d.set_item("editable", el.editable)?;
            d.set_item("is_password", el.is_password)?;
            d.set_item("supports_silent", el.supports_silent)?;
            d.set_item("supports_scroll", el.supports_scroll)?;
            elems_list.append(d)?;
        }
        out.set_item("elements", elems_list)?;

        if let Some(ref win) = target {
            out.set_item("window", window_to_dict(py, win)?)?;
        } else {
            out.set_item("window", PyDict::new(py))?;
        }

        if include_screenshot || elements.is_empty() {
            let shot = if let Some(ref win) = target {
                if prefer_background || !win.foreground {
                    capture_window_surface(win.hwnd, win.rect, max_width, quality)
                        .map_err(to_py_err)?
                } else {
                    capture_screen_region(Some(win.rect), max_width, quality).map_err(to_py_err)?
                }
            } else {
                capture_screen_region(None, max_width, quality).map_err(to_py_err)?
            };
            out.set_item("data_url", &shot.data_url)?;
            out.set_item("orig_width", shot.orig_width)?;
            out.set_item("orig_height", shot.orig_height)?;
            out.set_item("scale", shot.scale)?;
            out.set_item("offset_x", shot.offset_x)?;
            out.set_item("offset_y", shot.offset_y)?;
            out.set_item("dhash", shot.dhash)?;
            out.set_item("signature", &shot.signature)?;
            out.set_item("vision_attached", true)?;
        } else {
            let elems_json = serde_json::to_string(&elements).unwrap_or_default();
            let sig = runfold_win32::capture::blake2s_16_hex(elems_json.as_bytes());
            out.set_item("data_url", "")?;
            out.set_item("orig_width", 0)?;
            out.set_item("orig_height", 0)?;
            out.set_item("scale", 1.0)?;
            out.set_item("offset_x", 0)?;
            out.set_item("offset_y", 0)?;
            out.set_item("signature", sig)?;
            out.set_item("vision_attached", false)?;
        }

        Ok(out.unbind())
    }

    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (silent=false, window_title="", process_name="", control_name="", automation_id="", control_type="", use_invoke=true, class_name="", index=0, toggle_state="click"))]
    fn click_control(
        &self,
        py: Python<'_>,
        silent: bool,
        window_title: &str,
        process_name: &str,
        control_name: &str,
        automation_id: &str,
        control_type: &str,
        use_invoke: bool,
        class_name: &str,
        index: usize,
        toggle_state: &str,
    ) -> PyResult<Py<PyDict>> {
        let res = click_control(
            ControlTarget {
                window_title,
                process_name,
                control_name,
                automation_id,
                control_type,
                class_name,
                index,
            },
            silent,
            use_invoke,
            toggle_state,
        )
        .map_err(to_py_err)?;
        let d = PyDict::new(py);
        d.set_item("name", &res.name)?;
        d.set_item("control_type", &res.control_type)?;
        d.set_item("automation_id", &res.automation_id)?;
        d.set_item("cx", res.cx)?;
        d.set_item("cy", res.cy)?;
        d.set_item("silent", res.silent)?;
        d.set_item("is_password", res.is_password)?;
        Ok(d.unbind())
    }

    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (text, silent=false, window_title="", process_name="", control_name="", automation_id="", control_type="", press_enter=false, class_name="", index=0))]
    fn set_control_text(
        &self,
        py: Python<'_>,
        text: &str,
        silent: bool,
        window_title: &str,
        process_name: &str,
        control_name: &str,
        automation_id: &str,
        control_type: &str,
        press_enter: bool,
        class_name: &str,
        index: usize,
    ) -> PyResult<Py<PyDict>> {
        if press_enter && silent {
            return Err(PyRuntimeError::new_err(
                "后台静默写入不支持同时发送回车按键",
            ));
        }
        let res = set_control_text(
            text,
            ControlTarget {
                window_title,
                process_name,
                control_name,
                automation_id,
                control_type,
                class_name,
                index,
            },
            silent,
            press_enter,
        )
        .map_err(to_py_err)?;
        let d = PyDict::new(py);
        d.set_item("name", &res.name)?;
        d.set_item("control_type", &res.control_type)?;
        d.set_item("automation_id", &res.automation_id)?;
        d.set_item("cx", res.cx)?;
        d.set_item("cy", res.cy)?;
        d.set_item("silent", res.silent)?;
        d.set_item("is_password", res.is_password)?;
        Ok(d.unbind())
    }

    #[pyo3(signature = (hwnd, screen_x, screen_y, right_button=false))]
    fn background_click(
        &self,
        hwnd: isize,
        screen_x: i32,
        screen_y: i32,
        right_button: bool,
    ) -> PyResult<bool> {
        background_click_point(hwnd, screen_x, screen_y, right_button).map_err(to_py_err)
    }

    #[pyo3(signature = (hwnd, delta_clicks=-3, screen_x=None, screen_y=None))]
    fn background_scroll(
        &self,
        hwnd: isize,
        delta_clicks: i32,
        screen_x: Option<i32>,
        screen_y: Option<i32>,
    ) -> PyResult<bool> {
        background_scroll_window(hwnd, delta_clicks, screen_x, screen_y).map_err(to_py_err)
    }

    #[pyo3(signature = (hwnd, key="PageDown"))]
    fn background_key(&self, hwnd: isize, key: &str) -> PyResult<bool> {
        background_send_key(hwnd, key).map_err(to_py_err)
    }

    #[pyo3(signature = (title_pattern="", process_pattern="", prefer_background=true))]
    fn find_parallel_window(
        &self,
        py: Python<'_>,
        title_pattern: &str,
        process_pattern: &str,
        prefer_background: bool,
    ) -> PyResult<Option<Py<PyDict>>> {
        match find_parallel_target_window(title_pattern, process_pattern, prefer_background) {
            Some(win) => Ok(Some(window_to_dict(py, &win)?)),
            None => Ok(None),
        }
    }
}

fn voice_event_to_dict(py: Python<'_>, ev: VoiceEvent) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    match ev {
        VoiceEvent::SpeechStart { rms } => {
            d.set_item("type", "speech_start")?;
            d.set_item("rms", rms)?;
        }
        VoiceEvent::UtteranceReady {
            wav_bytes,
            duration_ms,
            peak_rms,
        } => {
            d.set_item("type", "utterance")?;
            d.set_item("wav_bytes", PyBytes::new(py, &wav_bytes))?;
            d.set_item("duration_ms", duration_ms)?;
            d.set_item("peak_rms", peak_rms)?;
        }
        VoiceEvent::Error { message } => {
            d.set_item("type", "error")?;
            d.set_item("message", message)?;
        }
    }
    Ok(d.unbind())
}

fn segmenter_config(sample_rate: u32, rms_threshold: f32, silence_ms: u32) -> SegmenterConfig {
    let frame_ms = 30u32;
    let hangover_frames = (silence_ms.max(120) / frame_ms).max(4) as usize;
    SegmenterConfig {
        sample_rate: sample_rate.max(8000),
        vad: VadConfig {
            rms_threshold: rms_threshold.clamp(0.002, 0.5),
            ..Default::default()
        },
        hangover_frames,
        ..Default::default()
    }
}

/// Pure-Rust streaming VAD utterance segmenter for WebSocket / microphone PCM16 chunks.
#[pyclass]
pub struct NativeVadSegmenter {
    inner: Mutex<VadUtteranceSegmenter>,
}

#[pymethods]
impl NativeVadSegmenter {
    #[new]
    #[pyo3(signature = (sample_rate=16000, rms_threshold=0.015, silence_ms=660))]
    fn new(sample_rate: u32, rms_threshold: f32, silence_ms: u32) -> Self {
        Self {
            inner: Mutex::new(VadUtteranceSegmenter::new(segmenter_config(
                sample_rate,
                rms_threshold,
                silence_ms,
            ))),
        }
    }

    fn is_speaking(&self) -> PyResult<bool> {
        let seg = self
            .inner
            .lock()
            .map_err(|_| PyRuntimeError::new_err("VAD segmenter lock poisoned"))?;
        Ok(seg.is_speaking())
    }

    fn push_pcm16(&self, py: Python<'_>, pcm16_le: &[u8]) -> PyResult<Vec<Py<PyDict>>> {
        let mut samples = Vec::with_capacity(pcm16_le.len() / 2);
        for pair in pcm16_le.as_chunks::<2>().0 {
            samples.push(i16::from_le_bytes(*pair));
        }
        let events = {
            let mut seg = self
                .inner
                .lock()
                .map_err(|_| PyRuntimeError::new_err("VAD segmenter lock poisoned"))?;
            seg.push_frame(&samples)
        };
        events
            .into_iter()
            .map(|ev| voice_event_to_dict(py, ev))
            .collect()
    }

    fn flush(&self, py: Python<'_>) -> PyResult<Vec<Py<PyDict>>> {
        let events = {
            let mut seg = self
                .inner
                .lock()
                .map_err(|_| PyRuntimeError::new_err("VAD segmenter lock poisoned"))?;
            seg.flush()
        };
        events
            .into_iter()
            .map(|ev| voice_event_to_dict(py, ev))
            .collect()
    }
}

/// Native Windows continuous OS microphone capture with integrated VAD utterance segmentation.
#[pyclass]
pub struct NativeVoiceListener {
    cfg: SegmenterConfig,
    inner: Mutex<Option<WinNativeVoiceListener>>,
}

#[pymethods]
impl NativeVoiceListener {
    #[new]
    #[pyo3(signature = (sample_rate=16000, rms_threshold=0.015, silence_ms=660))]
    fn new(sample_rate: u32, rms_threshold: f32, silence_ms: u32) -> Self {
        Self {
            cfg: segmenter_config(sample_rate, rms_threshold, silence_ms),
            inner: Mutex::new(None),
        }
    }

    fn start(&self) -> PyResult<()> {
        let mut guard = self
            .inner
            .lock()
            .map_err(|_| PyRuntimeError::new_err("Voice listener lock poisoned"))?;
        if let Some(ref listener) = *guard {
            if listener.is_running() {
                return Ok(());
            }
        }
        let listener = WinNativeVoiceListener::start(self.cfg).map_err(to_py_err)?;
        *guard = Some(listener);
        Ok(())
    }

    fn stop(&self) -> PyResult<()> {
        let mut guard = self
            .inner
            .lock()
            .map_err(|_| PyRuntimeError::new_err("Voice listener lock poisoned"))?;
        if let Some(mut listener) = guard.take() {
            listener.stop();
        }
        Ok(())
    }

    fn is_running(&self) -> bool {
        self.inner
            .lock()
            .ok()
            .and_then(|g| g.as_ref().map(|l| l.is_running()))
            .unwrap_or(false)
    }

    fn poll_event(&self, py: Python<'_>) -> PyResult<Option<Py<PyDict>>> {
        let ev = {
            let guard = self
                .inner
                .lock()
                .map_err(|_| PyRuntimeError::new_err("Voice listener lock poisoned"))?;
            guard.as_ref().and_then(|l| l.poll_event())
        };
        match ev {
            Some(event) => Ok(Some(voice_event_to_dict(py, event)?)),
            None => Ok(None),
        }
    }
}

#[pyfunction]
fn create_sensory_motor() -> NativeSensoryMotor {
    NativeSensoryMotor::new()
}

#[pyfunction]
fn list_desktop_windows(py: Python<'_>, include_empty_title: bool) -> PyResult<Py<PyList>> {
    let wins = list_windows(include_empty_title);
    let out = PyList::empty(py);
    for w in &wins {
        out.append(window_to_dict(py, w)?)?;
    }
    Ok(out.unbind())
}

#[pyfunction]
fn frame_dhash(rgba: &[u8], width: u32, height: u32) -> u64 {
    compute_dhash(rgba, width, height)
}

#[pyfunction]
fn frame_dhash_distance(a: u64, b: u64) -> u32 {
    hamming_distance(a, b)
}

#[pyfunction]
#[pyo3(signature = (dst_w=240, dst_h=144))]
fn sample_screen_luma(py: Python<'_>, dst_w: u32, dst_h: u32) -> PyResult<(Py<PyBytes>, f32, u64)> {
    let sample = py
        .allow_threads(|| win_sample_screen_luma(dst_w, dst_h))
        .map_err(to_py_err)?;
    let bytes = PyBytes::new(py, &sample.luma).unbind();
    Ok((bytes, sample.std_dev, sample.dhash))
}

#[pyfunction]
#[pyo3(signature = (prev, cur, w=240, h=144, tile_cols=8, tile_rows=6))]
fn diff_luma_tiles(
    prev: &[u8],
    cur: &[u8],
    w: u32,
    h: u32,
    tile_cols: u32,
    tile_rows: u32,
) -> (f32, f32) {
    let diff = win_diff_luma_tiles(prev, cur, w, h, tile_cols, tile_rows);
    (diff.mean_abs_diff, diff.max_tile_abs_diff)
}

#[pyfunction]
#[pyo3(signature = (pcm16_le, sample_rate=16000))]
fn encode_pcm16_wav_bytes<'py>(
    py: Python<'py>,
    pcm16_le: &[u8],
    sample_rate: u32,
) -> Bound<'py, PyBytes> {
    let mut samples = Vec::with_capacity(pcm16_le.len() / 2);
    for pair in pcm16_le.as_chunks::<2>().0 {
        samples.push(i16::from_le_bytes(*pair));
    }
    let wav = encode_pcm16_wav(&samples, sample_rate);
    PyBytes::new(py, &wav)
}

fn parse_optional_rect(
    left: Option<i32>,
    top: Option<i32>,
    width: Option<i32>,
    height: Option<i32>,
) -> Option<runfold_win32::window::WindowRect> {
    match (left, top, width, height) {
        (Some(l), Some(t), Some(w), Some(h)) if w > 0 && h > 0 => {
            Some(runfold_win32::window::WindowRect {
                left: l,
                top: t,
                right: l + w,
                bottom: t + h,
                width: w,
                height: h,
            })
        }
        _ => None,
    }
}

#[pyfunction]
#[pyo3(signature = (left=None, top=None, width=None, height=None))]
fn capture_raw_bgra(
    py: Python<'_>,
    left: Option<i32>,
    top: Option<i32>,
    width: Option<i32>,
    height: Option<i32>,
) -> PyResult<(Py<PyBytes>, u32, u32, i32, i32)> {
    let region = parse_optional_rect(left, top, width, height);
    let (bgra, w, h, ox, oy) = py
        .allow_threads(|| capture_region_bgra(region))
        .map_err(to_py_err)?;
    Ok((PyBytes::new(py, &bgra).unbind(), w, h, ox, oy))
}

#[pyfunction]
#[pyo3(signature = (left=None, top=None, width=None, height=None))]
fn capture_raw_bgr(
    py: Python<'_>,
    left: Option<i32>,
    top: Option<i32>,
    width: Option<i32>,
    height: Option<i32>,
) -> PyResult<(Py<PyBytes>, u32, u32, i32, i32)> {
    let region = parse_optional_rect(left, top, width, height);
    let (bgr, w, h, ox, oy) = py
        .allow_threads(|| capture_region_bgr(region))
        .map_err(to_py_err)?;
    Ok((PyBytes::new(py, &bgr).unbind(), w, h, ox, oy))
}

#[pyfunction]
#[pyo3(signature = (last_seq=None))]
fn capture_bgra_if_changed(
    py: Python<'_>,
    last_seq: Option<u64>,
) -> PyResult<(bool, u64, Py<PyBytes>, u32, u32)> {
    let (changed, seq, bgra, w, h) = py
        .allow_threads(|| capture_primary_bgra_if_changed(last_seq))
        .map_err(to_py_err)?;
    Ok((changed, seq, PyBytes::new(py, &bgra).unbind(), w, h))
}

#[pyfunction]
#[pyo3(signature = (last_dhash=None, min_hamming=2, max_width=1024, quality=65))]
fn capture_dirty_jpeg(
    py: Python<'_>,
    last_dhash: Option<u64>,
    min_hamming: u32,
    max_width: u32,
    quality: u8,
) -> PyResult<(bool, u64, Option<String>)> {
    let (changed, cur_dhash, frame) = py
        .allow_threads(|| capture_dirty_screen(last_dhash, min_hamming, max_width, quality))
        .map_err(to_py_err)?;
    Ok((changed, cur_dhash, frame.map(|f| f.data_url)))
}

#[pyfunction]
fn capture_stats(py: Python<'_>) -> PyResult<Py<PyDict>> {
    let st = win_capture_stats();
    let d = PyDict::new(py);
    d.set_item("dxgi_frames", st.dxgi_frames)?;
    d.set_item("cache_hits", st.cache_hits)?;
    d.set_item("gdi_fallbacks", st.gdi_fallbacks)?;
    d.set_item("last_dhash", st.last_dhash)?;
    d.set_item("frame_seq", st.frame_seq)?;
    Ok(d.unbind())
}

#[allow(clippy::too_many_arguments)]
#[pyfunction]
#[pyo3(signature = (window_title="", process_name="", control_name="", automation_id="", control_type="", class_name="", index=0))]
fn uia_probe_control(
    py: Python<'_>,
    window_title: &str,
    process_name: &str,
    control_name: &str,
    automation_id: &str,
    control_type: &str,
    class_name: &str,
    index: usize,
) -> bool {
    let target = ControlTarget {
        window_title,
        process_name,
        control_name,
        automation_id,
        control_type,
        class_name,
        index,
    };
    py.allow_threads(move || probe_control_exists(target))
}

#[allow(clippy::too_many_arguments)]
#[pyfunction]
#[pyo3(signature = (window_title="", process_name="", control_name="", automation_id="", control_type="", class_name="", index=0))]
fn uia_get_text(
    py: Python<'_>,
    window_title: &str,
    process_name: &str,
    control_name: &str,
    automation_id: &str,
    control_type: &str,
    class_name: &str,
    index: usize,
) -> PyResult<String> {
    let target = ControlTarget {
        window_title,
        process_name,
        control_name,
        automation_id,
        control_type,
        class_name,
        index,
    };
    py.allow_threads(move || get_control_text(target))
        .map_err(to_py_err)
}

#[pyfunction]
fn audio_probe(py: Python<'_>) -> PyResult<Py<PyDict>> {
    let d = PyDict::new(py);
    d.set_item("input_devices", audio_input_device_count())?;
    let sample = analyze_pcm16_frame(&[0i16; 160], VadConfig::default());
    d.set_item("vad_ready", !sample.is_speech)?;
    Ok(d.unbind())
}

#[pymodule]
fn runfold_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    ensure_dpi_aware();
    m.add_class::<NativeSensoryMotor>()?;
    m.add_class::<NativeStopGuard>()?;
    m.add_class::<NativeInterventionGuard>()?;
    m.add_class::<NativeVadSegmenter>()?;
    m.add_class::<NativeVoiceListener>()?;
    m.add_function(wrap_pyfunction!(create_sensory_motor, m)?)?;
    m.add_function(wrap_pyfunction!(list_desktop_windows, m)?)?;
    m.add_function(wrap_pyfunction!(frame_dhash, m)?)?;
    m.add_function(wrap_pyfunction!(frame_dhash_distance, m)?)?;
    m.add_function(wrap_pyfunction!(sample_screen_luma, m)?)?;
    m.add_function(wrap_pyfunction!(diff_luma_tiles, m)?)?;
    m.add_function(wrap_pyfunction!(capture_raw_bgra, m)?)?;
    m.add_function(wrap_pyfunction!(capture_bgra_if_changed, m)?)?;
    m.add_function(wrap_pyfunction!(capture_raw_bgr, m)?)?;
    m.add_function(wrap_pyfunction!(capture_dirty_jpeg, m)?)?;
    m.add_function(wrap_pyfunction!(capture_stats, m)?)?;
    m.add_function(wrap_pyfunction!(encode_pcm16_wav_bytes, m)?)?;
    m.add_function(wrap_pyfunction!(audio_probe, m)?)?;
    m.add_function(wrap_pyfunction!(uia_probe_control, m)?)?;
    m.add_function(wrap_pyfunction!(uia_get_text, m)?)?;
    Ok(())
}
