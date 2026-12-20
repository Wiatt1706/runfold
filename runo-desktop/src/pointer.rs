//! A click-through visual companion. Never change the system cursor or inject
//! input. Only the small layered window moves, independent of WebView layout.

use std::ptr::{null, null_mut};
use std::sync::{mpsc, Mutex};
use std::time::{Duration, Instant};
use windows_sys::Win32::{
    Foundation::{HWND, POINT, SIZE},
    Graphics::Gdi::*,
    UI::WindowsAndMessaging::*,
};

type Point = [f64; 2];
const LEASE: Duration = Duration::from_secs(12);
const FRAME: Duration = Duration::from_millis(15);

#[derive(Clone, Copy)]
struct Update {
    active: bool,
    reduced: bool,
    origin: Point,
    target: Option<Point>,
    scale: f64,
}

#[derive(Default)]
pub struct Controller {
    sender: Mutex<Option<mpsc::Sender<Update>>>,
}

#[tauri::command]
pub fn pointer(
    window: tauri::WebviewWindow,
    controller: tauri::State<'_, Controller>,
    active: bool,
    origin: [i32; 2],
    reduced: bool,
    target: Option<[i32; 2]>,
) -> Result<(), String> {
    let mut sender = controller.sender.lock().map_err(|e| e.to_string())?;
    if !active && sender.is_none() {
        return Ok(());
    }
    let hwnd = window.hwnd().map_err(|e| e.to_string())?;
    let mut screen = POINT {
        x: origin[0],
        y: origin[1],
    };
    // SAFETY: Tauri owns this HWND. ClientToScreen writes one POINT.
    if unsafe { ClientToScreen(hwnd.0, &mut screen) } == 0 {
        return Err("Cannot locate Runo".into());
    }
    let update = Update {
        active,
        reduced,
        origin: [screen.x as f64, screen.y as f64],
        target: target.map(|[tx, ty]| [tx as f64, ty as f64]),
        scale: window
            .scale_factor()
            .map_err(|e| e.to_string())?
            .clamp(1., 4.),
    };
    if let Some(tx) = sender.as_ref() {
        if tx.send(update).is_ok() {
            return Ok(());
        }
    }
    let (tx, rx) = mpsc::channel::<Update>();
    std::thread::Builder::new()
        .name("runo-pointer".into())
        .spawn(move || {
            // No window, timer or cursor sampling between runs.
            while let Ok(update) = rx.recv() {
                if update.active {
                    follow(update, &rx);
                }
            }
        })
        .map_err(|e| e.to_string())?;
    tx.send(update).map_err(|e| e.to_string())?;
    *sender = Some(tx);
    Ok(())
}

// Raise the path less for a nearby cursor. Endpoints remain exact even on
// monitors to the left of the primary display.
fn flight(from: Point, to: Point, scale: f64, t: f64) -> Point {
    let p = t * t * (3. - 2. * t);
    let dx = to[0] - from[0];
    let dy = to[1] - from[1];
    let lift = (56. * scale).min(dx.hypot(dy) * 0.22);
    [
        from[0] + dx * p,
        from[1] + dy * p - lift * 4. * p * (1. - p),
    ]
}

fn follow(mut state: Update, rx: &mpsc::Receiver<Update>) {
    let Some(mut badge) = Badge::new(state.scale) else {
        return;
    };
    let mut start = Instant::now();
    let mut refreshed = start;
    let mut from = state.origin;
    loop {
        if refreshed.elapsed() >= LEASE || !badge.pump() {
            return;
        }
        let duration = if state.active { 0.44 } else { 0.34 };
        let t = if state.reduced {
            1.
        } else {
            (start.elapsed().as_secs_f64() / duration).min(1.)
        };
        let target = if state.active {
            if let Some(ghost_target) = state.target {
                ghost_target
            } else {
                let mut cursor = POINT::default();
                // SAFETY: writes only to our local POINT. A locked desktop may
                // deny access, in which case the badge must disappear.
                if unsafe { GetCursorPos(&mut cursor) } == 0 {
                    return;
                }
                // Offset the brand mark so the user's hotspot stays visible.
                [
                    cursor.x as f64 + 23. * state.scale,
                    cursor.y as f64 + 18. * state.scale,
                ]
            }
        } else if t == 1. {
            return;
        } else {
            state.origin
        };
        let position = flight(from, target, state.scale, t);
        if !badge.place(position) {
            return;
        }
        match rx.recv_timeout(FRAME) {
            Err(mpsc::RecvTimeoutError::Disconnected) => return,
            Err(mpsc::RecvTimeoutError::Timeout) => continue,
            Ok(next) => {
                refreshed = Instant::now();
                if next.active != state.active || next.target != state.target {
                    start = refreshed;
                    from = position;
                }
                if next.scale != state.scale {
                    let Some(new) = Badge::new(next.scale) else {
                        return;
                    };
                    badge = new;
                }
                state = next;
            }
        }
    }
}

struct Badge {
    hwnd: HWND,
    size: SIZE,
    last: Option<(i32, i32)>,
}

impl Badge {
    fn new(scale: f64) -> Option<Self> {
        let size = SIZE {
            cx: (48. * scale).round() as i32,
            cy: (56. * scale).round() as i32,
        };
        let pixels = raster(size);
        // SAFETY: use the built-in STATIC class. This worker creates, pumps
        // and destroys its own HWND. No hook, focus, owner or input capture.
        unsafe {
            let hwnd = CreateWindowExW(
                WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                windows_sys::w!("STATIC"),
                null(),
                WS_POPUP,
                0,
                0,
                size.cx,
                size.cy,
                null_mut(),
                null_mut(),
                null_mut(),
                null(),
            );
            if hwnd.is_null() {
                return None;
            }
            let badge = Self {
                hwnd,
                size,
                last: None,
            };
            // Best effort: keep this decoration out of OCR/image matching.
            SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE);
            if !crate::layered::upload(hwnd, size, &pixels) {
                return None;
            }
            Some(badge)
        }
    }

    fn pump(&self) -> bool {
        let mut msg = MSG::default();
        // SAFETY: only dispatch this worker's own messages.
        unsafe {
            while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
                if msg.message == WM_QUIT {
                    return false;
                }
                DispatchMessageW(&msg);
            }
            IsWindow(self.hwnd) != 0
        }
    }

    fn place(&mut self, [x, y]: Point) -> bool {
        let x = (x - self.size.cx as f64 / 2.).round() as i32;
        let y = (y - self.size.cy as f64 / 2.).round() as i32;
        if self.last == Some((x, y)) {
            return true;
        }
        self.last = Some((x, y));
        // SAFETY: don't activate, resize or redraw the uploaded bitmap.
        unsafe {
            SetWindowPos(
                self.hwnd,
                HWND_TOPMOST,
                x,
                y,
                0,
                0,
                SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            ) != 0
        }
    }
}

impl Drop for Badge {
    fn drop(&mut self) {
        // SAFETY: Badge exclusively owns this window on its creating thread.
        unsafe {
            DestroyWindow(self.hwnd);
        }
    }
}

// Runfold.svg, rotated -90° on a transparent 48×56 tile at 4×. Downsample
// premultiplied pixels once per DPI change, never in the movement loop.
fn raster(size: SIZE) -> Vec<u8> {
    let image = tauri::include_image!("icons/pointer.png");
    let (width, height) = (size.cx as usize, size.cy as usize);
    let mut bgra = Vec::with_capacity(width * height * 4);
    for y in 0..height {
        for x in 0..width {
            let mut sum = [0u32; 4];
            for j in 0..4 {
                let sy = (8 * y + 2 * j + 1) * image.height() as usize / (8 * height);
                for i in 0..4 {
                    let sx = (8 * x + 2 * i + 1) * image.width() as usize / (8 * width);
                    let index = (sy * image.width() as usize + sx) * 4;
                    let pixel = &image.rgba()[index..index + 4];
                    let alpha = pixel[3] as u32;
                    sum[0] += pixel[2] as u32 * alpha;
                    sum[1] += pixel[1] as u32 * alpha;
                    sum[2] += pixel[0] as u32 * alpha;
                    sum[3] += 255 * alpha;
                }
            }
            bgra.extend(sum.map(|n| ((n + 2040) / 4080) as u8));
        }
    }
    bgra
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hidden_layer_uploads_and_releases_its_window_without_focus() {
        let badge = Badge::new(1.25).expect("create transparent pointer surface");
        let hwnd = badge.hwnd;
        // SAFETY: the layer stays hidden and is owned by this test thread.
        unsafe {
            assert_eq!(IsWindowVisible(hwnd), 0);
            let required = WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT;
            assert_eq!(
                GetWindowLongW(hwnd, GWL_EXSTYLE) as u32 & required,
                required
            );
            drop(badge);
            assert_eq!(IsWindow(hwnd), 0);
        }
    }

    #[test]
    fn trajectory_can_reverse_from_an_interrupted_frame() {
        let home = [-1200., 700.];
        let target = [100., 350.];
        assert_eq!(flight(home, target, 1., 0.), home);
        assert_eq!(flight(home, target, 1., 1.), target);
        let mid = flight(home, target, 1., 0.5);
        assert_eq!(mid, [-550., 469.]);
        assert_eq!(flight(mid, home, 1., 0.), mid);
        assert_eq!(flight(mid, home, 1., 1.), home);
        assert_eq!(flight(home, home, 1., 0.5), home);
    }

    #[test]
    fn alpha_is_premultiplied_with_soft_edges_at_fractional_dpi() {
        for step in [4, 5, 6, 8, 12, 16] {
            let size = SIZE {
                cx: 12 * step,
                cy: 14 * step,
            };
            let bgra = raster(size);
            assert_eq!(bgra.len(), (size.cx * size.cy * 4) as usize);
            let (pixels, remainder) = bgra.as_chunks::<4>();
            assert!(remainder.is_empty());
            assert!(pixels.iter().all(|p| p[..3].iter().all(|c| *c <= p[3])));
            assert!(pixels.iter().any(|p| p[3] == 255));
            assert!(pixels.iter().any(|p| p[3] > 0 && p[3] < 255));
            assert_eq!(&bgra[..4], &[0; 4]);
        }
    }
}
