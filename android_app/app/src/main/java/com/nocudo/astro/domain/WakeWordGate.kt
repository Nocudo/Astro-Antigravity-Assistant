package com.nocudo.astro.domain

import org.json.JSONObject
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/** Result of evaluating a Stage-2 acoustic & open-vocabulary wake-word candidate. */
sealed class WakeDecision {
    data class Confirmed(val reason: String, val peakRms: Float, val noiseFloor: Float) : WakeDecision()
    data class Rejected(val reason: String, val peakRms: Float, val noiseFloor: Float) : WakeDecision()
}

/**
 * Pure Kotlin 2-stage noise-robust wake-word gate mirroring Desktop Astro's calibrated logic:
 * - Rolling 40-frame 15th-percentile ambient noise floor
 * - 16-frame peak RMS window matching Vosk endpoint lag
 * - Iterative radix-2 FFT spectral energy gate in human voice band (120-3800 Hz)
 * - Soft normalization for hot/clipped mics + Stage-2 homophone/clipped rescue after Stage-1 decoy victory
 */
class WakeWordGate(
    private val wakeWord: String = "astro",
    private val sampleRate: Int = 16000,
    private val frameSize: Int = 1600,
) {
    companion object {
        val WAKE_PREFIXES = setOf("oye", "hey", "hola", "ok", "okay")
        val HOMOPHONE_RESCUES = setOf("atroz", "atras", "hazlo")

        val WAKE_DECOY_WORDS = listOf(
            "rastro", "maestro", "castro", "patron", "patrón", "barato", "pasto", "gasto", "basto",
            "nuestro", "vuestro", "cuatro", "otro", "otra", "otros", "centro", "dentro", "contra",
            "extra", "entre", "esto", "esta", "este", "estos", "hasta", "hazlo", "atras", "atrás",
            "hacia", "asi", "así", "aqui", "aquí", "paso", "caso", "brazo", "plazo", "plato",
            "rato", "gato", "pato", "trato", "cuarto", "parte", "arte", "tarde", "auto", "alto",
            "salto", "mas", "más", "pero", "como", "para", "todo", "nada", "algo", "ahora",
            "bueno", "mira", "escucha", "musica", "música", "hola", "oye", "hey", "ok", "que",
            "con", "por", "los", "las", "una", "uno", "del", "sin", "son", "hay",
        )
    }

    private val ambientRms = ArrayDeque<Float>(42)
    private val recentRms = ArrayDeque<Float>(18)
    private val wakeRing = ArrayDeque<ShortArray>(18)

    var noiseFloor: Float = 0.008f
        private set

    var peakRecentRms: Float = 0.0f
        private set

    fun pushFrame(chunk: ShortArray) {
        val rms = frameRms(chunk)
        ambientRms.addLast(rms)
        if (ambientRms.size > 40) ambientRms.removeFirst()

        noiseFloor = if (ambientRms.size >= 5) {
            val sorted = ambientRms.sorted()
            val idx = ((sorted.size - 1) * 0.15f).toInt().coerceIn(0, sorted.lastIndex)
            sorted[idx].coerceIn(0.005f, 0.045f)
        } else {
            (0.9f * noiseFloor + 0.1f * rms).coerceIn(0.005f, 0.045f)
        }

        recentRms.addLast(rms)
        if (recentRms.size > 16) recentRms.removeFirst()
        peakRecentRms = recentRms.maxOrNull() ?: rms

        wakeRing.addLast(chunk.copyOf())
        if (wakeRing.size > 16) wakeRing.removeFirst()
    }

    fun clearRing() {
        wakeRing.clear()
        recentRms.clear()
        peakRecentRms = 0f
    }

    fun ringSamples(): ShortArray {
        val total = wakeRing.sumOf { it.size }
        val out = ShortArray(total)
        var offset = 0
        for (c in wakeRing) {
            c.copyInto(out, offset)
            offset += c.size
        }
        return out
    }

    fun wakeRmsThreshold(floor: Float = noiseFloor): Float = max(0.012f, floor * 1.45f + 0.005f)

    fun partialRmsThreshold(floor: Float = noiseFloor): Float = max(0.014f, floor * 1.55f + 0.005f)

    fun heardWakeWord(text: String): Boolean {
        val tokens = text.trim().lowercase().split(Regex("""\s+""")).filter { it.isNotEmpty() }
        return wakeWord in tokens
    }

    fun stage1FinalConfidence(jsonText: String, peakRms: Float = peakRecentRms, floor: Float = noiseFloor): Float {
        if (peakRms < wakeRmsThreshold(floor)) return 0f
        val root = runCatching { JSONObject(jsonText) }.getOrNull() ?: return 0f
        val words = root.optJSONArray("result")
        if (words == null || words.length() == 0) {
            return if (heardWakeWord(root.optString("text", ""))) 0.80f else 0f
        }
        for (i in 0 until words.length()) {
            val item = words.optJSONObject(i) ?: continue
            val w = item.optString("word", "").trim().lowercase()
            if (w != wakeWord) continue
            val conf = item.optDouble("conf", 0.0).toFloat()
            val hasPrefix = i > 0 &&
                (words.optJSONObject(i - 1)?.optString("word", "")?.trim()?.lowercase() in WAKE_PREFIXES)
            val minConf = if (hasPrefix) 0.55f else 0.68f
            if (conf >= minConf) return conf
        }
        return 0f
    }

    fun evaluateStage2(
        openResultJson: String,
        samples: ShortArray,
        requirePrefix: Boolean,
        s1Conf: Float,
        floor: Float = noiseFloor,
    ): WakeDecision {
        if (samples.size < 1600) {
            return WakeDecision.Rejected("too_short", 0f, floor)
        }
        val peakRms = peakFrameRms(samples, frameSize)
        if (peakRms < wakeRmsThreshold(floor)) {
            return WakeDecision.Rejected("low_rms:${"%.4f".format(peakRms)}", peakRms, floor)
        }

        val bandRatio = speechBandRatio(samples, sampleRate)
        if (bandRatio < 0.35f) {
            return WakeDecision.Rejected("non_speech_band:${"%.2f".format(bandRatio)}", peakRms, floor)
        }

        val root = runCatching { JSONObject(openResultJson) }.getOrNull()
            ?: return WakeDecision.Rejected("bad_json", peakRms, floor)
        val fullText = root.optString("text", "").trim()
        val words = root.optJSONArray("result")
        val wordList = mutableListOf<String>()

        if (words != null) {
            for (i in 0 until words.length()) {
                val w = words.optJSONObject(i)?.optString("word", "")?.trim()?.lowercase().orEmpty()
                if (w.isNotEmpty()) wordList.add(w)
            }
            for (i in 0 until words.length()) {
                val item = words.optJSONObject(i) ?: continue
                val word = item.optString("word", "").trim().lowercase()
                if (word != wakeWord && word != "${wakeWord}s") continue
                val conf = item.optDouble("conf", 0.0).toFloat()
                val dur = item.optDouble("end", 0.0) - item.optDouble("start", 0.0)
                if (dur < 0.12 || dur > 1.40) continue

                var hasPrefix = false
                if (i > 0) {
                    val prev = words.optJSONObject(i - 1)
                    val prevWord = prev?.optString("word", "")?.trim()?.lowercase().orEmpty()
                    val gap = item.optDouble("start", 0.0) - (prev?.optDouble("end", 0.0) ?: 0.0)
                    if (prevWord in WAKE_PREFIXES && gap in -0.1..0.55) {
                        hasPrefix = true
                    }
                }
                if (requirePrefix && !hasPrefix) continue

                if (conf >= 0.35f) {
                    return WakeDecision.Confirmed(
                        "$fullText (conf=${"%.2f".format(conf)}, band=${"%.2f".format(bandRatio)})",
                        peakRms,
                        floor,
                    )
                }
                if (!requirePrefix && wakeWord == "astro" && s1Conf >= 0.88f) {
                    return WakeDecision.Confirmed(
                        "$fullText (s1_rescue=${"%.2f".format(s1Conf)})",
                        peakRms,
                        floor,
                    )
                }
                return WakeDecision.Rejected("low_conf:$fullText:${"%.2f".format(conf)}", peakRms, floor)
            }
        }

        if (!requirePrefix && wakeWord == "astro" && s1Conf >= 0.88f && wordList.size <= 2) {
            val normalizedTokens = wordList.map { it.replace('á', 'a') }.toSet()
            if (peakRms >= max(0.040f, floor * 1.8f) && normalizedTokens.any { it in HOMOPHONE_RESCUES }) {
                return WakeDecision.Confirmed("homophone->astro ($fullText)", peakRms, floor)
            }
            if (peakRms >= 0.22f && s1Conf >= 0.92f && (wordList.isEmpty() || wordList.all { it == "cuatro" })) {
                return WakeDecision.Confirmed("clipped->astro ($fullText)", peakRms, floor)
            }
        }

        return WakeDecision.Rejected("no_wake_in_open:$fullText", peakRms, floor)
    }

    fun normalizeForOpenVocab(samples: ShortArray): ShortArray {
        val peak = peakFrameRms(samples, frameSize)
        if (peak <= 0.18f) return samples
        val gain = 0.12f / peak
        return ShortArray(samples.size) { i ->
            (samples[i] * gain).toInt().coerceIn(-32768, 32767).toShort()
        }
    }

    fun frameRms(samples: ShortArray): Float {
        if (samples.isEmpty()) return 0f
        var sumSq = 0.0
        for (s in samples) {
            val f = s / 32768.0
            sumSq += f * f
        }
        return sqrt(sumSq / samples.size).toFloat()
    }

    fun peakFrameRms(samples: ShortArray, blockLen: Int = frameSize): Float {
        if (samples.isEmpty()) return 0f
        if (samples.size <= blockLen) return frameRms(samples)
        var maxRms = 0f
        var offset = 0
        while (offset + blockLen <= samples.size) {
            var sumSq = 0.0
            for (i in offset until offset + blockLen) {
                val f = samples[i] / 32768.0
                sumSq += f * f
            }
            val rms = sqrt(sumSq / blockLen).toFloat()
            if (rms > maxRms) maxRms = rms
            offset += blockLen
        }
        return maxRms
    }

    fun speechBandRatio(samples: ShortArray, sr: Int = sampleRate): Float {
        if (samples.size < 320) return 0f
        // Downsample or window up to 4096 samples around loudest region for fast O(N log N) FFT
        val fftSize = 2048
        val window = FloatArray(fftSize)
        val start = max(0, (samples.size - fftSize) / 2)
        val count = min(fftSize, samples.size - start)
        var mean = 0.0
        for (i in 0 until count) mean += samples[start + i] / 32768.0
        mean /= count
        for (i in 0 until count) {
            val hann = 0.5 * (1.0 - cos(2.0 * PI * i / max(1, count - 1)))
            window[i] = ((samples[start + i] / 32768.0 - mean) * hann).toFloat()
        }

        val imag = FloatArray(fftSize)
        fftRadix2(window, imag)

        var total = 0.0
        var speech = 0.0
        val half = fftSize / 2
        val df = sr.toDouble() / fftSize
        for (k in 1..half) {
            val power = window[k].toDouble() * window[k] + imag[k].toDouble() * imag[k]
            total += power
            val freq = k * df
            if (freq in 120.0..3800.0) {
                speech += power
            }
        }
        if (total <= 1e-12) return 0f
        return (speech / total).toFloat()
    }

    private fun fftRadix2(real: FloatArray, imag: FloatArray) {
        val n = real.size
        var j = 0
        for (i in 1 until n) {
            var bit = n shr 1
            while (j and bit != 0) {
                j = j xor bit
                bit = bit shr 1
            }
            j = j xor bit
            if (i < j) {
                val tr = real[i]; real[i] = real[j]; real[j] = tr
                val ti = imag[i]; imag[i] = imag[j]; imag[j] = ti
            }
        }
        var len = 2
        while (len <= n) {
            val ang = -2.0 * PI / len
            val wLenR = cos(ang)
            val wLenI = sin(ang)
            var i = 0
            while (i < n) {
                var wR = 1.0
                var wI = 0.0
                val half = len shr 1
                for (k in 0 until half) {
                    val uR = real[i + k].toDouble()
                    val uI = imag[i + k].toDouble()
                    val vR = real[i + k + half] * wR - imag[i + k + half] * wI
                    val vI = real[i + k + half] * wI + imag[i + k + half] * wR
                    real[i + k] = (uR + vR).toFloat()
                    imag[i + k] = (uI + vI).toFloat()
                    real[i + k + half] = (uR - vR).toFloat()
                    imag[i + k + half] = (uI - vI).toFloat()
                    val nextWR = wR * wLenR - wI * wLenI
                    wI = wR * wLenI + wI * wLenR
                    wR = nextWR
                }
                i += len
            }
            len = len shl 1
        }
    }
}
