//! The WebView's input region clips CSS shadows. Keep the penumbra on an
//! independent, non-activating layered window immediately behind the dock.
use std::cell::RefCell;
use std::ptr::{null, null_mut};
use windows_sys::Win32::{
    Foundation::{HWND, POINT, SIZE},
    Graphics::Gdi::ClientToScreen,
    UI::{HiDpi::GetDpiForWindow, WindowsAndMessaging::*},
};

#[derive(Default)]
struct Shadow {
    hwnd: HWND,
    shape: [i32; 4],
}

thread_local! {
    static SHADOW: RefCell<Shadow> = RefCell::new(Shadow::default());
}

pub fn place(dock: HWND, [x, y, right, bottom, diameter]: [i32; 5]) {
    SHADOW.with_borrow_mut(|shadow| {
        // SAFETY: Only the main thread touches this STATIC window. It never
        // receives input and is destroyed with the owning UI thread.
        unsafe {
            let mut origin = POINT { x, y };
            if ClientToScreen(dock, &mut origin) == 0 || IsWindowVisible(dock) == 0 {
                return;
            }
            let dpi = GetDpiForWindow(dock).clamp(96, 384) as i32;
            let scale = dpi as f32 / 96.;
            let pad = (30. * scale).ceil() as i32;
            let w = right.saturating_sub(x);
            let h = bottom.saturating_sub(y);
            let size = SIZE {
                cx: w.saturating_add(pad * 2),
                cy: h.saturating_add(pad * 2),
            };
            if i64::from(size.cx) * i64::from(size.cy) > 16_000_000 {
                if !shadow.hwnd.is_null() {
                    ShowWindow(shadow.hwnd, SW_HIDE);
                }
                return;
            }
            if shadow.hwnd.is_null() {
                shadow.hwnd = CreateWindowExW(
                    WS_EX_LAYERED
                        | WS_EX_TRANSPARENT
                        | WS_EX_TOOLWINDOW
                        | WS_EX_NOACTIVATE
                        | WS_EX_TOPMOST,
                    windows_sys::w!("STATIC"),
                    null(),
                    WS_POPUP,
                    0,
                    0,
                    0,
                    0,
                    null_mut(),
                    null_mut(),
                    null_mut(),
                    null(),
                );
                if shadow.hwnd.is_null() {
                    return;
                }
            }
            let shape = [w, h, diameter, dpi];
            if shadow.shape != shape {
                let pixels = raster(size, pad, diameter.min(w).min(h), scale);
                if !crate::layered::upload(shadow.hwnd, size, &pixels) {
                    ShowWindow(shadow.hwnd, SW_HIDE);
                    return;
                }
                shadow.shape = shape;
            }
            SetWindowPos(
                shadow.hwnd,
                dock,
                origin.x.saturating_sub(pad),
                origin.y.saturating_sub(pad),
                0,
                0,
                SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            );
        }
    });
}

// Two soft falloffs sampled by distance to a rounded rectangle. Skip the
// opaque interior and reuse the uploaded image while moving without resizing.
fn raster(size: SIZE, pad: i32, diameter: i32, scale: f32) -> Vec<u8> {
    let w = size.cx as usize;
    let h = size.cy as usize;
    let mut pixels = vec![0; w * h * 4];
    let radius = diameter as f32 / 2.;
    let edge = pad as f32 + radius - 0.5;
    let depth = (size.cy as f32 / scale - 60.) / 240.;
    let blur = 6. + 5. * depth.min(1.);
    let offset = blur * 0.4;
    let gradient: Vec<_> = (0..=pad * 2)
        .map(|i| {
            let d = (i as f32 / (2. * scale) - 1.).max(0.);
            let alpha = (19. * (-0.5 * (d / blur).powi(2)).exp()
                + 12. * (-0.5 * (d / 3.).powi(2)).exp()) as u8;
            [alpha * 2 / 5, alpha / 4, alpha / 7, alpha]
        })
        .collect();
    for y in 0..h {
        let dy = (edge - y.min(h - y - 1) as f32).max(0.);
        let limit = if dy > 0. {
            w.div_ceil(2)
        } else {
            edge.ceil() as usize
        };
        let shift = offset * scale * (2. * y as f32 / h as f32 - 1.);
        for x in 0..limit {
            let dx = (edge - x as f32).max(0.);
            let distance = (dx * dx + dy * dy).sqrt() - radius;
            if distance < -3. * scale {
                continue;
            }
            let index = ((distance - shift).max(0.) * 2.) as usize;
            if let Some(color) = gradient.get(index) {
                for col in [x, w - 1 - x] {
                    let i = (y * w + col) * 4;
                    pixels[i..i + 4].copy_from_slice(color);
                }
            }
        }
    }
    pixels
}

#[test]
fn shadow_is_soft_symmetric_and_transparent_at_the_edges() {
    for scale in [1, 2] {
        let n = 108 * scale;
        let pixels = raster(SIZE { cx: n, cy: n }, 30 * scale, 48 * scale, scale as f32);
        let alpha = |x: i32, y: i32| pixels[((y * n + x) * 4 + 3) as usize];
        assert_eq!(alpha(0, n / 2), 0);
        assert_eq!(alpha(n / 2, n / 2), 0);
        assert_eq!(alpha(26 * scale, n / 2), alpha(n - 1 - 26 * scale, n / 2));
        assert!(alpha(n / 2, 84 * scale) > alpha(n / 2, 92 * scale));
        assert!(alpha(n / 2, 92 * scale) > alpha(n / 2, 16 * scale));
    }
}
