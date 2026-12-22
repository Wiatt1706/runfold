package studio.autoforge.companion;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.graphics.Path;
import android.graphics.Point;
import android.os.Build;
import android.os.SystemClock;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import org.json.JSONObject;

// No window inspection or event collection. Inputs require live projection,
// local opt-in and a control-enabled, authenticated session.
public final class RemoteTouchService extends AccessibilityService {
    private static RemoteTouchService current;
    private String owner;
    private float startX, startY;
    private long started;

    @Override protected void onServiceConnected() { current = this; }
    @Override public void onDestroy() {
        if (current == this) current = null;
        super.onDestroy();
    }
    @Override public void onAccessibilityEvent(AccessibilityEvent event) {}
    @Override public void onInterrupt() { owner = null; }

    static boolean available() {
        return Build.VERSION.SDK_INT >= 24 && current != null;
    }

    static void accept(String session, JSONObject input) {
        if (available() && ScreenShareService.canControl(session)) current.apply(session, input);
    }

    private float coordinate(JSONObject data, String key, int size) {
        double value = data.optDouble(key, 0.5);
        return (float) Math.min(size - 1, Math.max(0, value * size));
    }

    @android.annotation.TargetApi(24)
    private void apply(String session, JSONObject input) {
        String op = input.optString("op");
        if (op.equals("key") || op.equals("chord")) {
            switch (input.optString("key")) {
                case "esc": performGlobalAction(GLOBAL_ACTION_BACK); break;
                case "home": performGlobalAction(GLOBAL_ACTION_HOME); break;
                case "tab":
                    if (input.optJSONArray("modifiers") != null &&
                        "alt".equals(input.optJSONArray("modifiers").optString(0))) {
                        performGlobalAction(GLOBAL_ACTION_RECENTS);
                    }
                    break;
            }
            return;
        }
        Point size = new Point();
        ((WindowManager) getSystemService(WINDOW_SERVICE)).getDefaultDisplay().getRealSize(size);
        float x = coordinate(input, "x", size.x), y = coordinate(input, "y", size.y);
        long now = SystemClock.uptimeMillis();
        switch (op) {
            case "down":
                if (input.optBoolean("right")) {
                    owner = null;
                    performGlobalAction(GLOBAL_ACTION_BACK);
                    return;
                }
                owner = session;
                startX = x;
                startY = y;
                started = now;
                break;
            case "up":
                if (!session.equals(owner)) return;
                owner = null;
                long elapsed = now - started;
                if (elapsed > 5000) return;
                boolean tap = Math.hypot(x - startX, y - startY) < size.x * 0.012;
                stroke(startX, startY, tap ? startX : x, tap ? startY : y,
                       tap ? (elapsed >= 500 ? 650 : 45) : Math.max(90, Math.min(420, elapsed)));
                break;
            case "scroll":
                boolean horizontal = input.optBoolean("horizontal");
                float length = horizontal ? size.x : size.y;
                float delta = (float) Math.max(-0.55, Math.min(0.55, input.optDouble("delta") / 480)) * length;
                if (horizontal) stroke(size.x/2f - delta/2, y, size.x/2f + delta/2, y, 130);
                else stroke(x, size.y/2f - delta/2, x, size.y/2f + delta/2, 130);
                break;
        }
    }

    @android.annotation.TargetApi(24)
    private void stroke(float x, float y, float endX, float endY, long duration) {
        Path path = new Path();
        path.moveTo(x, y);
        if (x != endX || y != endY) path.lineTo(endX, endY);
        dispatchGesture(new GestureDescription.Builder()
                .addStroke(new GestureDescription.StrokeDescription(path, 0, duration)).build(), null, null);
    }
}
