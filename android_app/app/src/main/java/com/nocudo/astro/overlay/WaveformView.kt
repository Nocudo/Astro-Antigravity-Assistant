package com.nocudo.astro.overlay

import android.content.Context
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Shader
import android.util.AttributeSet
import android.view.View
import kotlin.math.max
import kotlin.math.sin

/** Smooth Gemini-style gradient equalizer bars driven by live microphone RMS. */
class WaveformView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
) : View(context, attrs) {

    private val barCount = 18
    private val barLevels = FloatArray(barCount) { 0.12f }
    private val rect = RectF()
    private var phase = 0f
    private var targetLevel = 0.08f
    private var active = false

    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        if (w > 0) {
            paint.shader = LinearGradient(
                0f, 0f, w.toFloat(), 0f,
                intArrayOf(0xFF22D3EE.toInt(), 0xFF38BDF8.toInt(), 0xFFA78BFA.toInt(), 0xFF34D399.toInt()),
                null,
                Shader.TileMode.CLAMP,
            )
        }
    }

    fun setLevel(rmsNorm: Float, isActive: Boolean = true) {
        targetLevel = rmsNorm.coerceIn(0f, 1f)
        active = isActive
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return

        phase += 0.24f
        val slotW = w / barCount
        val barW = slotW * 0.48f
        val maxHalfH = h * 0.44f

        for (i in 0 until barCount) {
            val wave = 0.55f + 0.45f * sin(phase + i * 0.65f)
            val centerBias = 1f - kotlin.math.abs(i - (barCount - 1) / 2f) / (barCount * 0.7f)
            val desired = if (active) {
                max(0.14f, (0.20f + targetLevel * 0.95f) * wave * centerBias)
            } else {
                0.10f
            }
            barLevels[i] = barLevels[i] * 0.45f + desired.coerceAtMost(1f) * 0.55f

            val halfH = max(dp(2.5f), barLevels[i] * maxHalfH)
            val cx = i * slotW + slotW / 2f
            val cy = h / 2f
            rect.set(cx - barW / 2f, cy - halfH, cx + barW / 2f, cy + halfH)
            canvas.drawRoundRect(rect, barW / 2f, barW / 2f, paint)
        }

        if (active) {
            postInvalidateOnAnimation()
        }
    }

    private fun dp(v: Float): Float = v * resources.displayMetrics.density
}
