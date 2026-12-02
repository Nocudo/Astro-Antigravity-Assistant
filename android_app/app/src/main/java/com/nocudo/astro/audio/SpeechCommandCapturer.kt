package com.nocudo.astro.audio

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log

/**
 * Captures the spoken command right after Astro wakes up using Android's native SpeechRecognizer
 * (main-thread bound per Android API contract) with live RMS waveform and partial results.
 */
class SpeechCommandCapturer(private val context: Context) {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var timeoutRunnable: Runnable? = null
    private var active = false

    companion object {
        private const val TAG = "AstroSpeechCapture"
    }

    fun start(
        language: String = "es-CO",
        onRms: (Float) -> Unit,
        onPartial: (String) -> Unit,
        onResult: (String) -> Unit,
        onError: (String) -> Unit,
    ) {
        mainHandler.post {
            stopInternal()
            if (!SpeechRecognizer.isRecognitionAvailable(context)) {
                onError("Reconocimiento de voz del sistema no disponible")
                return@post
            }

            val sr = SpeechRecognizer.createSpeechRecognizer(context.applicationContext)
            recognizer = sr
            active = true

            val watchTimeout = Runnable {
                if (active) {
                    active = false
                    stopInternal()
                    onError("No te escuché")
                }
            }
            timeoutRunnable = watchTimeout
            mainHandler.postDelayed(watchTimeout, 12_000L)

            sr.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {}
                override fun onBeginningOfSpeech() {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEvent(eventType: Int, params: Bundle?) {}
                override fun onEndOfSpeech() {}

                override fun onRmsChanged(rmsdB: Float) {
                    val norm = ((rmsdB + 2f) / 12f).coerceIn(0f, 1f)
                    onRms(norm)
                }

                override fun onPartialResults(partialResults: Bundle?) {
                    val text = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                    if (!text.isNullOrBlank()) {
                        onPartial(text.trim())
                    }
                }

                override fun onResults(results: Bundle?) {
                    if (!active) return
                    active = false
                    cancelTimeout()
                    val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty().trim()
                    stopInternal()
                    if (text.isBlank()) onError("No te escuché") else onResult(text)
                }

                override fun onError(error: Int) {
                    if (!active) return
                    active = false
                    cancelTimeout()
                    stopInternal()
                    Log.w(TAG, "SpeechRecognizer error code=$error")
                    val msg = when (error) {
                        SpeechRecognizer.ERROR_NO_MATCH,
                        SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "No te escuché"
                        SpeechRecognizer.ERROR_AUDIO -> "Error de micrófono"
                        SpeechRecognizer.ERROR_NETWORK,
                        SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "Sin conexión para dictado"
                        else -> "No entendí el audio ($error)"
                    }
                    onError(msg)
                }
            })

            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
                putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1150L)
                putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 1000L)
            }
            sr.startListening(intent)
        }
    }

    fun cancel() {
        mainHandler.post {
            active = false
            cancelTimeout()
            stopInternal()
        }
    }

    private fun cancelTimeout() {
        timeoutRunnable?.let { mainHandler.removeCallbacks(it) }
        timeoutRunnable = null
    }

    private fun stopInternal() {
        try {
            recognizer?.destroy()
        } catch (_: RuntimeException) {
            // Safe cleanup if recognizer already torn down
        }
        recognizer = null
    }
}
