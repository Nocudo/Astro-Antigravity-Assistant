package com.nocudo.astro.overlay

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.PixelFormat
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.util.Log
import android.view.Gravity
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.view.animation.DecelerateInterpolator
import android.widget.TextView
import com.nocudo.astro.R
import kotlin.math.abs

/**
 * Manages two global WindowManager overlays (only when SYSTEM_ALERT_WINDOW is granted):
 * 1) Gemini-style bottom overlay sheet that slides up when user calls "Astro" anywhere on screen
 * 2) Optional draggable 56dp floating Astro Orb icon
 */
class AstroOverlayController(
    private val context: Context,
    private val onTapOrb: () -> Unit,
    private val onCancelSheet: () -> Unit,
    private val onSwitchNode: () -> String,
    private val onQuickStatus: () -> Unit,
) {
    private val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private val mainHandler = Handler(Looper.getMainLooper())

    private var sheetView: View? = null
    private var sheetHeader: TextView? = null
    private var sheetTranscript: TextView? = null
    private var sheetNodeBadge: TextView? = null
    private var sheetChipSwitch: TextView? = null
    private var sheetWaveform: WaveformView? = null
    private var dismissRunnable: Runnable? = null

    private var orbView: OrbView? = null
    private var orbParams: WindowManager.LayoutParams? = null

    companion object {
        private const val TAG = "AstroOverlay"
    }

    fun canDrawOverlays(): Boolean = Settings.canDrawOverlays(context)

    fun showGeminiSheet(nodeLabel: String, header: String = "Astro escuchando...", promptHint: String? = null) {
        mainHandler.post {
            if (!canDrawOverlays()) return@post
            cancelAutoDismiss()

            if (sheetView == null) {
                val view = LayoutInflater.from(context).inflate(R.layout.overlay_gemini_sheet, null)
                sheetHeader = view.findViewById(R.id.sheetHeaderLabel)
                sheetTranscript = view.findViewById(R.id.sheetTranscriptText)
                sheetNodeBadge = view.findViewById(R.id.sheetNodeBadge)
                sheetChipSwitch = view.findViewById(R.id.chipSwitchNode)
                sheetWaveform = view.findViewById(R.id.sheetWaveform)

                view.findViewById<TextView>(R.id.chipCancel).setOnClickListener {
                    onCancelSheet()
                    hideGeminiSheet()
                }
                view.findViewById<TextView>(R.id.chipStatus).setOnClickListener {
                    onQuickStatus()
                }
                sheetChipSwitch?.setOnClickListener {
                    val next = onSwitchNode()
                    sheetNodeBadge?.text = next
                    sheetChipSwitch?.text = "PC: $next"
                }

                val lp = WindowManager.LayoutParams(
                    WindowManager.LayoutParams.MATCH_PARENT,
                    WindowManager.LayoutParams.WRAP_CONTENT,
                    WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                    WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                        WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                    PixelFormat.TRANSLUCENT,
                ).apply {
                    gravity = Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
                }

                try {
                    wm.addView(view, lp)
                    sheetView = view
                    val card = view.findViewById<View>(R.id.sheetCard)
                    card.translationY = 260f
                    card.alpha = 0f
                    card.animate()
                        .translationY(0f)
                        .alpha(1f)
                        .setDuration(220L)
                        .setInterpolator(DecelerateInterpolator())
                        .start()
                } catch (exc: Exception) {
                    Log.w(TAG, "Failed adding Gemini sheet overlay", exc)
                    sheetView = null
                }
            }

            sheetHeader?.text = header
            sheetNodeBadge?.text = nodeLabel
            sheetChipSwitch?.text = "PC: $nodeLabel"
            sheetTranscript?.text = promptHint ?: "Di «abre YouTube», «pon música» o una tarea para Antigravity..."
            sheetTranscript?.setTextColor(0xFF94A3B8.toInt())
            sheetWaveform?.visibility = View.VISIBLE
            sheetWaveform?.setLevel(0.18f, isActive = true)
            orbView?.setVisualState(OrbView.VisualState.LISTENING)
        }
    }

    fun updateTranscript(text: String, isPartial: Boolean) {
        mainHandler.post {
            sheetTranscript?.text = text
            sheetTranscript?.setTextColor(if (isPartial) 0xFFE2E8F0.toInt() else 0xFFFFFFFF.toInt())
        }
    }

    fun updateWaveform(rmsNorm: Float) {
        mainHandler.post {
            sheetWaveform?.setLevel(rmsNorm, isActive = true)
        }
    }

    fun showResultAndAutoClose(header: String, body: String, isSuccess: Boolean, delayMs: Long = 2200L) {
        mainHandler.post {
            sheetHeader?.text = header
            sheetTranscript?.text = body
            sheetTranscript?.setTextColor(if (isSuccess) 0xFF34D399.toInt() else 0xFFFBBF24.toInt())
            sheetWaveform?.setLevel(0f, isActive = false)
            orbView?.setVisualState(if (isSuccess) OrbView.VisualState.DONE else OrbView.VisualState.WARN)

            cancelAutoDismiss()
            val run = Runnable {
                hideGeminiSheet()
                orbView?.setVisualState(OrbView.VisualState.READY)
            }
            dismissRunnable = run
            mainHandler.postDelayed(run, delayMs)
        }
    }

    fun hideGeminiSheet() {
        mainHandler.post {
            cancelAutoDismiss()
            val view = sheetView ?: return@post
            sheetView = null
            sheetHeader = null
            sheetTranscript = null
            sheetNodeBadge = null
            sheetChipSwitch = null
            sheetWaveform = null
            try {
                wm.removeViewImmediate(view)
            } catch (_: Exception) {
                // Already detached
            }
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    fun setOrbVisible(visible: Boolean) {
        mainHandler.post {
            if (!visible || !canDrawOverlays()) {
                orbView?.let { v ->
                    try {
                        wm.removeViewImmediate(v)
                    } catch (_: Exception) {
                    }
                }
                orbView = null
                orbParams = null
                return@post
            }
            if (orbView != null) return@post

            val density = context.resources.displayMetrics.density
            val sizePx = (56f * density).toInt()
            val screenW = context.resources.displayMetrics.widthPixels

            val orb = OrbView(context)
            val params = WindowManager.LayoutParams(
                sizePx,
                sizePx,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
                PixelFormat.TRANSLUCENT,
            ).apply {
                gravity = Gravity.TOP or Gravity.START
                x = screenW - sizePx - (12f * density).toInt()
                y = (220f * density).toInt()
            }

            var startX = 0
            var startY = 0
            var touchX = 0f
            var touchY = 0f
            var moved = false

            orb.setOnTouchListener { _, ev ->
                when (ev.action) {
                    MotionEvent.ACTION_DOWN -> {
                        startX = params.x
                        startY = params.y
                        touchX = ev.rawX
                        touchY = ev.rawY
                        moved = false
                        true
                    }
                    MotionEvent.ACTION_MOVE -> {
                        val dx = (ev.rawX - touchX).toInt()
                        val dy = (ev.rawY - touchY).toInt()
                        if (abs(dx) > 10 || abs(dy) > 10) moved = true
                        if (moved) {
                            params.x = startX + dx
                            params.y = startY + dy
                            try {
                                wm.updateViewLayout(orb, params)
                            } catch (_: Exception) {
                            }
                        }
                        true
                    }
                    MotionEvent.ACTION_UP -> {
                        if (!moved) {
                            onTapOrb()
                        } else {
                            val mid = params.x + sizePx / 2
                            params.x = if (mid > screenW / 2) screenW - sizePx - (10f * density).toInt() else (10f * density).toInt()
                            try {
                                wm.updateViewLayout(orb, params)
                            } catch (_: Exception) {
                            }
                        }
                        true
                    }
                    else -> false
                }
            }

            try {
                wm.addView(orb, params)
                orbView = orb
                orbParams = params
            } catch (exc: Exception) {
                Log.w(TAG, "Failed creating Orb overlay", exc)
            }
        }
    }

    fun setOrbState(state: OrbView.VisualState) {
        mainHandler.post { orbView?.setVisualState(state) }
    }

    private fun cancelAutoDismiss() {
        dismissRunnable?.let { mainHandler.removeCallbacks(it) }
        dismissRunnable = null
    }
}
