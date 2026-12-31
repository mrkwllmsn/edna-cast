package com.retrovoxelgames.edna;

import android.media.MediaCodec;
import android.media.MediaFormat;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Log;
import android.view.Surface;

import java.io.IOException;
import java.nio.ByteBuffer;

/** Hardware decoder straight onto the Surface. Always shows the newest decoded frame and never waits for a due time. */
final class VideoOut {
    private static final int REPORT_EVERY = 10;

    private final MediaCodec codec;
    private final Wire wire;
    private final HandlerThread reports = new HandlerThread("reports");
    private final Thread drain = new Thread(this::drain, "video-out");
    private volatile boolean running = true;
    private boolean needKey = true;

    VideoOut(Surface surface, String mime, int w, int h, int fps, Wire wire) throws IOException {
        this.wire = wire;
        MediaFormat f = MediaFormat.createVideoFormat(mime, w, h);
        f.setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, 2 << 20);
        f.setInteger(MediaFormat.KEY_PRIORITY, 0);
        f.setInteger(MediaFormat.KEY_OPERATING_RATE, fps * 2);
        f.setInteger(MediaFormat.KEY_COLOR_STANDARD, MediaFormat.COLOR_STANDARD_BT709);
        f.setInteger(MediaFormat.KEY_COLOR_RANGE, MediaFormat.COLOR_RANGE_LIMITED);
        f.setInteger(MediaFormat.KEY_COLOR_TRANSFER, MediaFormat.COLOR_TRANSFER_SDR_VIDEO);
        if (android.os.Build.VERSION.SDK_INT >= 30) f.setInteger(MediaFormat.KEY_LOW_LATENCY, 1);
        codec = MediaCodec.createDecoderByType(mime);
        reports.start();
        try {
            codec.configure(f, surface, null, 0);
            int[] shown = {0};
            codec.setOnFrameRenderedListener((c, ptsUs, nano) -> {
                if (shown[0]++ % REPORT_EVERY == 0) report(Wire.SHOWN, ptsUs);
            }, new Handler(reports.getLooper()));
            codec.start();
        } catch (RuntimeException e) {
            codec.release();
            reports.quit();
            throw e;
        }
        drain.start();
    }

    /** Called from the network thread with one whole access unit. */
    void frame(byte[] data, int len, long ptsUs) throws IOException {
        if (needKey && !isKey(data, len)) return;
        int i = codec.dequeueInputBuffer(250_000);
        if (i < 0) {
            // Decoder is stuck behind: skip on to a fresh keyframe instead of falling further back.
            needKey = true;
            wire.send(Wire.KEYFRAME, ptsUs);
            return;
        }
        needKey = false;
        ByteBuffer b = codec.getInputBuffer(i);
        b.clear();
        b.put(data, 0, len);
        codec.queueInputBuffer(i, 0, len, ptsUs, 0);
    }

    /** H.264 Annex B: is there an SPS or IDR slice in the first few NAL units? */
    private static boolean isKey(byte[] d, int len) {
        int end = Math.min(len - 3, 512);
        for (int i = 0; i < end; i++) {
            if (d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 1) {
                int type = d[i + 3] & 0x1f;
                if (type == 5 || type == 7) return true;
                if (type == 1) return false;
            }
        }
        return false;
    }

    private void drain() {
        MediaCodec.BufferInfo info = new MediaCodec.BufferInfo();
        int n = 0;
        try {
            while (running) {
                int i = codec.dequeueOutputBuffer(info, 20_000);
                if (i < 0) continue;
                long pts = info.presentationTimeUs;
                int next;
                while ((next = codec.dequeueOutputBuffer(info, 0)) >= 0) {
                    codec.releaseOutputBuffer(i, false);
                    i = next;
                    pts = info.presentationTimeUs;
                }
                codec.releaseOutputBuffer(i, true);
                if (n++ % REPORT_EVERY == 0) report(Wire.DECODED, pts);
            }
        } catch (IllegalStateException e) {
            if (running) Log.w("Edna", "decoder stopped", e);
        }
    }

    private void report(int type, long ptsUs) {
        try {
            wire.send(type, ptsUs);
        } catch (IOException ignored) {
            // the network thread notices a dead link by itself
        }
    }

    void close() {
        running = false;
        try { drain.join(500); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        try { codec.stop(); } catch (IllegalStateException ignored) { }
        codec.release();
        reports.quit();
    }
}
