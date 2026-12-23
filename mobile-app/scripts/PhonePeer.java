package studio.autoforge.companion;

import android.os.Handler;
import com.getcapacitor.JSObject;
import com.getcapacitor.PluginCall;
import org.json.JSONArray;
import org.json.JSONObject;
import org.webrtc.*;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

// Each instance belongs to one authenticated, signed offer. Neither the relay
// nor the WebView carries individual video frames on the WebRTC path.
final class PhonePeer implements PeerConnection.Observer {
    final boolean control;
    private final String id;
    private final Handler main;
    private PeerConnection pc;
    private RtpSender sender;
    private DataChannel channel;
    private PluginCall pending;
    private String profile = "";

    PhonePeer(String id, boolean control, Handler main) {
        this.id = id;
        this.control = control;
        this.main = main;
    }

    void answer(PeerConnectionFactory factory, VideoTrack track, PluginCall call) {
        if (pc != null) { call.reject("Already negotiating"); return; }
        List<PeerConnection.IceServer> servers = new ArrayList<>();
        JSONArray config = call.getArray("servers");
        for (int i = 0; config != null && i < config.length(); i++) {
            JSONObject server = config.optJSONObject(i);
            if (server == null) continue;
            List<String> urls = new ArrayList<>();
            JSONArray many = server.optJSONArray("urls");
            if (many != null) {
                for (int j = 0; j < many.length(); j++) urls.add(many.optString(j));
            } else {
                urls.add(server.optString("urls"));
            }
            for (String url : urls) {
                if (!url.startsWith("stun:") && !url.startsWith("turn:") && !url.startsWith("turns:")) continue;
                PeerConnection.IceServer.Builder builder = PeerConnection.IceServer.builder(url);
                String username = server.optString("username"), credential = server.optString("credential");
                if (!username.isEmpty()) builder.setUsername(username);
                if (!credential.isEmpty()) builder.setPassword(credential);
                servers.add(builder.createIceServer());
            }
        }
        PeerConnection.RTCConfiguration rtc = new PeerConnection.RTCConfiguration(servers);
        rtc.sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN;
        pc = factory.createPeerConnection(rtc, this);
        if (pc == null) { call.reject("WebRTC unavailable"); return; }
        pending = call;
        sender = pc.addTrack(track, Collections.singletonList("phone"));
        pc.setRemoteDescription(new Description() {
            @Override public void onSetSuccess() {
                main.post(() -> {
                    if (pending == call) pc.createAnswer(new Description() {
                        @Override public void onCreateSuccess(SessionDescription answer) {
                            main.post(() -> {
                                if (pending == call) pc.setLocalDescription(new Description() {
                                    @Override public void onSetSuccess() {
                                        main.postDelayed(PhonePeer.this::sendAnswer, 1400);
                                    }
                                }, answer);
                            });
                        }
                    }, new MediaConstraints());
                });
            }
        }, new SessionDescription(SessionDescription.Type.OFFER, call.getString("sdp")));
        main.postDelayed(() -> { if (pending == call) close(); }, 5000);
    }

    private abstract class Description implements SdpObserver {
        public void onCreateSuccess(SessionDescription sdp) {}
        public void onSetSuccess() {}
        public void onCreateFailure(String error) { main.post(PhonePeer.this::close); }
        public void onSetFailure(String error) { main.post(PhonePeer.this::close); }
    }

    private void sendAnswer() {
        if (pending == null || pc == null || pc.getLocalDescription() == null) return;
        JSObject reply = new JSObject();
        reply.put("sdp", pc.getLocalDescription().description);
        pending.resolve(reply);
        pending = null;
    }

    void close() {
        if (pending != null) pending.reject("WebRTC negotiation stopped");
        pending = null;
        if (channel != null) {
            channel.unregisterObserver();
            channel.dispose();
            channel = null;
        }
        if (pc != null) {
            pc.dispose();
            pc = null;
        }
        sender = null;
    }

    private void quality(String tier) {
        if (sender == null || profile.equals(tier)) return;
        RtpParameters params = sender.getParameters();
        for (RtpParameters.Encoding encoding : params.encodings) {
            encoding.active = !tier.equals("paused");
            switch (tier) {
                case "micro": encoding.scaleResolutionDownBy = 4.0; encoding.maxFramerate = 5; break;
                case "thumb": encoding.scaleResolutionDownBy = 2.5; encoding.maxFramerate = 10; break;
                case "preview": encoding.scaleResolutionDownBy = 1.75; encoding.maxFramerate = 15; break;
                case "economy": encoding.scaleResolutionDownBy = 1.5; encoding.maxFramerate = 20; break;
                default: encoding.scaleResolutionDownBy = 1.0; encoding.maxFramerate = 30;
            }
        }
        if (sender.setParameters(params)) profile = tier;
    }

    @Override public void onDataChannel(DataChannel incoming) {
        main.post(() -> {
            if (pc == null || channel != null || !"runfold-control".equals(incoming.label())) {
                incoming.dispose();
                return;
            }
            channel = incoming;
            incoming.registerObserver(new DataChannel.Observer() {
                public void onBufferedAmountChange(long amount) {}
                public void onStateChange() {}
                public void onMessage(DataChannel.Buffer message) {
                    if (message.binary || message.data.remaining() > 8192) return;
                    String text = StandardCharsets.UTF_8.decode(message.data).toString();
                    main.post(() -> {
                        if (channel != incoming) return;
                        try {
                            JSONObject input = new JSONObject(text);
                            if ("alive".equals(input.optString("op"))) {
                                quality(input.optBoolean("paused") ? "paused" : input.optString("profile"));
                            } else if (control) RemoteTouchService.accept(id, input);
                        } catch (org.json.JSONException ignored) {}
                    });
                }
            });
        });
    }
    @Override public void onIceGatheringChange(PeerConnection.IceGatheringState state) {
        if (state == PeerConnection.IceGatheringState.COMPLETE) main.post(this::sendAnswer);
    }
    @Override public void onConnectionChange(PeerConnection.PeerConnectionState state) {
        if (state == PeerConnection.PeerConnectionState.FAILED || state == PeerConnection.PeerConnectionState.CLOSED)
            main.post(this::close);
    }
    @Override public void onIceConnectionChange(PeerConnection.IceConnectionState state) {}
    @Override public void onIceConnectionReceivingChange(boolean receiving) {}
    @Override public void onSignalingChange(PeerConnection.SignalingState state) {}
    @Override public void onIceCandidate(IceCandidate candidate) {}
    @Override public void onIceCandidatesRemoved(IceCandidate[] candidates) {}
    @Override public void onAddStream(MediaStream stream) {}
    @Override public void onRemoveStream(MediaStream stream) {}
    @Override public void onRenegotiationNeeded() {}
}
