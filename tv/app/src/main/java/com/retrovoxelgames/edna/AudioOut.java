package com.retrovoxelgames.edna;

import android.media.AudioAttributes;
import android.media.AudioFormat;
import android.media.AudioTrack;
import android.util.Log;

import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/** Plays 16-bit stereo PCM with a small cushion, nudging the playback rate so two unsynchronised clocks stay together. */
final class AudioOut {
    private static final int TARGET_MS = 40, TRACK_MS = 60, TOO_LATE_MS = 200;

    private final LinkedBlockingQueue<byte[]> queue = new LinkedBlockingQueue<>();
    private final AtomicInteger queued = new AtomicInteger();
    private final AudioTrack track;
    private final int rate, bytesPerMs;
    private final Thread thread = new Thread(this::play, "audio-out");
    private volatile boolean running = true;

    AudioOut(int rate) {
        this.rate = rate;
        bytesPerMs = rate * 4 / 1000;
        int min = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT);
        track = new AudioTrack.Builder()
            .setAudioAttributes(new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build())
            .setAudioFormat(new AudioFormat.Builder()
                .setSampleRate(rate)
                .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
            .setBufferSizeInBytes(min)
            .build();
        // The TV's default buffer is about 140 ms, enough to hear the sound trail the picture.
        track.setBufferSizeInFrames(rate * TRACK_MS / 1000);
        thread.start();
    }

    void samples(byte[] pcm) {
        queued.addAndGet(pcm.length);
        queue.add(pcm);
    }

    private int queuedMs() { return queued.get() / bytesPerMs; }

    private byte[] take(int ms) throws InterruptedException {
        byte[] b = queue.poll(ms, TimeUnit.MILLISECONDS);
        if (b != null) queued.addAndGet(-b.length);
        return b;
    }

    private void play() {
        try {
            while (running) {
                while (running && queuedMs() < TARGET_MS) Thread.sleep(5);
                if (!running) break;
                track.play();
                double level = TARGET_MS;
                int n = 0;
                byte[] b;
                while (running && (b = take(150)) != null) {
                    if (queuedMs() > TOO_LATE_MS) {
                        while (queuedMs() > TARGET_MS && (b = take(0)) != null) { /* skip ahead */ }
                        if (b == null) break;
                        level = TARGET_MS;
                    }
                    track.write(b, 0, b.length);
                    level += (queuedMs() - level) * 0.01;
                    if (++n % 50 == 0) {
                        double nudge = Math.max(-0.004, Math.min(0.004, (level - TARGET_MS) * 0.0002));
                        if (n % 500 == 0) {
                            Log.i("Edna", "sound: cushion " + Math.round(level) + " ms, track "
                                + track.getBufferSizeInFrames() * 1000 / rate + " ms, underruns " + track.getUnderrunCount());
                        }
                        track.setPlaybackRate((int) Math.round(rate * (1 + nudge)));
                    }
                }
                Log.i("Edna", "sound paused, underruns " + track.getUnderrunCount());
                track.pause();
                track.flush();
            }
        } catch (InterruptedException | IllegalStateException e) {
            // closing
        }
    }

    void close() {
        running = false;
        thread.interrupt();
        try { thread.join(500); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        track.release();
    }
}
