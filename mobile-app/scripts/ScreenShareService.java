package studio.autoforge.companion;

import android.app.*;
import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.*;
import android.media.projection.MediaProjection;
import android.os.*;
import android.util.Base64;
import android.view.WindowManager;
import com.getcapacitor.JSObject;
import com.getcapacitor.PluginCall;
import org.webrtc.*;
import org.webrtc.VideoFrame.I420Buffer;
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.util.HashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.atomic.AtomicReference;

public final class ScreenShareService extends Service {
    static ScreenShareService active;
    boolean control;
    private static final String CHANNEL = "runfold_screen_share";
    private final Handler main = new Handler(Looper.getMainLooper());
    private final HashMap<String, PhonePeer> peers = new HashMap<>();
    private EglBase egl;
    private PeerConnectionFactory factory;
    private VideoSource source;
    private VideoTrack track;
    private SurfaceTextureHelper texture;
    private ScreenCapturerAndroid capturer;
    private final AtomicReference<PluginCall> snapshot = new AtomicReference<>();
    private final Object frameLock = new Object();
    private final HashMap<String, Long> frameSignatures = new HashMap<>();
    private I420Buffer latestFrame;
    private long latestHash;
    private long lastRequestAt;
    private long lastStoredAt;
    private ExecutorService encodePool;

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null || "stop".equals(intent.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (active != null) return START_NOT_STICKY;
        control = intent.getBooleanExtra("control", false);
        NotificationManager notifications = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (Build.VERSION.SDK_INT >= 26) {
            notifications.createNotificationChannel(new NotificationChannel(CHANNEL, "Runfold 屏幕共享", NotificationManager.IMPORTANCE_LOW));
        }
        PendingIntent stop = PendingIntent.getService(this, 0,
            new Intent(this, getClass()).setAction("stop"), PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder notice = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(this, CHANNEL) : new Notification.Builder(this);
        startForeground(2374, notice.setSmallIcon(R.drawable.ic_stat_autoforge)
                .setContentTitle(control ? "Runfold 正在共享屏幕并允许触控" : "Runfold 正在共享屏幕")
                .setContentText("点按即可停止共享").setContentIntent(stop).setOngoing(true)
                .addAction(android.R.drawable.ic_delete, "停止共享", stop).build());
        try {
            PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions.builder(getApplicationContext())
                    .createInitializationOptions());
            egl = EglBase.create();
            factory = PeerConnectionFactory.builder()
                    .setVideoEncoderFactory(new DefaultVideoEncoderFactory(egl.getEglBaseContext(), true, true))
                    .setVideoDecoderFactory(new DefaultVideoDecoderFactory(egl.getEglBaseContext()))
                    .createPeerConnectionFactory();
            source = factory.createVideoSource(true);
            texture = SurfaceTextureHelper.create("RunfoldCapture", egl.getEglBaseContext());
            capturer = new ScreenCapturerAndroid(intent.getParcelableExtra("projection"), new MediaProjection.Callback() {
                @Override public void onStop() { main.post(ScreenShareService.this::stopSelf); }
            });
            capturer.initialize(texture, getApplicationContext(), source.getCapturerObserver());
            track = factory.createVideoTrack("screen", source);
            track.addSink(this::onFrame);
            encodePool = Executors.newSingleThreadExecutor();
            resize(true);
            active = this;
        } catch (RuntimeException | LinkageError e) {
            android.util.Log.e("Runfold", "Screen capture failed", e);
            if (encodePool != null) {
                encodePool.shutdownNow();
                encodePool = null;
            }
            stopSelf();
        }
        return START_NOT_STICKY;
    }

    private void resize(boolean first) {
        Point size = new Point();
        ((WindowManager) getSystemService(WINDOW_SERVICE)).getDefaultDisplay().getRealSize(size);
        float scale = Math.min(1f, 1440f / Math.max(size.x, size.y));
        int w = Math.round(size.x * scale) & ~1, h = Math.round(size.y * scale) & ~1;
        source.adaptOutputFormat(w, h, 30);
        if (first) capturer.startCapture(w, h, 30);
        else capturer.changeCaptureFormat(w, h, 30);
    }

    @Override public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        if (active == this) resize(false);
    }

    static boolean canControl(String session) {
        if (active == null || !active.control) return false;
        PhonePeer peer = active.peers.get(session);
        if (peer == null || !peer.control) return false;
        KeyguardManager lock = (KeyguardManager) active.getSystemService(KEYGUARD_SERVICE);
        return !lock.isKeyguardLocked();
    }

    void session(PluginCall call) {
        String id = call.getString("nonce", "");
        String op = call.getString("op", "");
        PhonePeer peer = peers.get(id);
        if (op.equals("open")) {
            if (peer != null || !id.matches("[a-f0-9]{32}")) { call.reject("Invalid session"); return; }
            peers.put(id, new PhonePeer(id, call.getBoolean("control", false), main));
        } else if (op.equals("close")) {
            if (peer != null) {
                peers.remove(id);
                peer.close();
            }
            synchronized (frameLock) { frameSignatures.remove(id); }
        } else if (op.equals("frame")) {
            capture(call);
            return;
        } else if (peer == null) {
            call.reject("Unknown session");
            return;
        } else if (op.equals("answer")) {
            peer.answer(factory, track, call);
            return;
        } else if (op.equals("fallback")) {
            peer.close();
        } else if (op.equals("input")) {
            if (call.getObject("input") != null) RemoteTouchService.accept(id, call.getObject("input"));
        }
        call.resolve();
    }

    private static int clamp(int value, int low, int high) {
        return Math.max(low, Math.min(high, value));
    }

    private static JSObject emptyFrame() {
        JSObject result = new JSObject();
        result.put("jpeg", "");
        return result;
    }

    // Pull-based JPEG snapshot of the real device screen for relay/HTTPS sessions.
    void capture(PluginCall call) {
        lastRequestAt = SystemClock.uptimeMillis();
        int edge = clamp(call.getInt("edge", 720), 160, 1440);
        int quality = clamp(call.getInt("quality", 65), 20, 95);
        String session = call.getString("session", "");
        boolean force = call.getBoolean("force", false);
        I420Buffer frame = null;
        boolean duplicate = false;
        synchronized (frameLock) {
            if (latestFrame != null) {
                if (!session.isEmpty()) {
                    long signature = latestHash * 1000003L ^ (((long) edge) << 20) ^ quality;
                    Long previous = frameSignatures.get(session);
                    if (!force && previous != null && previous == signature) duplicate = true;
                    else frameSignatures.put(session, signature);
                }
                if (!duplicate) {
                    frame = latestFrame;
                    frame.retain();
                }
            }
        }
        if (duplicate) {
            call.resolve(emptyFrame());
            return;
        }
        if (frame != null) {
            submitEncode(call, frame, edge, quality);
            return;
        }
        if (!snapshot.compareAndSet(null, call)) {
            call.resolve(emptyFrame());
            return;
        }
        main.postDelayed(() -> {
            if (snapshot.compareAndSet(call, null)) call.resolve(emptyFrame());
        }, 900);
    }

    private void submitEncode(PluginCall call, I420Buffer frame, int edge, int quality) {
        ExecutorService pool = encodePool;
        if (pool == null) {
            frame.release();
            call.resolve(emptyFrame());
            return;
        }
        try {
            pool.execute(() -> {
                try {
                    call.resolve(encodeJpeg(frame, edge, quality));
                } catch (RuntimeException e) {
                    call.reject("Frame unavailable", e);
                } finally {
                    frame.release();
                }
            });
        } catch (RejectedExecutionException e) {
            frame.release();
            call.resolve(emptyFrame());
        }
    }

    private void onFrame(VideoFrame frame) {
        long now = SystemClock.uptimeMillis();
        PluginCall pending = snapshot.getAndSet(null);
        if (pending == null && now - lastRequestAt > 15_000) return;
        I420Buffer copy = null;
        try {
            copy = frame.getBuffer().toI420();
        } catch (RuntimeException e) {
            copy = null;
        }
        boolean store = copy != null && (pending != null || now - lastStoredAt >= 45);
        long hash = store ? hashFrame(copy) : 0L;
        I420Buffer snap = null;
        synchronized (frameLock) {
            if (store) {
                if (latestFrame != null) latestFrame.release();
                latestFrame = copy;
                latestHash = hash;
                copy = null;
                lastStoredAt = now;
            }
            if (pending != null && latestFrame != null) {
                snap = latestFrame;
                snap.retain();
            }
        }
        if (copy != null) copy.release();
        if (pending == null) return;
        if (snap == null) {
            pending.resolve(emptyFrame());
            return;
        }
        submitEncode(pending, snap, clamp(pending.getInt("edge", 720), 160, 1440),
                clamp(pending.getInt("quality", 65), 20, 95));
    }

    // Sampled signature detects screen changes cheaply enough to skip unchanged frames.
    private static long hashFrame(I420Buffer frame) {
        int strideY = frame.getStrideY(), strideU = frame.getStrideU(), strideV = frame.getStrideV();
        int chromaHeight = (frame.getHeight() + 1) / 2;
        long hash = 1125899906842597L;
        hash = hashPlane(hash, frame.getDataY(), (long) strideY * frame.getHeight());
        hash = hashPlane(hash, frame.getDataU(), (long) strideU * chromaHeight);
        return hashPlane(hash, frame.getDataV(), (long) strideV * chromaHeight);
    }

    private static long hashPlane(long hash, ByteBuffer plane, long length) {
        ByteBuffer data = plane.duplicate();
        int limit = Math.min(data.limit(), (int) Math.min(Integer.MAX_VALUE, length));
        for (int i = 0; i < limit; i += 64) hash = 31 * hash + data.get(i);
        return hash;
    }

    private static JSObject encodeJpeg(I420Buffer frame, int edge, int quality) {
        int sw = frame.getWidth();
        int sh = frame.getHeight();
        float scale = Math.min(1f, (float) edge / Math.max(sw, sh));
        int w = Math.max(2, Math.round(sw * scale)) & ~1;
        int h = Math.max(2, Math.round(sh * scale)) & ~1;
        VideoFrame.Buffer cropped = frame.cropAndScale(0, 0, sw, sh, w, h);
        I420Buffer scaled = cropped instanceof I420Buffer
                ? (I420Buffer) cropped
                : cropped.toI420();
        try {
            byte[] nv21 = toNv21(scaled, w, h);
            ByteArrayOutputStream jpeg = new ByteArrayOutputStream();
            boolean ok = new YuvImage(nv21, ImageFormat.NV21, w, h, null)
                    .compressToJpeg(new Rect(0, 0, w, h), quality, jpeg);
            if (!ok) throw new IllegalStateException("JPEG encode failed");
            JSObject result = new JSObject();
            result.put("jpeg", Base64.encodeToString(jpeg.toByteArray(), Base64.NO_WRAP));
            result.put("width", w);
            result.put("height", h);
            return result;
        } finally {
            scaled.release();
            if ((Object) scaled != (Object) cropped) cropped.release();
        }
    }

    private static byte[] toNv21(I420Buffer frame, int w, int h) {
        byte[] out = new byte[w * h * 3 / 2];
        ByteBuffer yData = frame.getDataY();
        int yStride = frame.getStrideY();
        int pos = 0;
        for (int row = 0; row < h; row++) {
            ByteBuffer line = yData.duplicate();
            line.position(row * yStride);
            line.get(out, pos, w);
            pos += w;
        }
        ByteBuffer uData = frame.getDataU();
        ByteBuffer vData = frame.getDataV();
        int uStride = frame.getStrideU();
        int vStride = frame.getStrideV();
        int cw = (w + 1) / 2;
        int ch = (h + 1) / 2;
        for (int row = 0; row < ch; row++) {
            for (int col = 0; col < cw; col++) {
                out[pos++] = vData.get(row * vStride + col);
                out[pos++] = uData.get(row * uStride + col);
            }
        }
        return out;
    }

    @Override public void onDestroy() {
        active = null;
        control = false;
        for (PhonePeer peer : peers.values()) peer.close();
        peers.clear();
        PluginCall pending = snapshot.getAndSet(null);
        if (pending != null) pending.resolve(emptyFrame());
        synchronized (frameLock) {
            frameSignatures.clear();
            if (latestFrame != null) {
                latestFrame.release();
                latestFrame = null;
            }
            latestHash = 0;
        }
        if (encodePool != null) {
            encodePool.shutdownNow();
            encodePool = null;
        }
        if (capturer != null) {
            try { capturer.stopCapture(); } catch (RuntimeException ignored) {}
            capturer.dispose();
        }
        if (track != null) track.dispose();
        if (texture != null) texture.dispose();
        if (source != null) source.dispose();
        if (factory != null) factory.dispose();
        if (egl != null) egl.release();
        stopForeground(true);
        super.onDestroy();
    }
}
