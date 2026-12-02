package com.nocudo.astro.assist

import android.app.Activity
import android.app.KeyguardManager
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.LayoutInflater
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.TextView
import com.nocudo.astro.R
import com.nocudo.astro.audio.AstroWakeService
import com.nocudo.astro.overlay.WaveformView

/**
 * Dual-purpose entry & lock-screen host:
 * 1) Standard ASSIST/VOICE_COMMAND while unlocked -> triggers WakeService overlay and finishes immediately.
 * 2) Lock-screen / screen-off mode -> stays above keyguard (showWhenLocked + turnScreenOn) showing the
 *    minimal Gemini sheet and dismissing keyguard cleanly when launching a native app.
 */
class AstroAssistActivity : Activity(), AstroWakeService.LockSheetBridge {

    companion object {
        const val EXTRA_LOCKSCREEN_HOST = "extra_lockscreen_host"
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private var sheetHeader: TextView? = null
    private var sheetTranscript: TextView? = null
    private var sheetNodeBadge: TextView? = null
    private var sheetWaveform: WaveformView? = null
    private var autoCloseRunnable: Runnable? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val km = getSystemService(KeyguardManager::class.java)
        val isLocked = km?.isKeyguardLocked == true
        val hostLockSheet = intent?.getBooleanExtra(EXTRA_LOCKSCREEN_HOST, false) == true || isLocked

        if (!hostLockSheet) {
            AstroWakeService.startService(applicationContext, triggerListen = true)
            finish()
            overridePendingTransition(0, 0)
            return
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        } else {
            @Suppress("DEPRECATION")
            window.addFlags(
                WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or
                    WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON,
            )
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        val root = FrameLayout(this).apply {
            setBackgroundColor(0x55000000)
            setOnClickListener {
                AstroWakeService.cancelCurrentListen()
                finish()
            }
        }

        val sheet = LayoutInflater.from(this).inflate(R.layout.overlay_gemini_sheet, root, false)
        val lp = FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL,
        )
        root.addView(sheet, lp)
        setContentView(root)

        sheetHeader = sheet.findViewById(R.id.sheetHeaderLabel)
        sheetTranscript = sheet.findViewById(R.id.sheetTranscriptText)
        sheetNodeBadge = sheet.findViewById(R.id.sheetNodeBadge)
        sheetWaveform = sheet.findViewById(R.id.sheetWaveform)

        sheet.findViewById<TextView>(R.id.chipCancel).setOnClickListener {
            AstroWakeService.cancelCurrentListen()
            finish()
        }
        sheet.findViewById<TextView>(R.id.chipStatus).setOnClickListener {
            AstroWakeService.requestQuickStatus()
        }
        sheetNodeBadge?.setOnClickListener {
            val next = AstroWakeService.cycleNode()
            if (next.isNotBlank()) sheetNodeBadge?.text = next
        }

        AstroWakeService.lockSheetBridge = this
        AstroWakeService.replayLockSheetState()

        if (!intent.getBooleanExtra(EXTRA_LOCKSCREEN_HOST, false)) {
            AstroWakeService.startService(applicationContext, triggerListen = true)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        cancelAutoClose()
        AstroWakeService.lockSheetBridge = this
        if (!intent.getBooleanExtra(EXTRA_LOCKSCREEN_HOST, false)) {
            AstroWakeService.startService(applicationContext, triggerListen = true)
        } else {
            AstroWakeService.replayLockSheetState()
        }
    }

    override fun onSheetShow(header: String, node: String, transcript: String) {
        runOnUiThread {
            cancelAutoClose()
            sheetHeader?.text = header
            sheetNodeBadge?.text = node
            sheetTranscript?.text = transcript
            sheetTranscript?.setTextColor(0xFF94A3B8.toInt())
            sheetWaveform?.setLevel(0.18f, isActive = true)
        }
    }

    override fun onSheetTranscript(text: String, isPartial: Boolean) {
        runOnUiThread {
            sheetTranscript?.text = text
            sheetTranscript?.setTextColor(if (isPartial) 0xFFE2E8F0.toInt() else 0xFFFFFFFF.toInt())
        }
    }

    override fun onSheetWaveform(rmsNorm: Float) {
        runOnUiThread {
            sheetWaveform?.setLevel(rmsNorm, isActive = true)
        }
    }

    override fun onSheetResult(header: String, body: String, isSuccess: Boolean, autoCloseMs: Long) {
        runOnUiThread {
            cancelAutoClose()
            sheetHeader?.text = header
            sheetTranscript?.text = body
            sheetTranscript?.setTextColor(if (isSuccess) 0xFF34D399.toInt() else 0xFFFBBF24.toInt())
            sheetWaveform?.setLevel(0f, isActive = false)
            val run = Runnable { finish() }
            autoCloseRunnable = run
            mainHandler.postDelayed(run, autoCloseMs)
        }
    }

    override fun onDismissLockSheet() {
        runOnUiThread {
            cancelAutoClose()
            finish()
        }
    }

    override fun onRequestUnlockThen(action: () -> Unit) {
        runOnUiThread {
            val km = getSystemService(KeyguardManager::class.java)
            if (km?.isKeyguardLocked == true) {
                km.requestDismissKeyguard(
                    this,
                    object : KeyguardManager.KeyguardDismissCallback() {
                        override fun onDismissSucceeded() {
                            runOnUiThread {
                                action()
                                finish()
                            }
                        }

                        override fun onDismissCancelled() {
                            runOnUiThread { finish() }
                        }

                        override fun onDismissError() {
                            runOnUiThread {
                                action()
                                finish()
                            }
                        }
                    },
                )
            } else {
                action()
                finish()
            }
        }
    }

    private fun cancelAutoClose() {
        autoCloseRunnable?.let { mainHandler.removeCallbacks(it) }
        autoCloseRunnable = null
    }

    override fun onDestroy() {
        cancelAutoClose()
        if (AstroWakeService.lockSheetBridge === this) {
            AstroWakeService.lockSheetBridge = null
        }
        super.onDestroy()
    }
}
