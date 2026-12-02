package com.nocudo.astro.audio

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import android.util.Log
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.max
import kotlin.math.sqrt

/**
 * 100% offline Spanish command capturer powered by the bundled Vosk model + AudioRecord.
 * Guarantees opening local apps works with zero internet connectivity.
 */
class VoskCommandCapturer {
    private val mainHandler = Handler(Looper.getMainLooper())
    private val cancelled = AtomicBoolean(false)
    private var workerThread: Thread? = null

    companion object {
        private const val TAG = "AstroOfflineCapture"
        private const val SAMPLE_RATE = 16000
        private const val CHUNK_SAMPLES = 1600 // 100ms frames
    }

    @SuppressLint("MissingPermission")
    fun start(
        model: Model,
        onRms: (Float) -> Unit,
        onPartial: (String) -> Unit,
        onResult: (String) -> Unit,
        onError: (String) -> Unit,
    ) {
        cancel()
        cancelled.set(false)

        val thread = Thread({
            var recorder: AudioRecord? = null
            var rec: Recognizer? = null
            var deliveredResult: String? = null
            var deliveredError: String? = null

            try {
                val minBuf = AudioRecord.getMinBufferSize(
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                )
                val bufSize = maxOf(minBuf * 2, CHUNK_SAMPLES * 2 * 4)
                val ar = AudioRecord(
                    MediaRecorder.AudioSource.VOICE_RECOGNITION,
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufSize,
                )
                if (ar.state != AudioRecord.STATE_INITIALIZED) {
                    ar.release()
                    deliveredError = "Error de micrófono offline"
                    return@Thread
                }
                recorder = ar
                rec = Recognizer(model, SAMPLE_RATE.toFloat())
                ar.startRecording()

                val chunk = ShortArray(CHUNK_SAMPLES)
                val startMs = System.currentTimeMillis()
                var lastVoiceMs = startMs
                var speechStarted = false
                var baselineFrames = 0
                var baselineSum = 0f
                var noiseFloor = 180f

                val finalizedSegments = ArrayList<String>()
                var lastPartial = ""
                var lastEmitted = ""
                var gotFinalSegment = false

                while (!cancelled.get()) {
                    val read = ar.read(chunk, 0, chunk.size)
                    val now = System.currentTimeMillis()
                    if (read <= 0) {
                        if (now - startMs >= 5500L && !speechStarted) break
                        Thread.sleep(25L)
                        continue
                    }

                    val rms = computeRms(chunk, read)
                    val rmsNorm = (rms / 3500f).coerceIn(0.04f, 1f)
                    mainHandler.post { onRms(rmsNorm) }

                    if (baselineFrames < 3) {
                        baselineSum += rms
                        baselineFrames += 1
                        if (baselineFrames == 3) {
                            noiseFloor = (baselineSum / 3f).coerceIn(90f, 900f)
                        }
                    }

                    val speechThreshold = max(noiseFloor * 2.1f, 240f)
                    if (rms >= speechThreshold) {
                        speechStarted = true
                        lastVoiceMs = now
                    }

                    if (rec.acceptWaveForm(chunk, read)) {
                        val seg = extractField(rec.result, "text")
                        if (seg.isNotBlank()) {
                            finalizedSegments.add(seg)
                            gotFinalSegment = true
                            speechStarted = true
                            lastVoiceMs = now
                        }
                        lastPartial = ""
                    } else {
                        val p = extractField(rec.partialResult, "partial")
                        if (p.isNotBlank()) {
                            speechStarted = true
                            lastVoiceMs = now
                            lastPartial = p
                        }
                    }

                    val combined = buildCombined(finalizedSegments, lastPartial)
                    if (combined.isNotBlank() && combined != lastEmitted) {
                        lastEmitted = combined
                        mainHandler.post { onPartial(combined) }
                    }

                    val elapsed = now - startMs
                    if (!speechStarted) {
                        if (elapsed >= 5500L) break
                    } else {
                        val silenceMs = now - lastVoiceMs
                        if (silenceMs >= 1150L || (gotFinalSegment && silenceMs >= 450L) || elapsed >= 10_000L) {
                            break
                        }
                    }
                }

                if (!cancelled.get()) {
                    val tail = extractField(rec.finalResult, "text")
                    val finalList = ArrayList(finalizedSegments)
                    if (tail.isNotBlank()) {
                        finalList.add(tail)
                    } else if (lastPartial.isNotBlank()) {
                        finalList.add(lastPartial)
                    }
                    val full = finalList.joinToString(" ").replace(Regex("""\s+"""), " ").trim()
                    if (full.isBlank()) {
                        deliveredError = "No te escuché"
                    } else {
                        deliveredResult = full
                    }
                }
            } catch (_: InterruptedException) {
                // Cancelled cleanly
            } catch (exc: Exception) {
                Log.w(TAG, "Offline capture failed", exc)
                if (!cancelled.get()) {
                    deliveredError = "Error captura offline"
                }
            } finally {
                // Release hardware mic BEFORE notifying caller so passive wake loop can resume cleanly
                try {
                    recorder?.let { ar ->
                        if (ar.recordingState == AudioRecord.RECORDSTATE_RECORDING) ar.stop()
                        ar.release()
                    }
                } catch (_: Exception) {
                }
                try {
                    rec?.close()
                } catch (_: Exception) {
                }

                if (!cancelled.get()) {
                    val res = deliveredResult
                    val err = deliveredError
                    when {
                        res != null -> mainHandler.post { onResult(res) }
                        err != null -> mainHandler.post { onError(err) }
                    }
                }
            }
        }, "AstroOfflineCmdCapture").apply { isDaemon = true }

        workerThread = thread
        thread.start()
    }

    fun cancel() {
        cancelled.set(true)
        workerThread?.interrupt()
        workerThread = null
    }

    private fun computeRms(samples: ShortArray, len: Int): Float {
        if (len <= 0) return 0f
        var sumSq = 0.0
        for (i in 0 until len) {
            val v = samples[i].toDouble()
            sumSq += v * v
        }
        return sqrt(sumSq / len).toFloat()
    }

    private fun extractField(rawJson: String?, key: String): String {
        if (rawJson.isNullOrBlank()) return ""
        return runCatching { JSONObject(rawJson).optString(key, "").trim() }.getOrDefault("")
    }

    private fun buildCombined(segments: List<String>, partial: String): String {
        val parts = if (partial.isNotBlank()) segments + partial else segments
        return parts.joinToString(" ").replace(Regex("""\s+"""), " ").trim()
    }
}
