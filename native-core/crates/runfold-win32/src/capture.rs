//! DXGI/GDI screen capture, perceptual dHash frame-diff ring buffer, and pure-Rust JPEG encoding.

use base64::engine::general_purpose::STANDARD as BASE64;
use base64::Engine as _;
use blake2::digest::{Update, VariableOutput};
use blake2::Blake2sVar;
use image::codecs::jpeg::JpegEncoder;
use image::imageops::FilterType;
use image::{RgbImage, RgbaImage};
use serde::{Deserialize, Serialize};
use std::collections::VecDeque;
use std::sync::atomic::{AtomicU64, Ordering};

use crate::window::WindowRect;
use crate::{NativeError, Result};

#[derive(Debug, Clone, Copy, Default, Serialize, Deserialize)]
pub struct CaptureStats {
    pub dxgi_frames: u64,
    pub cache_hits: u64,
    pub gdi_fallbacks: u64,
    pub last_dhash: u64,
    pub frame_seq: u64,
}

static STAT_DXGI_FRAMES: AtomicU64 = AtomicU64::new(0);
static STAT_CACHE_HITS: AtomicU64 = AtomicU64::new(0);
static STAT_GDI_FALLBACKS: AtomicU64 = AtomicU64::new(0);
static STAT_LAST_DHASH: AtomicU64 = AtomicU64::new(0);
static STAT_FRAME_SEQ: AtomicU64 = AtomicU64::new(0);

/// Return cumulative screen-capture telemetry from the persistent DXGI session & GDI fallback.
pub fn capture_stats() -> CaptureStats {
    CaptureStats {
        dxgi_frames: STAT_DXGI_FRAMES.load(Ordering::Relaxed),
        cache_hits: STAT_CACHE_HITS.load(Ordering::Relaxed),
        gdi_fallbacks: STAT_GDI_FALLBACKS.load(Ordering::Relaxed),
        last_dhash: STAT_LAST_DHASH.load(Ordering::Relaxed),
        frame_seq: STAT_FRAME_SEQ.load(Ordering::Relaxed),
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CapturedFrame {
    pub data_url: String,
    pub orig_width: u32,
    pub orig_height: u32,
    pub scale: f64,
    pub offset_x: i32,
    pub offset_y: i32,
    pub dhash: u64,
    pub signature: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LumaSample {
    pub width: u32,
    pub height: u32,
    pub dhash: u64,
    pub std_dev: f32,
    pub luma: Vec<u8>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct LumaDiff {
    pub mean_abs_diff: f32,
    pub max_tile_abs_diff: f32,
}

/// Convert tightly-packed RGBA pixels into OpenCV-native 3-channel BGR bytes.
pub fn rgba_to_bgr(rgba: &[u8]) -> Vec<u8> {
    let px_count = rgba.len() / 4;
    let mut bgr = Vec::with_capacity(px_count * 3);
    for px in rgba.as_chunks::<4>().0 {
        bgr.push(px[2]);
        bgr.push(px[1]);
        bgr.push(px[0]);
    }
    bgr
}

/// Convert tightly-packed top-down Win32 BGRA pixels into 3-channel BGR bytes.
pub fn bgra_to_bgr(bgra: &[u8]) -> Vec<u8> {
    let px_count = bgra.len() / 4;
    let mut bgr = Vec::with_capacity(px_count * 3);
    for px in bgra.as_chunks::<4>().0 {
        bgr.push(px[0]);
        bgr.push(px[1]);
        bgr.push(px[2]);
    }
    bgr
}

/// Convert tightly-packed Win32 BGRA pixels in-place to RGBA (forcing opaque alpha=255).
pub fn bgra_to_rgba_in_place(bgra: &mut [u8]) {
    for px in bgra.as_chunks_mut::<4>().0 {
        px.swap(0, 2);
        px[3] = 255;
    }
}

fn compute_dhash_layout(buf: &[u8], width: u32, height: u32, bgra_order: bool) -> u64 {
    if width < 9 || height < 8 || buf.len() < (width as usize) * (height as usize) * 4 {
        return 0;
    }
    let mut grid = [0u16; 9 * 8];
    for gy in 0..8u32 {
        let sy = (gy * height) / 8;
        for gx in 0..9u32 {
            let sx = (gx * width) / 9;
            let idx = ((sy * width + sx) as usize) * 4;
            let (r, g, b) = if bgra_order {
                (buf[idx + 2] as u16, buf[idx + 1] as u16, buf[idx] as u16)
            } else {
                (buf[idx] as u16, buf[idx + 1] as u16, buf[idx + 2] as u16)
            };
            grid[(gy * 9 + gx) as usize] = (r * 30 + g * 59 + b * 11) / 100;
        }
    }
    let mut hash: u64 = 0;
    for gy in 0..8usize {
        for gx in 0..8usize {
            if grid[gy * 9 + gx] > grid[gy * 9 + gx + 1] {
                hash |= 1u64 << (gy * 8 + gx);
            }
        }
    }
    hash
}

fn downsample_layout_to_luma(
    buf: &[u8],
    src_w: u32,
    src_h: u32,
    dst_w: u32,
    dst_h: u32,
    bgra_order: bool,
) -> Result<LumaSample> {
    if src_w == 0 || src_h == 0 || dst_w == 0 || dst_h == 0 {
        return Err(NativeError::Image("Invalid frame dimensions".into()));
    }
    let needed = (src_w as usize)
        .checked_mul(src_h as usize)
        .and_then(|n| n.checked_mul(4))
        .ok_or_else(|| NativeError::Image("Frame dimension overflow".into()))?;
    if buf.len() < needed {
        return Err(NativeError::Image(
            "Frame buffer smaller than declared dimensions".into(),
        ));
    }

    let dhash = compute_dhash_layout(buf, src_w, src_h, bgra_order);
    let total = (dst_w as usize) * (dst_h as usize);
    let mut luma = Vec::with_capacity(total);
    let mut sum: f64 = 0.0;
    let mut sum_sq: f64 = 0.0;

    for y in 0..dst_h {
        let sy = ((y as u64 * src_h as u64) / dst_h as u64) as usize;
        let row_base = sy * (src_w as usize);
        for x in 0..dst_w {
            let sx = ((x as u64 * src_w as u64) / dst_w as u64) as usize;
            let idx = (row_base + sx) * 4;
            let (r, g, b) = if bgra_order {
                (buf[idx + 2] as u32, buf[idx + 1] as u32, buf[idx] as u32)
            } else {
                (buf[idx] as u32, buf[idx + 1] as u32, buf[idx + 2] as u32)
            };
            let y_val = ((77 * r + 150 * g + 29 * b) >> 8) as u8;
            luma.push(y_val);
            let yf = y_val as f64;
            sum += yf;
            sum_sq += yf * yf;
        }
    }

    let n = total as f64;
    let mean = sum / n;
    let variance = (sum_sq / n - mean * mean).max(0.0);
    Ok(LumaSample {
        width: dst_w,
        height: dst_h,
        dhash,
        std_dev: variance.sqrt() as f32,
        luma,
    })
}

/// Downsample an RGBA frame into a compact BT.601 grayscale grid for sub-millisecond screen stability checks.
pub fn downsample_rgba_to_luma(
    rgba: &[u8],
    src_w: u32,
    src_h: u32,
    dst_w: u32,
    dst_h: u32,
) -> Result<LumaSample> {
    downsample_layout_to_luma(rgba, src_w, src_h, dst_w, dst_h, false)
}

/// Downsample a native Win32 BGRA frame directly into BT.601 luma with zero channel swap.
pub fn downsample_bgra_to_luma(
    bgra: &[u8],
    src_w: u32,
    src_h: u32,
    dst_w: u32,
    dst_h: u32,
) -> Result<LumaSample> {
    downsample_layout_to_luma(bgra, src_w, src_h, dst_w, dst_h, true)
}

/// Compute global mean absolute diff and worst tile diff between two equal-sized luma frames.
pub fn diff_luma_tiles(
    prev: &[u8],
    cur: &[u8],
    w: u32,
    h: u32,
    tile_cols: u32,
    tile_rows: u32,
) -> LumaDiff {
    let total = (w as usize).saturating_mul(h as usize);
    if total == 0 || prev.len() < total || cur.len() < total {
        return LumaDiff {
            mean_abs_diff: 255.0,
            max_tile_abs_diff: 255.0,
        };
    }
    let cols = tile_cols.max(1);
    let rows = tile_rows.max(1);
    let bucket_count = (cols as usize) * (rows as usize);
    let mut tile_sum = vec![0u64; bucket_count];
    let mut tile_cnt = vec![0u64; bucket_count];
    let mut total_sum: u64 = 0;

    for y in 0..h {
        let tr = ((y as u64 * rows as u64) / h as u64) as usize;
        let row_off = (y as usize) * (w as usize);
        for x in 0..w {
            let tc = ((x as u64 * cols as u64) / w as u64) as usize;
            let idx = row_off + (x as usize);
            let diff = prev[idx].abs_diff(cur[idx]) as u64;
            total_sum += diff;
            let b = tr * (cols as usize) + tc;
            tile_sum[b] += diff;
            tile_cnt[b] += 1;
        }
    }

    let mean_abs_diff = (total_sum as f32) / (total as f32);
    let mut max_tile_abs_diff: f32 = 0.0;
    for i in 0..bucket_count {
        if tile_cnt[i] > 0 {
            let tile_mean = (tile_sum[i] as f32) / (tile_cnt[i] as f32);
            if tile_mean > max_tile_abs_diff {
                max_tile_abs_diff = tile_mean;
            }
        }
    }
    LumaDiff {
        mean_abs_diff,
        max_tile_abs_diff,
    }
}

/// Compute a 64-bit difference hash (dHash) over an RGBA buffer for sub-millisecond frame diffing.
pub fn compute_dhash(rgba: &[u8], width: u32, height: u32) -> u64 {
    if width < 9 || height < 8 || rgba.len() < (width as usize) * (height as usize) * 4 {
        return 0;
    }
    let mut grid = [0u16; 9 * 8];
    for gy in 0..8u32 {
        let sy = (gy * height) / 8;
        for gx in 0..9u32 {
            let sx = (gx * width) / 9;
            let idx = ((sy * width + sx) as usize) * 4;
            let r = rgba[idx] as u16;
            let g = rgba[idx + 1] as u16;
            let b = rgba[idx + 2] as u16;
            grid[(gy * 9 + gx) as usize] = (r * 30 + g * 59 + b * 11) / 100;
        }
    }
    let mut hash: u64 = 0;
    for gy in 0..8usize {
        for gx in 0..8usize {
            let left = grid[gy * 9 + gx];
            let right = grid[gy * 9 + gx + 1];
            if left > right {
                hash |= 1u64 << (gy * 8 + gx);
            }
        }
    }
    hash
}

pub fn hamming_distance(a: u64, b: u64) -> u32 {
    (a ^ b).count_ones()
}

pub struct FrameRingBuffer {
    capacity: usize,
    hashes: VecDeque<u64>,
}

impl FrameRingBuffer {
    pub fn new(capacity: usize) -> Self {
        let cap = capacity.max(1);
        Self {
            capacity: cap,
            hashes: VecDeque::with_capacity(cap),
        }
    }

    pub fn push_hash(&mut self, hash: u64) -> u32 {
        let diff = self
            .hashes
            .back()
            .map(|&prev| hamming_distance(prev, hash))
            .unwrap_or(64);
        if self.hashes.len() >= self.capacity {
            self.hashes.pop_front();
        }
        self.hashes.push_back(hash);
        diff
    }

    pub fn len(&self) -> usize {
        self.hashes.len()
    }

    pub fn is_empty(&self) -> bool {
        self.hashes.is_empty()
    }
}

pub fn blake2s_16_hex(bytes: &[u8]) -> String {
    let mut hasher = Blake2sVar::new(16).expect("valid 16-byte blake2s output");
    hasher.update(bytes);
    let mut out = [0u8; 16];
    hasher
        .finalize_variable(&mut out)
        .expect("exact digest size");
    let mut hex = String::with_capacity(32);
    for b in out {
        use std::fmt::Write;
        let _ = write!(&mut hex, "{b:02x}");
    }
    hex
}

pub fn encode_rgba_to_jpeg_data_url(
    rgba: Vec<u8>,
    orig_w: u32,
    orig_h: u32,
    offset_x: i32,
    offset_y: i32,
    max_width: u32,
    quality: u8,
) -> Result<CapturedFrame> {
    let dhash = compute_dhash(&rgba, orig_w, orig_h);
    let img = RgbaImage::from_raw(orig_w, orig_h, rgba)
        .ok_or_else(|| NativeError::Image("Invalid RGBA buffer dimensions".into()))?;
    let mut rgb = RgbImage::new(orig_w, orig_h);
    for (x, y, px) in img.enumerate_pixels() {
        rgb.put_pixel(x, y, image::Rgb([px[0], px[1], px[2]]));
    }

    let (scaled_rgb, scale) = if max_width > 0 && orig_w > max_width {
        let ratio = (max_width as f64) / (orig_w as f64);
        let target_h = ((orig_h as f64) * ratio).round().max(1.0) as u32;
        let resized = image::imageops::resize(&rgb, max_width, target_h, FilterType::Triangle);
        (resized, ratio)
    } else {
        (rgb, 1.0)
    };

    let mut jpeg_buf = Vec::with_capacity(64 * 1024);
    let mut encoder = JpegEncoder::new_with_quality(&mut jpeg_buf, quality.clamp(30, 95));
    encoder
        .encode(
            scaled_rgb.as_raw(),
            scaled_rgb.width(),
            scaled_rgb.height(),
            image::ExtendedColorType::Rgb8,
        )
        .map_err(|e| NativeError::Image(e.to_string()))?;

    let data_url = format!("data:image/jpeg;base64,{}", BASE64.encode(&jpeg_buf));
    let signature = blake2s_16_hex(data_url.as_bytes());
    Ok(CapturedFrame {
        data_url,
        orig_width: orig_w,
        orig_height: orig_h,
        scale,
        offset_x,
        offset_y,
        dhash,
        signature,
    })
}

#[cfg(windows)]
mod imp {
    use super::*;
    use std::sync::{mpsc, Mutex, OnceLock};
    use std::thread;
    use windows::core::Interface;
    use windows::Win32::Foundation::{BOOL, HWND};
    use windows::Win32::Graphics::Direct3D::D3D_DRIVER_TYPE_UNKNOWN;
    use windows::Win32::Graphics::Direct3D11::{
        D3D11CreateDevice, ID3D11Device, ID3D11DeviceContext, ID3D11Texture2D,
        D3D11_CPU_ACCESS_READ, D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_MAPPED_SUBRESOURCE,
        D3D11_MAP_READ, D3D11_SDK_VERSION, D3D11_TEXTURE2D_DESC, D3D11_USAGE_STAGING,
    };
    use windows::Win32::Graphics::Dxgi::Common::DXGI_FORMAT_B8G8R8A8_UNORM;
    use windows::Win32::Graphics::Dxgi::{
        CreateDXGIFactory1, IDXGIFactory1, IDXGIOutput1, IDXGIOutputDuplication, IDXGIResource,
        DXGI_OUTDUPL_FRAME_INFO,
    };
    use windows::Win32::Graphics::Gdi::{
        BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC,
        GetDIBits, ReleaseDC, SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS,
        HDC, SRCCOPY,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        GetSystemMetrics, IsWindow, SM_CXSCREEN, SM_CXVIRTUALSCREEN, SM_CYSCREEN,
        SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN,
    };

    #[link(name = "user32")]
    extern "system" {
        fn PrintWindow(hwnd: HWND, hdc_blt: HDC, n_flags: u32) -> BOOL;
    }

    const PW_RENDERFULLCONTENT: u32 = 0x0000_0002;

    const DXGI_WAIT_TIMEOUT_HRESULT: i32 = 0x887A_0027_u32 as i32;

    struct DxgiSession {
        dev: ID3D11Device,
        ctx: ID3D11DeviceContext,
        dupl: IDXGIOutputDuplication,
        staging: Option<(ID3D11Texture2D, u32, u32)>,
        cached_bgra: Vec<u8>,
        cached_w: u32,
        cached_h: u32,
        cached_seq: u64,
    }

    impl DxgiSession {
        fn init() -> Result<Self> {
            // SAFETY: Creating persistent D3D11 device + DXGI OutputDuplication on dedicated capture thread.
            // Must use D3D_DRIVER_TYPE_UNKNOWN whenever a non-NULL IDXGIAdapter is supplied.
            unsafe {
                let factory: IDXGIFactory1 = CreateDXGIFactory1()
                    .map_err(|e| NativeError::Win32(format!("CreateDXGIFactory1 failed: {e}")))?;
                let mut last_err = NativeError::Win32("No DXGI desktop output found".into());
                for adapter_idx in 0..4 {
                    let Ok(adapter) = factory.EnumAdapters1(adapter_idx) else {
                        break;
                    };
                    let mut device: Option<ID3D11Device> = None;
                    let mut context: Option<ID3D11DeviceContext> = None;
                    if let Err(e) = D3D11CreateDevice(
                        &adapter,
                        D3D_DRIVER_TYPE_UNKNOWN,
                        None,
                        D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                        None,
                        D3D11_SDK_VERSION,
                        Some(&mut device),
                        None,
                        Some(&mut context),
                    ) {
                        last_err = NativeError::Win32(format!("D3D11CreateDevice failed: {e}"));
                        continue;
                    }
                    let (Some(dev), Some(ctx)) = (device, context) else {
                        continue;
                    };
                    for out_idx in 0..4 {
                        let Ok(output) = adapter.EnumOutputs(out_idx) else {
                            break;
                        };
                        let Ok(output1) = output.cast::<IDXGIOutput1>() else {
                            continue;
                        };
                        match output1.DuplicateOutput(&dev) {
                            Ok(dupl) => {
                                return Ok(Self {
                                    dev,
                                    ctx,
                                    dupl,
                                    staging: None,
                                    cached_bgra: Vec::new(),
                                    cached_w: 0,
                                    cached_h: 0,
                                    cached_seq: 0,
                                });
                            }
                            Err(e) => {
                                last_err =
                                    NativeError::Win32(format!("DuplicateOutput failed: {e}"));
                            }
                        }
                    }
                }
                Err(last_err)
            }
        }

        fn ensure_staging(&mut self, desc: &D3D11_TEXTURE2D_DESC) -> Result<ID3D11Texture2D> {
            if let Some((ref tex, sw, sh)) = self.staging {
                if sw == desc.Width && sh == desc.Height {
                    return Ok(tex.clone());
                }
            }
            let mut staging_desc = *desc;
            staging_desc.Usage = D3D11_USAGE_STAGING;
            staging_desc.BindFlags = 0;
            staging_desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ.0 as u32;
            staging_desc.MiscFlags = 0;
            staging_desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;

            let mut staging: Option<ID3D11Texture2D> = None;
            // SAFETY: Creating CPU-readable staging texture owned by persistent DxgiSession.
            unsafe {
                self.dev
                    .CreateTexture2D(&staging_desc, None, Some(&mut staging))
                    .map_err(|e| NativeError::Win32(format!("CreateTexture2D failed: {e}")))?;
            }
            let tex = staging.ok_or_else(|| NativeError::Win32("Missing staging tex".into()))?;
            self.staging = Some((tex.clone(), desc.Width, desc.Height));
            Ok(tex)
        }

        fn acquire_if_changed(
            &mut self,
            fallback_w: i32,
            fallback_h: i32,
            last_seq: Option<u64>,
        ) -> Result<(bool, u64, Vec<u8>, u32, u32)> {
            // SAFETY: Polling persistent DXGI output duplication surface and mapping staging texture.
            unsafe {
                let mut frame_info = DXGI_OUTDUPL_FRAME_INFO::default();
                let mut resource: Option<IDXGIResource> = None;
                let timeout_ms = if self.cached_bgra.is_empty() { 16 } else { 0 };
                match self
                    .dupl
                    .AcquireNextFrame(timeout_ms, &mut frame_info, &mut resource)
                {
                    Ok(()) => {
                        let tex: ID3D11Texture2D = resource
                            .ok_or_else(|| {
                                NativeError::Win32("Missing DXGI frame resource".into())
                            })?
                            .cast()
                            .map_err(|e| {
                                let _ = self.dupl.ReleaseFrame();
                                NativeError::Win32(format!("Texture2D cast failed: {e}"))
                            })?;

                        let mut desc = D3D11_TEXTURE2D_DESC::default();
                        tex.GetDesc(&mut desc);
                        let staging_tex = match self.ensure_staging(&desc) {
                            Ok(t) => t,
                            Err(e) => {
                                let _ = self.dupl.ReleaseFrame();
                                return Err(e);
                            }
                        };
                        self.ctx.CopyResource(&staging_tex, &tex);

                        let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
                        if let Err(e) =
                            self.ctx
                                .Map(&staging_tex, 0, D3D11_MAP_READ, 0, Some(&mut mapped))
                        {
                            let _ = self.dupl.ReleaseFrame();
                            return Err(NativeError::Win32(format!(
                                "Map staging texture failed: {e}"
                            )));
                        }

                        let w = desc.Width;
                        let h = desc.Height;
                        let pitch = mapped.RowPitch as usize;
                        let row_bytes = (w as usize) * 4;
                        let src = std::slice::from_raw_parts(
                            mapped.pData as *const u8,
                            pitch * (h as usize),
                        );
                        let mut bgra = vec![0u8; row_bytes * (h as usize)];
                        for row in 0..(h as usize) {
                            let s_row = &src[row * pitch..row * pitch + row_bytes];
                            let d_row = &mut bgra[row * row_bytes..(row + 1) * row_bytes];
                            d_row.copy_from_slice(s_row);
                        }
                        self.ctx.Unmap(&staging_tex, 0);
                        let _ = self.dupl.ReleaseFrame();

                        let seq = STAT_FRAME_SEQ.fetch_add(1, Ordering::Relaxed) + 1;
                        STAT_DXGI_FRAMES.fetch_add(1, Ordering::Relaxed);
                        self.cached_bgra = bgra.clone();
                        self.cached_w = w;
                        self.cached_h = h;
                        self.cached_seq = seq;
                        Ok((true, seq, bgra, w, h))
                    }
                    Err(e) if e.code().0 == DXGI_WAIT_TIMEOUT_HRESULT => {
                        if !self.cached_bgra.is_empty() {
                            STAT_CACHE_HITS.fetch_add(1, Ordering::Relaxed);
                            if last_seq == Some(self.cached_seq) {
                                return Ok((
                                    false,
                                    self.cached_seq,
                                    Vec::new(),
                                    self.cached_w,
                                    self.cached_h,
                                ));
                            }
                            return Ok((
                                true,
                                self.cached_seq,
                                self.cached_bgra.clone(),
                                self.cached_w,
                                self.cached_h,
                            ));
                        }
                        // Desktop was completely static right when OutputDuplication started;
                        // seed the initial baseline frame once via GDI BitBlt.
                        let (bgra, w, h) = capture_gdi_bgra(0, 0, fallback_w, fallback_h)?;
                        STAT_GDI_FALLBACKS.fetch_add(1, Ordering::Relaxed);
                        let seq = STAT_FRAME_SEQ.fetch_add(1, Ordering::Relaxed) + 1;
                        self.cached_bgra = bgra.clone();
                        self.cached_w = w;
                        self.cached_h = h;
                        self.cached_seq = seq;
                        Ok((true, seq, bgra, w, h))
                    }
                    Err(e) => Err(NativeError::Win32(format!("AcquireNextFrame failed: {e}"))),
                }
            }
        }
    }

    type DxgiReplyTx = mpsc::SyncSender<Result<(bool, u64, Vec<u8>, u32, u32)>>;
    type DxgiReq = (i32, i32, Option<u64>, DxgiReplyTx);
    static DXGI_WORKER: OnceLock<Mutex<mpsc::Sender<DxgiReq>>> = OnceLock::new();

    fn dxgi_worker_tx() -> &'static Mutex<mpsc::Sender<DxgiReq>> {
        DXGI_WORKER.get_or_init(|| {
            let (req_tx, req_rx) = mpsc::channel::<DxgiReq>();
            let _ = thread::Builder::new()
                .name("RunfoldDxgiCapture".into())
                .spawn(move || {
                    let mut session: Option<DxgiSession> = None;
                    while let Ok((fw, fh, last_seq, reply)) = req_rx.recv() {
                        if session.is_none() {
                            session = DxgiSession::init().ok();
                        }
                        let res = match session.as_mut() {
                            Some(s) => match s.acquire_if_changed(fw, fh, last_seq) {
                                Ok(frame) => Ok(frame),
                                Err(_) => {
                                    // Access lost or mode change: recycle session and fall back once to GDI.
                                    session = None;
                                    STAT_GDI_FALLBACKS.fetch_add(1, Ordering::Relaxed);
                                    capture_gdi_bgra(0, 0, fw, fh).map(|(bgra, w, h)| {
                                        let seq =
                                            STAT_FRAME_SEQ.fetch_add(1, Ordering::Relaxed) + 1;
                                        (true, seq, bgra, w, h)
                                    })
                                }
                            },
                            None => {
                                STAT_GDI_FALLBACKS.fetch_add(1, Ordering::Relaxed);
                                capture_gdi_bgra(0, 0, fw, fh).map(|(bgra, w, h)| {
                                    let seq = STAT_FRAME_SEQ.fetch_add(1, Ordering::Relaxed) + 1;
                                    (true, seq, bgra, w, h)
                                })
                            }
                        };
                        let _ = reply.send(res);
                    }
                });
            Mutex::new(req_tx)
        })
    }

    fn capture_dxgi_primary(
        fallback_w: i32,
        fallback_h: i32,
        last_seq: Option<u64>,
    ) -> Result<(bool, u64, Vec<u8>, u32, u32)> {
        let (reply_tx, reply_rx) = mpsc::sync_channel(1);
        {
            let guard = dxgi_worker_tx()
                .lock()
                .map_err(|_| NativeError::Win32("DXGI capture worker lock poisoned".into()))?;
            guard
                .send((fallback_w, fallback_h, last_seq, reply_tx))
                .map_err(|_| NativeError::Win32("DXGI capture worker disconnected".into()))?;
        }
        reply_rx
            .recv()
            .map_err(|_| NativeError::Win32("DXGI capture worker returned no frame".into()))?
    }

    fn capture_gdi_bgra(ox: i32, oy: i32, w: i32, h: i32) -> Result<(Vec<u8>, u32, u32)> {
        if w <= 0 || h <= 0 {
            return Err(NativeError::Win32("Invalid capture dimensions".into()));
        }
        // SAFETY: Capturing screen rectangle via GDI BitBlt and cleaning up DC/Bitmap handles before returning.
        unsafe {
            let screen_dc = GetDC(None);
            if screen_dc.is_invalid() {
                return Err(NativeError::Win32("GetDC failed".into()));
            }
            let mem_dc = CreateCompatibleDC(screen_dc);
            if mem_dc.is_invalid() {
                let _ = ReleaseDC(None, screen_dc);
                return Err(NativeError::Win32("CreateCompatibleDC failed".into()));
            }
            let bmp = CreateCompatibleBitmap(screen_dc, w, h);
            if bmp.is_invalid() {
                let _ = DeleteDC(mem_dc);
                let _ = ReleaseDC(None, screen_dc);
                return Err(NativeError::Win32("CreateCompatibleBitmap failed".into()));
            }
            let old = SelectObject(mem_dc, bmp);
            let blt_ok = BitBlt(mem_dc, 0, 0, w, h, screen_dc, ox, oy, SRCCOPY);
            let mut bi = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: w,
                    biHeight: -h, // top-down DIB
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut bgra = vec![0u8; (w as usize) * (h as usize) * 4];
            let lines = GetDIBits(
                mem_dc,
                bmp,
                0,
                h as u32,
                Some(bgra.as_mut_ptr().cast()),
                &mut bi,
                DIB_RGB_COLORS,
            );
            let _ = SelectObject(mem_dc, old);
            let _ = DeleteObject(bmp);
            let _ = DeleteDC(mem_dc);
            let _ = ReleaseDC(None, screen_dc);
            if blt_ok.is_err() || lines == 0 {
                return Err(NativeError::Win32("GDI BitBlt/GetDIBits failed".into()));
            }
            for px in bgra.as_chunks_mut::<4>().0 {
                px[3] = 255;
            }
            Ok((bgra, w as u32, h as u32))
        }
    }

    fn primary_or_virtual_bounds() -> (i32, i32, i32, i32, bool) {
        // SAFETY: Querying Win32 primary and virtual display bounds.
        unsafe {
            let vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
            let vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
            let vw = GetSystemMetrics(SM_CXVIRTUALSCREEN);
            let vh = GetSystemMetrics(SM_CYVIRTUALSCREEN);
            let pw = GetSystemMetrics(SM_CXSCREEN).max(1);
            let ph = GetSystemMetrics(SM_CYSCREEN).max(1);
            if vw > 0 && vh > 0 && vx == 0 && vy == 0 && (vw != pw || vh != ph) {
                (0, 0, vw, vh, false)
            } else {
                (0, 0, pw, ph, true)
            }
        }
    }

    /// Capture primary desktop raw BGRA bytes only when the DXGI frame sequence advanced since `last_seq`.
    pub fn capture_primary_bgra_if_changed(
        last_seq: Option<u64>,
    ) -> Result<(bool, u64, Vec<u8>, u32, u32)> {
        let (ox, oy, w, h, single_primary) = primary_or_virtual_bounds();
        if ox == 0 && oy == 0 && single_primary {
            capture_dxgi_primary(w, h, last_seq).or_else(|_| {
                STAT_GDI_FALLBACKS.fetch_add(1, Ordering::Relaxed);
                capture_gdi_bgra(ox, oy, w, h).map(|(bgra, rw, rh)| {
                    let seq = STAT_FRAME_SEQ.fetch_add(1, Ordering::Relaxed) + 1;
                    (true, seq, bgra, rw, rh)
                })
            })
        } else {
            STAT_GDI_FALLBACKS.fetch_add(1, Ordering::Relaxed);
            let (bgra, rw, rh) = capture_gdi_bgra(ox, oy, w, h)?;
            let seq = STAT_FRAME_SEQ.fetch_add(1, Ordering::Relaxed) + 1;
            Ok((true, seq, bgra, rw, rh))
        }
    }

    /// Capture raw native top-down BGRA bytes via persistent DXGI (zero channel swap) or GDI fallback.
    pub fn capture_region_bgra(
        region: Option<WindowRect>,
    ) -> Result<(Vec<u8>, u32, u32, i32, i32)> {
        let (ox, oy, w, h, single_primary) = match region {
            Some(r) if r.width > 0 && r.height > 0 => (r.left, r.top, r.width, r.height, false),
            _ => primary_or_virtual_bounds(),
        };

        let (bgra, rw, rh) = if region.is_none() && ox == 0 && oy == 0 && single_primary {
            let (_, _, bgra, rw, rh) = capture_dxgi_primary(w, h, None).or_else(|_| {
                STAT_GDI_FALLBACKS.fetch_add(1, Ordering::Relaxed);
                capture_gdi_bgra(ox, oy, w, h).map(|(b, cw, ch)| (true, 0, b, cw, ch))
            })?;
            (bgra, rw, rh)
        } else {
            STAT_GDI_FALLBACKS.fetch_add(1, Ordering::Relaxed);
            capture_gdi_bgra(ox, oy, w, h)?
        };
        Ok((bgra, rw, rh, ox, oy))
    }

    pub fn capture_screen_region(
        region: Option<WindowRect>,
        max_width: u32,
        quality: u8,
    ) -> Result<CapturedFrame> {
        let (mut rgba, rw, rh, ox, oy) = capture_region_bgra(region)?;
        bgra_to_rgba_in_place(&mut rgba);
        encode_rgba_to_jpeg_data_url(rgba, rw, rh, ox, oy, max_width, quality)
    }

    /// Zero-focus per-window surface capture via `PrintWindow(PW_RENDERFULLCONTENT)`.
    /// Captures background or partially overlapped target windows without activating them,
    /// falling back to screen-region capture if the target window rejects `PrintWindow` (e.g. blank surface).
    pub fn capture_window_surface(
        hwnd_val: isize,
        rect: WindowRect,
        max_width: u32,
        quality: u8,
    ) -> Result<CapturedFrame> {
        let w = rect.width;
        let h = rect.height;
        if hwnd_val == 0 || w <= 0 || h <= 0 {
            return capture_screen_region(Some(rect), max_width, quality);
        }
        let hwnd = HWND(hwnd_val as *mut _);
        // SAFETY: `IsWindow` checks validity; GDI DC & bitmap handles are deterministically released before returning.
        unsafe {
            if !IsWindow(hwnd).as_bool() {
                return capture_screen_region(Some(rect), max_width, quality);
            }
            let screen_dc = GetDC(None);
            if screen_dc.is_invalid() {
                return capture_screen_region(Some(rect), max_width, quality);
            }
            let mem_dc = CreateCompatibleDC(screen_dc);
            if mem_dc.is_invalid() {
                let _ = ReleaseDC(None, screen_dc);
                return capture_screen_region(Some(rect), max_width, quality);
            }
            let bmp = CreateCompatibleBitmap(screen_dc, w, h);
            if bmp.is_invalid() {
                let _ = DeleteDC(mem_dc);
                let _ = ReleaseDC(None, screen_dc);
                return capture_screen_region(Some(rect), max_width, quality);
            }
            let old = SelectObject(mem_dc, bmp);
            let mut printed = PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT).as_bool();
            if !printed {
                printed = PrintWindow(hwnd, mem_dc, 0).as_bool();
            }
            let mut bi = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: w,
                    biHeight: -h,
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut bgra = vec![0u8; (w as usize) * (h as usize) * 4];
            let lines = if printed {
                GetDIBits(
                    mem_dc,
                    bmp,
                    0,
                    h as u32,
                    Some(bgra.as_mut_ptr().cast()),
                    &mut bi,
                    DIB_RGB_COLORS,
                )
            } else {
                0
            };
            let _ = SelectObject(mem_dc, old);
            let _ = DeleteObject(bmp);
            let _ = DeleteDC(mem_dc);
            let _ = ReleaseDC(None, screen_dc);

            // Guard against GPU apps that return `TRUE` from PrintWindow with an all-zero buffer.
            let non_black = lines > 0
                && bgra
                    .as_chunks::<64>()
                    .0
                    .iter()
                    .any(|chunk| chunk.iter().any(|&b| b > 4));
            if !non_black {
                return capture_screen_region(Some(rect), max_width, quality);
            }
            bgra_to_rgba_in_place(&mut bgra);
            encode_rgba_to_jpeg_data_url(
                bgra, w as u32, h as u32, rect.left, rect.top, max_width, quality,
            )
        }
    }

    /// Capture raw 3-channel BGR bytes for direct zero-GDI-overhead OpenCV / NumPy integration.
    pub fn capture_region_bgr(region: Option<WindowRect>) -> Result<(Vec<u8>, u32, u32, i32, i32)> {
        let (bgra, rw, rh, ox, oy) = capture_region_bgra(region)?;
        Ok((bgra_to_bgr(&bgra), rw, rh, ox, oy))
    }

    /// Capture the primary/virtual screen via persistent DXGI (with GDI fallback) and downsample to luma.
    pub fn sample_screen_luma(dst_w: u32, dst_h: u32) -> Result<LumaSample> {
        let (bgra, rw, rh, _ox, _oy) = capture_region_bgra(None)?;
        downsample_bgra_to_luma(&bgra, rw, rh, dst_w, dst_h)
    }

    /// Capture only if perceptual dHash moved at least `min_hamming` bits from `last_dhash`.
    /// Unchanged desktop frames exit before paying any RGBA conversion or JPEG encoding cost.
    pub fn capture_dirty_screen(
        last_dhash: Option<u64>,
        min_hamming: u32,
        max_width: u32,
        quality: u8,
    ) -> Result<(bool, u64, Option<CapturedFrame>)> {
        let (bgra, rw, rh, ox, oy) = capture_region_bgra(None)?;
        maybe_encode_dirty_bgra(
            bgra,
            rw,
            rh,
            ox,
            oy,
            last_dhash,
            min_hamming,
            max_width,
            quality,
        )
    }
}

#[cfg(not(windows))]
mod imp {
    use super::*;

    pub fn capture_screen_region(
        _region: Option<WindowRect>,
        _max_width: u32,
        _quality: u8,
    ) -> Result<CapturedFrame> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn capture_window_surface(
        _hwnd_val: isize,
        _rect: WindowRect,
        _max_width: u32,
        _quality: u8,
    ) -> Result<CapturedFrame> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn capture_region_bgra(
        _region: Option<WindowRect>,
    ) -> Result<(Vec<u8>, u32, u32, i32, i32)> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn capture_primary_bgra_if_changed(
        _last_seq: Option<u64>,
    ) -> Result<(bool, u64, Vec<u8>, u32, u32)> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn capture_region_bgr(
        _region: Option<WindowRect>,
    ) -> Result<(Vec<u8>, u32, u32, i32, i32)> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn sample_screen_luma(_dst_w: u32, _dst_h: u32) -> Result<LumaSample> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }

    pub fn capture_dirty_screen(
        _last_dhash: Option<u64>,
        _min_hamming: u32,
        _max_width: u32,
        _quality: u8,
    ) -> Result<(bool, u64, Option<CapturedFrame>)> {
        Err(NativeError::Win32("Not running on Windows".into()))
    }
}

#[allow(clippy::too_many_arguments)]
pub fn maybe_encode_dirty_bgra(
    mut bgra: Vec<u8>,
    w: u32,
    h: u32,
    ox: i32,
    oy: i32,
    last_dhash: Option<u64>,
    min_hamming: u32,
    max_width: u32,
    quality: u8,
) -> Result<(bool, u64, Option<CapturedFrame>)> {
    let cur_dhash = compute_dhash_layout(&bgra, w, h, true);
    let unchanged =
        last_dhash.is_some_and(|prev| hamming_distance(prev, cur_dhash) < min_hamming.max(1));
    if unchanged {
        return Ok((false, cur_dhash, None));
    }
    bgra_to_rgba_in_place(&mut bgra);
    let frame = encode_rgba_to_jpeg_data_url(bgra, w, h, ox, oy, max_width, quality)?;
    Ok((true, cur_dhash, Some(frame)))
}

pub use imp::{
    capture_dirty_screen, capture_primary_bgra_if_changed, capture_region_bgr, capture_region_bgra,
    capture_screen_region, capture_window_surface, sample_screen_luma,
};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dhash_detects_identical_and_changed_frames() {
        let mut frame_a = vec![0u8; 64 * 32 * 4];
        for y in 0..32usize {
            for x in 0..64usize {
                let idx = (y * 64 + x) * 4;
                let v = (x * 4) as u8;
                frame_a[idx] = v;
                frame_a[idx + 1] = v;
                frame_a[idx + 2] = v;
                frame_a[idx + 3] = 255;
            }
        }
        let hash_a = compute_dhash(&frame_a, 64, 32);

        let mut frame_b = vec![0u8; 64 * 32 * 4];
        for y in 0..32usize {
            for x in 0..64usize {
                let idx = (y * 64 + x) * 4;
                let v = ((63 - x) * 4) as u8;
                frame_b[idx] = v;
                frame_b[idx + 1] = v;
                frame_b[idx + 2] = v;
                frame_b[idx + 3] = 255;
            }
        }
        let hash_b = compute_dhash(&frame_b, 64, 32);

        let mut ring = FrameRingBuffer::new(4);
        assert_eq!(ring.push_hash(hash_a), 64);
        assert_eq!(ring.push_hash(hash_a), 0);
        assert!(ring.push_hash(hash_b) > 16);
        assert_eq!(ring.len(), 3);
    }

    #[test]
    fn encodes_synthetic_rgba_to_valid_jpeg_data_url() {
        let rgba = vec![120u8; 40 * 20 * 4];
        let encoded = encode_rgba_to_jpeg_data_url(rgba, 40, 20, 10, 15, 20, 80).unwrap();
        assert!(encoded.data_url.starts_with("data:image/jpeg;base64,"));
        assert_eq!(encoded.orig_width, 40);
        assert_eq!(encoded.orig_height, 20);
        assert!((encoded.scale - 0.5).abs() < 1e-6);
        assert_eq!(encoded.signature.len(), 32);
    }

    #[test]
    fn luma_downsample_and_tile_diff_detects_local_motion_and_blank_frames() {
        let blank = vec![0u8; 128 * 96 * 4];
        let blank_sample = downsample_rgba_to_luma(&blank, 128, 96, 32, 24).unwrap();
        assert!(blank_sample.std_dev < 0.01);

        let mut split = blank.clone();
        for y in 0..96usize {
            for x in 0..128usize {
                let idx = (y * 128 + x) * 4;
                if x < 64 {
                    split[idx] = 240;
                    split[idx + 1] = 240;
                    split[idx + 2] = 240;
                }
                split[idx + 3] = 255;
            }
        }
        let s1 = downsample_rgba_to_luma(&split, 128, 96, 32, 24).unwrap();
        assert!(s1.std_dev > 100.0);
        let same = diff_luma_tiles(&s1.luma, &s1.luma, 32, 24, 8, 6);
        assert_eq!(same.mean_abs_diff, 0.0);
        assert_eq!(same.max_tile_abs_diff, 0.0);

        // Local tile mutation inside top-left quadrant
        let mut modified = split;
        for y in 0..16usize {
            for x in 0..16usize {
                let idx = (y * 128 + x) * 4;
                modified[idx] = 0;
                modified[idx + 1] = 0;
                modified[idx + 2] = 0;
            }
        }
        let s2 = downsample_rgba_to_luma(&modified, 128, 96, 32, 24).unwrap();
        let diff = diff_luma_tiles(&s1.luma, &s2.luma, 32, 24, 8, 6);
        assert!(diff.max_tile_abs_diff > 100.0);
        assert!(diff.mean_abs_diff > 0.0 && diff.mean_abs_diff < 20.0);
    }

    #[test]
    fn dirty_bgra_streamer_skips_unchanged_and_encodes_on_change() {
        let mut grad = vec![0u8; 64 * 32 * 4];
        for y in 0..32usize {
            for x in 0..64usize {
                let idx = (y * 64 + x) * 4;
                let v = (x * 4) as u8;
                grad[idx] = v;
                grad[idx + 1] = v;
                grad[idx + 2] = v;
                grad[idx + 3] = 255;
            }
        }
        let (changed1, h1, f1) =
            maybe_encode_dirty_bgra(grad.clone(), 64, 32, 0, 0, None, 2, 64, 70).unwrap();
        assert!(changed1 && f1.is_some());
        let (changed2, h2, f2) =
            maybe_encode_dirty_bgra(grad, 64, 32, 0, 0, Some(h1), 2, 64, 70).unwrap();
        assert!(!changed2 && f2.is_none());
        assert_eq!(h1, h2);
    }

    #[test]
    fn rgba_to_bgr_preserves_pixel_layout() {
        let rgba = [10u8, 20, 30, 255, 40, 50, 60, 128];
        let bgr = rgba_to_bgr(&rgba);
        assert_eq!(bgr, vec![30u8, 20, 10, 60, 50, 40]);
    }
}
