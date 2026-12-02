package com.nocudo.astro.audio

import android.content.Context
import android.media.AudioAttributes
import android.media.SoundPool
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import com.nocudo.astro.R

/** Crisp non-blocking chimes & subtle haptic feedback matching Desktop Astro. */
class SoundEffects(context: Context) {
    private val appCtx = context.applicationContext
    private val soundPool: SoundPool
    private val wakeId: Int
    private val sentId: Int
    private val cancelId: Int

    init {
        val attrs = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
            .build()
        soundPool = SoundPool.Builder()
            .setMaxStreams(3)
            .setAudioAttributes(attrs)
            .build()
        wakeId = soundPool.load(appCtx, R.raw.wake_chime, 1)
        sentId = soundPool.load(appCtx, R.raw.sent_chime, 1)
        cancelId = soundPool.load(appCtx, R.raw.cancel_chime, 1)
    }

    fun playWake(haptic: Boolean = true) {
        soundPool.play(wakeId, 0.9f, 0.9f, 1, 0, 1.0f)
        if (haptic) pulseHaptic(32L)
    }

    fun playSent() {
        soundPool.play(sentId, 0.85f, 0.85f, 1, 0, 1.0f)
        pulseHaptic(18L)
    }

    fun playCancel() {
        soundPool.play(cancelId, 0.8f, 0.8f, 1, 0, 1.0f)
    }

    @Suppress("DEPRECATION")
    private fun pulseHaptic(durationMs: Long) {
        try {
            val vibrator = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                appCtx.getSystemService(VibratorManager::class.java)?.defaultVibrator
            } else {
                appCtx.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
            }
            vibrator?.vibrate(VibrationEffect.createOneShot(durationMs, VibrationEffect.DEFAULT_AMPLITUDE))
        } catch (_: SecurityException) {
            // VIBRATE missing in unexpected test environment
        }
    }

    fun release() {
        soundPool.release()
    }
}
