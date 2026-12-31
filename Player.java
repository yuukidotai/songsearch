package in.petalbit.songsearch;

import android.app.*;
import android.content.Intent;
import android.media.*;
import android.os.IBinder;
import android.util.Log;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;

public final class Player extends Service {
    private volatile Socket active;

    public IBinder onBind(Intent intent) { return null; }

    public int onStartCommand(Intent intent, int flags, int id) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("usb", "USB audio",
                NotificationManager.IMPORTANCE_LOW));
        startForeground(1, new Notification.Builder(this, "usb")
                .setSmallIcon(android.R.drawable.ic_media_play)
                .setContentTitle("Songsearch · Fedora audio")
                .setOngoing(true).build());
        int port = intent.getIntExtra("port", -1);
        String token = intent.getStringExtra("token");
        if (active == null && port > 0 && token != null) {
            active = new Socket();
            new Thread(() -> play(port, token), "usb-pcm").start();
        } else if (active == null) {
            stopSelf();
        }
        return START_NOT_STICKY;
    }

    private void play(int port, String token) {
        AudioManager audio = getSystemService(AudioManager.class);
        final int music = AudioManager.STREAM_MUSIC;
        int old = audio.getStreamVolume(music);
        AudioTrack track = null;
        boolean changed = false;
        try (Socket socket = active) {
            socket.connect(new InetSocketAddress("127.0.0.1", port), 3000);
            socket.setSoTimeout(5000);
            socket.getOutputStream().write((token + "\n").getBytes(StandardCharsets.US_ASCII));
            DataInputStream in = new DataInputStream(socket.getInputStream());
            byte[] chunk = new byte[3840]; // 20 ms signed little-endian stereo
            in.readFully(chunk);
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
            if (old != 1) {
                audio.setStreamVolume(music, 1, 0);
                changed = true;
            }
            track.play();
            socket.getOutputStream().write(1);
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
            if (changed && audio.getStreamVolume(music) == 1)
                audio.setStreamVolume(music, old, 0);
            stopSelf();
        }
    }

    public void onDestroy() {
        if (active != null) try { active.close(); } catch (IOException ignored) {}
        super.onDestroy();
    }
}
