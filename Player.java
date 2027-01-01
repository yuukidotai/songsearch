package in.petalbit.songsearch;

import android.app.*;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.media.*;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Log;
import android.view.accessibility.AccessibilityNodeInfo;
import org.json.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;

public final class Player extends Instrumentation {
    private static final String GOOGLE = "com.google.android.googlequicksearchbox";
    private Bundle args;

    public void onCreate(Bundle args) {
        this.args = args;
        start();
    }

    private void collect(AccessibilityNodeInfo node, JSONObject state, JSONArray lines,
                         int depth, OutputStream out) throws JSONException, IOException {
        if (node == null || depth > 45 || lines.length() >= 110) return;
        String id = node.getViewIdResourceName();
        if (id != null && id.contains("account")) return;
        if (node.isVisibleToUser() && GOOGLE.contentEquals(String.valueOf(node.getPackageName()))) {
            CharSequence text = node.getText();
            if (text == null) text = node.getContentDescription();
            if (text != null && text.length() > 0 && text.length() < 500) {
                String value = text.toString().trim();
                if ((GOOGLE + ":id/googleapp_srp_search_box_text").equals(id)) {
                    state.put("query", value);
                } else if (value.equalsIgnoreCase("Recent Song Searches")) {
                    state.put("history", true);
                } else if (!state.has("history")) {
                    lines.put(value);
                    // Deliver likely song cards before walking the rest of a large web page.
                    if (state.has("query") && !state.has("preview") &&
                            (value.startsWith("Song by ") || value.contains(" - Song with Lyrics by "))) {
                        state.put("preview", true).put("lines", lines);
                        out.write((state.toString() + "\n").getBytes(StandardCharsets.UTF_8));
                    }
                }
            }
        }
        for (int i = 0; i < node.getChildCount() && lines.length() < 110
                && !state.has("history"); i++) {
            collect(node.getChild(i), state, lines, depth + 1, out);
        }
    }

    private void observe(UiAutomation ui, Socket socket) {
        try {
            OutputStream out = socket.getOutputStream();
            while (!socket.isClosed()) {
                JSONObject state = new JSONObject();
                JSONArray lines = new JSONArray();
                AccessibilityNodeInfo root = ui.getRootInActiveWindow();
                if (root != null && GOOGLE.equals(String.valueOf(root.getPackageName()))) {
                    collect(root, state, lines, 0, out);
                    state.remove("preview");
                    state.put("lines", lines);
                }
                out.write((state.toString() + "\n").getBytes(StandardCharsets.UTF_8));
                SystemClock.sleep(260);
            }
        } catch (IOException closed) {
            // Desktop closed the session.
        } catch (Exception e) {
            Log.w("Songsearch", "Observer stopped", e);
        }
    }

    private AccessibilityNodeInfo find(AccessibilityNodeInfo root, String name) {
        if (root == null || !"com.android.systemui".contentEquals(String.valueOf(root.getPackageName())))
            return null;
        List<AccessibilityNodeInfo> nodes = root.findAccessibilityNodeInfosByViewId(
                "com.android.systemui:id/" + name);
        if (nodes.size() != 1) return null;
        AccessibilityNodeInfo n = nodes.get(0);
        return n.isEnabled() && n.isVisibleToUser() ? n : null;
    }

    private AccessibilityNodeInfo pad(UiAutomation ui) {
        if (!getTargetContext().getSystemService(KeyguardManager.class).isDeviceLocked()) return null;
        return find(ui.getRootInActiveWindow(), "keyguard_pin_view");
    }

    private boolean click(AccessibilityNodeInfo node) {
        return node != null && node.refresh() && node.isClickable() && node.isVisibleToUser()
                && node.performAction(AccessibilityNodeInfo.ACTION_CLICK);
    }

    private boolean keypad(Socket socket, DataInputStream in, OutputStream out) throws IOException {
        UiAutomation ui = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
        AccessibilityServiceInfo info = ui.getServiceInfo();
        int originalFlags = info.flags;
        info.flags |= AccessibilityServiceInfo.FLAG_INCLUDE_NOT_IMPORTANT_VIEWS
                | AccessibilityServiceInfo.FLAG_REPORT_VIEW_IDS;
        ui.setServiceInfo(info);
        try {
            ui.waitForIdle(250, 1500);
        } catch (java.util.concurrent.TimeoutException busy) {
            // Still require a visible, empty PIN pad before accepting anything.
        }
        AccessibilityNodeInfo view = pad(ui);
        if (view == null) { out.write('V'); return false; }
        AccessibilityNodeInfo entry = find(view, "pinEntry");
        if (entry == null || !entry.isPassword() || !android.text.TextUtils.isEmpty(entry.getText())) {
            out.write('E');
            return false;
        }
        if (find(view, "key_enter_text") == null) { out.write('K'); return false; }
        for (int i = 0; i < 10; i++) {
            AccessibilityNodeInfo key = find(view, "key" + i);
            if (key == null || !key.isClickable()) { out.write('D'); return false; }
        }
        out.write("PINPAD\n".getBytes(StandardCharsets.US_ASCII));
        int size = in.readUnsignedByte();
        if (size < 4 || size > 16) return false;
        byte[] digits = new byte[size];
        try {
            in.readFully(digits);
            for (byte d : digits) if (d < '0' || d > '9') return false;
            for (byte d : digits) {
                if (socket.isClosed() || !click(find(pad(ui), "key" + (char)d))) return false;
            }
            // Auto-confirm may already have dismissed the pad. Check lock state, not click success.
            click(find(pad(ui), "key_enter_text"));
            return true;
        } finally {
            Arrays.fill(digits, (byte)0);
            info.flags = originalFlags;
            ui.setServiceInfo(info);
        }
    }

    public void onStart() {
        AudioTrack track = null;
        try (Socket socket = new Socket()) {
            int port = Integer.parseInt(args.getString("port"));
            String token = args.getString("token");
            socket.connect(new InetSocketAddress("127.0.0.1", port), 3000);
            socket.setSoTimeout(5000);
            OutputStream out = socket.getOutputStream();
            out.write((token + "\n").getBytes(StandardCharsets.US_ASCII));
            DataInputStream in = new DataInputStream(socket.getInputStream());
            boolean unlocking = "yes".equals(args.getString("keypad"));
            if (unlocking) {
                if (!keypad(socket, in, out) || !"yes".equals(args.getString("reuse"))) return;
                // Ready for the desktop's silent frame, not proof of unlock.
                out.write(1);
            }
            byte[] chunk = new byte[3840]; // 20 ms signed little-endian stereo
            in.readFully(chunk);
            if (unlocking && getTargetContext().getSystemService(KeyguardManager.class).isDeviceLocked())
                return;
            track = new AudioTrack.Builder()
                .setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .setAllowedCapturePolicy(AudioAttributes.ALLOW_CAPTURE_BY_ALL).build())
                .setAudioFormat(new AudioFormat.Builder().setSampleRate(48000)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
                .setBufferSizeInBytes(Math.max(38400, AudioTrack.getMinBufferSize(48000,
                    AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT)))
                .build();
            // Leave device volumes alone, even if scrcpy changes the audio route.
            track.setVolume(0.12f);
            track.play();
            UiAutomation ui = getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
            out.write(1);
            new Thread(() -> observe(ui, socket), "song-ui").start();
            while (true) {
                if (track.write(chunk, 0, chunk.length) != chunk.length) break;
                in.readFully(chunk);
            }
        } catch (EOFException done) {
            // Sender finished.
        } catch (Exception e) {
            Log.w("Songsearch", "USB session ended", e);
        } finally {
            if (track != null) track.release();
            finish(Activity.RESULT_OK, new Bundle());
        }
    }
}
