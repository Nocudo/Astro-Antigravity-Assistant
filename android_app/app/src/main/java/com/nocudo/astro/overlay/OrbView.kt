package com.nocudo.astro.overlay

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.view.View

/** Compact 56dp glowing Astro delta orb matching Desktop Astro's floating icon aesthetic. */
class OrbView(context: Context) : View(context) {

    enum class VisualState { READY, LISTENING, PROCESSING, DONE, WARN }

    private var visualState: VisualState = VisualState.READY
    private var spinAngle = 0f

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xEE0B111B.toInt()
        style = Paint.Style.FILL
    }
    private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = dp(2.4f)
    }
    private val deltaPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val corePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val deltaPath = Path()

    fun setVisualState(state: VisualState) {
        visualState = state
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val size = minOf(width, height).toFloat()
        if (size <= 0f) return
        val cx = width / 2f
        val cy = height / 2f
        val radius = size / 2f - dp(2.5f)

        val accent = when (visualState) {
            VisualState.LISTENING -> 0xFF22D3EE.toInt()
            VisualState.PROCESSING -> 0xFFA78BFA.toInt()
            VisualState.DONE -> 0xFF34D399.toInt()
            VisualState.WARN -> 0xFFFBBF24.toInt()
            VisualState.READY -> 0xFF38BDF8.toInt()
        }

        bgPaint.color = if (visualState == VisualState.LISTENING) 0xF2102438.toInt() else 0xEE0B111B.toInt()
        canvas.drawCircle(cx, cy, radius, bgPaint)

        borderPaint.color = accent
        canvas.drawCircle(cx, cy, radius, borderPaint)

        if (visualState == VisualState.LISTENING || visualState == VisualState.PROCESSING) {
            spinAngle = (spinAngle + 8f) % 360f
            borderPaint.alpha = 110
            canvas.drawArc(
                cx - radius + dp(3f),
                cy - radius + dp(3f),
                cx + radius - dp(3f),
                cy + radius - dp(3f),
                spinAngle,
                110f,
                false,
                borderPaint,
            )
            borderPaint.alpha = 255
            postInvalidateOnAnimation()
        }

        val scale = size / 24f
        deltaPath.reset()
        deltaPath.moveTo(12f * scale, 5.2f * scale)
        deltaPath.lineTo(18.6f * scale, 18.0f * scale)
        deltaPath.lineTo(15.5f * scale, 18.0f * scale)
        deltaPath.lineTo(12f * scale, 11.1f * scale)
        deltaPath.lineTo(8.5f * scale, 18.0f * scale)
        deltaPath.lineTo(5.4f * scale, 18.0f * scale)
        deltaPath.close()

        deltaPaint.color = accent
        canvas.drawPath(deltaPath, deltaPaint)

        corePaint.color = if (visualState == VisualState.WARN) 0xFFFBBF24.toInt() else 0xFF34D399.toInt()
        canvas.drawCircle(12f * scale, 16.5f * scale, 1.85f * scale, corePaint)
    }

    private fun dp(v: Float): Float = v * resources.displayMetrics.density
}
