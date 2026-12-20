//! Shared top-down, premultiplied BGRA upload for click-through decorations.
use std::ptr::{null, null_mut};
use windows_sys::Win32::{
    Foundation::{HWND, POINT, SIZE},
    Graphics::Gdi::*,
    UI::WindowsAndMessaging::*,
};

pub fn upload(hwnd: HWND, size: SIZE, pixels: &[u8]) -> bool {
    let mut info = BITMAPINFO::default();
    info.bmiHeader.biSize = std::mem::size_of::<BITMAPINFOHEADER>() as u32;
    info.bmiHeader.biWidth = size.cx;
    info.bmiHeader.biHeight = -size.cy;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    info.bmiHeader.biCompression = BI_RGB;
    let blend = BLENDFUNCTION {
        BlendOp: AC_SRC_OVER as u8,
        BlendFlags: 0,
        SourceConstantAlpha: 255,
        AlphaFormat: AC_SRC_ALPHA as u8,
    };
    // SAFETY: the DIB is top-down BGRA, exactly four bytes per pixel.
    // UpdateLayeredWindow copies it. Restore the DC before deleting it.
    unsafe {
        let dc = CreateCompatibleDC(null_mut());
        if dc.is_null() {
            return false;
        }
        let mut bits = null_mut();
        let bitmap = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &mut bits, null_mut(), 0);
        if bitmap.is_null() {
            DeleteDC(dc);
            return false;
        }
        let old = SelectObject(dc, bitmap);
        let ok = !old.is_null()
            && !bits.is_null()
            && pixels.len() == (size.cx * size.cy * 4) as usize
            && {
                std::ptr::copy_nonoverlapping(pixels.as_ptr(), bits.cast(), pixels.len());
                UpdateLayeredWindow(
                    hwnd,
                    null_mut(),
                    null(),
                    &size,
                    dc,
                    &POINT::default(),
                    0,
                    &blend,
                    ULW_ALPHA,
                ) != 0
            };
        SelectObject(dc, old);
        DeleteObject(bitmap);
        DeleteDC(dc);
        ok
    }
}
