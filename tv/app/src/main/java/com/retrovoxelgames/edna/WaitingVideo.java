package com.retrovoxelgames.edna;

import android.content.Context;
import android.content.res.AssetFileDescriptor;
import android.graphics.SurfaceTexture;
import android.media.MediaPlayer;
import android.util.Log;
import android.view.Surface;
import android.view.TextureView;

import java.io.IOException;

/** The robot on the waiting screen, looping silently. Stays see-through until it has a picture, so the still behind shows. */
final class WaitingVideo extends TextureView implements TextureView.SurfaceTextureListener {
    private final Object lock = new Object();
    private Surface surface;
    private MediaPlayer player;
    private boolean wanted;

    WaitingVideo(Context context) {
        super(context);
        setOpaque(false);
        setAlpha(0);
        setSurfaceTextureListener(this);
    }

    void start() {
        synchronized (lock) {
            wanted = true;
            if (surface == null || player != null) return;
            MediaPlayer p = new MediaPlayer();
            try (AssetFileDescriptor f = getResources().openRawResourceFd(R.raw.waiting)) {
                p.setDataSource(f.getFileDescriptor(), f.getStartOffset(), f.getLength());
                p.setSurface(surface);
                p.setLooping(true);
                p.setOnPreparedListener(MediaPlayer::start);
                p.setOnInfoListener((m, what, extra) -> {
                    if (what == MediaPlayer.MEDIA_INFO_VIDEO_RENDERING_START) setAlpha(1);
                    return false;
                });
                p.setOnErrorListener((m, what, extra) -> {
                    Log.w("Edna", "waiting video " + what + " " + extra);
                    setAlpha(0);
                    return true;
                });
                p.prepareAsync();
                player = p;
            } catch (IOException | IllegalStateException e) {
                Log.w("Edna", "waiting video", e);
                p.release();
            }
        }
    }

    /** Any thread. When this returns the hardware decoder is free for a stream. */
    void stop() {
        synchronized (lock) {
            wanted = false;
            if (player != null) player.release();
            player = null;
        }
    }

    @Override
    public void onSurfaceTextureAvailable(SurfaceTexture texture, int w, int h) {
        boolean go;
        synchronized (lock) {
            surface = new Surface(texture);
            go = wanted;
        }
        if (go) start();
    }

    @Override
    public boolean onSurfaceTextureDestroyed(SurfaceTexture texture) {
        synchronized (lock) {
            boolean again = wanted;
            stop();
            wanted = again;
            surface.release();
            surface = null;
        }
        setAlpha(0);
        return true;
    }

    @Override public void onSurfaceTextureSizeChanged(SurfaceTexture texture, int w, int h) { }
    @Override public void onSurfaceTextureUpdated(SurfaceTexture texture) { }
}
