package studio.autoforge.companion;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.media.projection.MediaProjectionConfig;
import android.media.projection.MediaProjectionManager;
import android.os.Build;
import android.provider.Settings;
import androidx.activity.result.ActivityResult;
import com.getcapacitor.*;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;

@CapacitorPlugin(name = "ScreenShare")
public class ScreenSharePlugin extends Plugin {
    private boolean requesting;

    @PluginMethod public void start(PluginCall call) {
        getActivity().runOnUiThread(() -> {
            if (requesting || ScreenShareService.active != null) {
                call.reject("Screen sharing already requested");
                return;
            }
            requesting = true;
            MediaProjectionManager manager = (MediaProjectionManager) getContext()
                    .getSystemService(Context.MEDIA_PROJECTION_SERVICE);
            Intent intent = Build.VERSION.SDK_INT >= 34
                    ? manager.createScreenCaptureIntent(MediaProjectionConfig.createConfigForDefaultDisplay())
                    : manager.createScreenCaptureIntent();
            startActivityForResult(call, intent, "onProjection");
        });
    }

    @ActivityCallback private void onProjection(PluginCall call, ActivityResult result) {
        requesting = false;
        if (call == null) return;
        if (result.getResultCode() != Activity.RESULT_OK || result.getData() == null) {
            call.reject("Screen sharing cancelled");
            return;
        }
        Intent service = new Intent(getContext(), ScreenShareService.class)
                .putExtra("projection", result.getData())
                .putExtra("control", call.getBoolean("control", false));
        try {
            if (Build.VERSION.SDK_INT >= 26) getContext().startForegroundService(service);
            else getContext().startService(service);
            call.resolve();
        } catch (RuntimeException ex) {
            call.reject("Cannot start screen service", ex);
        }
    }

    @PluginMethod public void status(PluginCall call) {
        getActivity().runOnUiThread(() -> {
            ScreenShareService service = ScreenShareService.active;
            JSObject state = new JSObject();
            state.put("sharing", service != null);
            state.put("accessibility", RemoteTouchService.available());
            state.put("control", service != null && service.control && RemoteTouchService.available());
            call.resolve(state);
        });
    }

    @PluginMethod public void settings(PluginCall call) {
        getActivity().startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
        call.resolve();
    }

    @PluginMethod public void stop(PluginCall call) {
        stopProjection();
        call.resolve();
    }

    private void stopProjection() {
        requesting = false;
        getContext().stopService(new Intent(getContext(), ScreenShareService.class));
    }

    @Override protected void handleOnDestroy() { stopProjection(); }

    @PluginMethod public void session(PluginCall call) {
        getActivity().runOnUiThread(() -> {
            ScreenShareService service = ScreenShareService.active;
            if (service == null) {
                call.reject("Screen sharing stopped");
                return;
            }
            try {
                service.session(call);
            } catch (RuntimeException ex) {
                call.reject("Screen session error", ex);
            }
        });
    }

    @PluginMethod public void capture(PluginCall call) {
        getActivity().runOnUiThread(() -> {
            ScreenShareService service = ScreenShareService.active;
            if (service == null) {
                call.reject("Screen sharing stopped");
                return;
            }
            try {
                service.capture(call);
            } catch (RuntimeException ex) {
                call.reject("Frame unavailable", ex);
            }
        });
    }
}
