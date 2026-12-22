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
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.util.HashMap;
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
            resize(true);
            active = this;
        } catch (RuntimeException | LinkageError e) {
            android.util.Log.e("Runfold", "Screen capture failed", e);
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
        } else if (op.equals("frame")) {
            if (!snapshot.compareAndSet(null, call)) { call.resolve(); return; }
            main.postDelayed(() -> { if (snapshot.compareAndSet(call, null)) call.resolve(); }, 650);
            return;
        }
        call.resolve();
    }

    // JPEG is only needed for the legacy HTTPS fallback. WebRTC frames stay on the GPU.
    private void onFrame(VideoFrame frame) {
        PluginCall call = snapshot.getAndSet(null);
        if (call == null) return;
        VideoFrame.Buffer raw = frame.getBuffer();
        int edge = Math.min(1080, Math.max(240, call.getInt("edge", 720)));
        float scale = Math.min(1f, (float) edge / Math.max(raw.getWidth(), raw.getHeight()));
        int w = Math.round(raw.getWidth() * scale) & ~1, h = Math.round(raw.getHeight() * scale) & ~1;
        VideoFrame.Buffer small = raw.cropAndScale(0, 0, raw.getWidth(), raw.getHeight(), w, h);
        VideoFrame.I420Buffer yuv = small.toI420();
        try {
            ByteBuffer nv = ByteBuffer.allocateDirect(w * h * 3 / 2);
            YuvHelper.I420ToNV12(yuv.getDataY(), yuv.getStrideY(), yuv.getDataV(), yuv.getStrideV(),
                    yuv.getDataU(), yuv.getStrideU(), nv, w, h);
            byte[] data = new byte[nv.capacity()];
            nv.rewind();
            nv.get(data);
            ByteArrayOutputStream jpeg = new ByteArrayOutputStream();
            new YuvImage(data, ImageFormat.NV21, w, h, null).compressToJpeg(new Rect(0, 0, w, h), 65, jpeg);
            JSObject result = new JSObject();
            result.put("jpeg", Base64.encodeToString(jpeg.toByteArray(), Base64.NO_WRAP));
            call.resolve(result);
        } catch (RuntimeException e) {
            call.reject("Frame unavailable", e);
        } finally {
            yuv.release();
            small.release();
        }
    }

    @Override public void onDestroy() {
        active = null;
        control = false;
        for (PhonePeer peer : peers.values()) peer.close();
        peers.clear();
        PluginCall pending = snapshot.getAndSet(null);
        if (pending != null) pending.reject("Screen sharing stopped");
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
