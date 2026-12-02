package com.nocudo.astro.audio

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.util.Log
import android.widget.Toast
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.nocudo.astro.R
import com.nocudo.astro.data.AstroPrefs
import com.nocudo.astro.domain.RecognitionSummary
import com.nocudo.astro.domain.RecognizedWord
import com.nocudo.astro.domain.TargetNode
import com.nocudo.astro.domain.VoiceCommand
import com.nocudo.astro.domain.VoiceCommandRouter
import com.nocudo.astro.domain.WakeDecision
import com.nocudo.astro.domain.WakeWordGate
import com.nocudo.astro.launcher.AndroidAppLauncher
import com.nocudo.astro.mesh.MeshBridgeClient
import com.nocudo.astro.overlay.AstroOverlayController
import com.nocudo.astro.overlay.OrbView
import com.nocudo.astro.ui.MainActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Always-on Gemini-style foreground service listening locally (100% offline via Vosk) for "Astro",
 * then sliding up the bottom overlay sheet and routing spoken actions cleanly.
 */
class AstroWakeService : Service() {

    companion object {
        private const val TAG = "AstroWakeService"
        private const val CHANNEL_ID = "astro_wake_channel"
        private const val NOTIF_ID = 5765

        const val ACTION_START = "com.nocudo.astro.ACTION_START"
        const val ACTION_STOP = "com.nocudo.astro.ACTION_STOP"
        const val ACTION_TRIGGER_LISTEN = "com.nocudo.astro.ACTION_TRIGGER_LISTEN"
        const val ACTION_REFRESH_CONFIG = "com.nocudo.astro.ACTION_REFRESH_CONFIG"

        @Volatile
        var isRunning: Boolean = false
            private set

        @Volatile
        var statusSummary: String = "Inactivo"
            private set

        fun startService(context: Context, triggerListen: Boolean = false) {
            val intent = Intent(context, AstroWakeService::class.java).apply {
                action = if (triggerListen) ACTION_TRIGGER_LISTEN else ACTION_START
            }
            ContextCompat.startForegroundService(context, intent)
        }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val mainHandler = Handler(Looper.getMainLooper())
    private val activelyCapturing = AtomicBoolean(false)
    private val stopRequested = AtomicBoolean(false)

    private lateinit var prefs: AstroPrefs
    private lateinit var sounds: SoundEffects
    private lateinit var capturer: SpeechCommandCapturer
    private lateinit var appLauncher: AndroidAppLauncher
    private lateinit var meshClient: MeshBridgeClient
    private lateinit var overlay: AstroOverlayController
    private var tts: TextToSpeech? = null
    private var ttsReady = false

    private var voskModel: Model? = null
    private var wakeThread: Thread? = null
    @Volatile
    private var lastWakeTs: Long = 0L

    override fun onCreate() {
        super.onCreate()
        isRunning = true
        statusSummary = "Cargando modelo de voz..."
        prefs = AstroPrefs(this)
        sounds = SoundEffects(this)
        capturer = SpeechCommandCapturer(this)
        appLauncher = AndroidAppLauncher(this)
        meshClient = MeshBridgeClient()

        overlay = AstroOverlayController(
            context = this,
            onTapOrb = { triggerListenSession() },
            onCancelSheet = { cancelActiveCapture() },
            onSwitchNode = {
                val next = if (prefs.defaultNode == "miguel") "miguel2" else "miguel"
                prefs.defaultNode = next
                next
            },
            onQuickStatus = {
                capturer.cancel()
                executeCommand(VoiceCommand.QueryStatus(TargetNode.DEFAULT))
            },
        )

        tts = TextToSpeech(this) { status ->
            if (status == TextToSpeech.SUCCESS) {
                val res = tts?.setLanguage(Locale("es", "CO"))
                if (res == TextToSpeech.LANG_MISSING_DATA || res == TextToSpeech.LANG_NOT_SUPPORTED) {
                    tts?.setLanguage(Locale("es", "ES"))
                }
                ttsReady = true
            }
        }

        ensureNotificationChannel()
        startForegroundCompat()
        overlay.setOrbVisible(prefs.floatingOrbEnabled)

        scope.launch {
            try {
                voskModel = VoskModelManager.loadOrExtractModel(this@AstroWakeService)
                if (prefs.wakeEnabled) {
                    startWakeThread()
                } else {
                    statusSummary = "En espera (escucha pasiva pausada)"
                }
            } catch (exc: Exception) {
                Log.e(TAG, "Failed loading Vosk model", exc)
                statusSummary = "Error modelo de voz: ${exc.message}"
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_TRIGGER_LISTEN -> triggerListenSession()
            ACTION_REFRESH_CONFIG -> {
                overlay.setOrbVisible(prefs.floatingOrbEnabled)
                if (prefs.wakeEnabled) {
                    if (wakeThread?.isAlive != true && voskModel != null) startWakeThread()
                } else {
                    stopWakeThread()
                    statusSummary = "Pausado"
                }
            }
        }
        return START_STICKY
    }

    private fun startForegroundCompat() {
        val notif = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } else {
            startForeground(NOTIF_ID, notif)
        }
    }

    private fun ensureNotificationChannel() {
        val nm = getSystemService(NotificationManager::class.java)
        val ch = NotificationChannel(
            CHANNEL_ID,
            getString(R.string.wake_service_channel_name),
            NotificationManager.IMPORTANCE_LOW,
        )
        nm.createNotificationChannel(ch)
    }

    private fun buildNotification(): Notification {
        val openIntent = PendingIntent.getActivity(
            this, 0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE,
        )
        val listenIntent = PendingIntent.getService(
            this, 1,
            Intent(this, AstroWakeService::class.java).setAction(ACTION_TRIGGER_LISTEN),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notif_astro)
            .setContentTitle(getString(R.string.wake_service_notif_title))
            .setContentText(getString(R.string.wake_service_notif_body))
            .setContentIntent(openIntent)
            .addAction(0, "Hablar ahora", listenIntent)
            .setOngoing(true)
            .build()
    }

    private fun hasRecordAudioPermission(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun startWakeThread() {
        if (wakeThread?.isAlive == true || voskModel == null) return
        if (!hasRecordAudioPermission()) {
            statusSummary = "Falta permiso de micrófono"
            return
        }
        stopRequested.set(false)
        val model = voskModel ?: return
        val thread = Thread({ runWakeLoop(model) }, "AstroAndroidWakeLoop").apply { isDaemon = true }
        wakeThread = thread
        thread.start()
        statusSummary = "Escuchando («Astro»)"
    }

    private fun stopWakeThread() {
        stopRequested.set(true)
        wakeThread?.interrupt()
        wakeThread = null
    }

    private fun buildStage1Recognizer(model: Model, requirePrefix: Boolean): Recognizer {
        val ww = "astro"
        val phrases = mutableListOf("oye $ww", "hey $ww", "hola $ww", "ok $ww")
        if (!requirePrefix) phrases.add(0, ww)
        phrases.addAll(WakeWordGate.WAKE_DECOY_WORDS)
        phrases.add("[unk]")
        val grammar = org.json.JSONArray(phrases).toString()
        return Recognizer(model, 16000f, grammar).apply { setWords(true) }
    }

    private fun isAudioFreeForPassiveMic(): Boolean {
        val am = getSystemService(AudioManager::class.java) ?: return true
        return am.mode == AudioManager.MODE_NORMAL && !activelyCapturing.get()
    }

    private fun parseRecognitionJson(rawJson: String): RecognitionSummary {
        val root = runCatching { JSONObject(rawJson) }.getOrNull() ?: return RecognitionSummary("")
        val text = root.optString("text", "").trim()
        val arr = root.optJSONArray("result") ?: return RecognitionSummary(text)
        val list = ArrayList<RecognizedWord>(arr.length())
        for (i in 0 until arr.length()) {
            val item = arr.optJSONObject(i) ?: continue
            list.add(
                RecognizedWord(
                    word = item.optString("word", "").trim(),
                    start = item.optDouble("start", 0.0),
                    end = item.optDouble("end", 0.0),
                    conf = item.optDouble("conf", 0.0).toFloat(),
                ),
            )
        }
        return RecognitionSummary(text, list)
    }

    private fun runWakeLoop(model: Model) {
        val gate = WakeWordGate("astro", 16000, 1600)
        var lastPrefix = prefs.requirePrefix
        var stage1 = buildStage1Recognizer(model, lastPrefix)
        val openRec = Recognizer(model, 16000f).apply { setWords(true) }

        val minBuf = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val bufSize = maxOf(minBuf * 2, 1600 * 2 * 4)
        var recorder: AudioRecord? = null
        val chunk = ShortArray(1600)
        var partialHits = 0

        try {
            while (!stopRequested.get() && prefs.wakeEnabled) {
                if (!hasRecordAudioPermission()) {
                    Thread.sleep(1000L)
                    continue
                }
                if (!isAudioFreeForPassiveMic()) {
                    recorder?.let { releaseAudioRecord(it) }
                    recorder = null
                    partialHits = 0
                    Thread.sleep(250L)
                    continue
                }

                if (prefs.requirePrefix != lastPrefix) {
                    lastPrefix = prefs.requirePrefix
                    stage1.close()
                    stage1 = buildStage1Recognizer(model, lastPrefix)
                    partialHits = 0
                }

                if (recorder == null) {
                    recorder = openAudioRecord(bufSize)
                    if (recorder == null) {
                        Thread.sleep(1500L)
                        continue
                    }
                    statusSummary = "Escuchando («Astro»)"
                }

                val read = recorder.read(chunk, 0, chunk.size)
                if (read <= 0) {
                    Thread.sleep(40L)
                    continue
                }

                val frame = if (read == chunk.size) chunk else chunk.copyOf(read)
                gate.pushFrame(frame)

                var candidate = false
                var fromFinal = false
                var s1Conf = 0f

                if (stage1.acceptWaveForm(frame, frame.size)) {
                    val resJson = stage1.result
                    s1Conf = gate.stage1FinalConfidence(parseRecognitionJson(resJson))
                    if (s1Conf > 0f) {
                        candidate = true
                        fromFinal = true
                    }
                    partialHits = 0
                } else {
                    val pJson = stage1.partialResult
                    val ptext = runCatching { JSONObject(pJson).optString("partial", "") }.getOrDefault("")
                    if (gate.heardWakeWord(ptext) && gate.peakRecentRms >= gate.partialRmsThreshold()) {
                        val pwords = ptext.trim().lowercase().split(Regex("""\s+"""))
                        val hasPrefix = pwords.size >= 2 && pwords.any { it in WakeWordGate.WAKE_PREFIXES }
                        partialHits += 1
                        if (hasPrefix || partialHits >= 2) {
                            candidate = true
                            s1Conf = 0.85f
                        }
                    } else {
                        partialHits = 0
                    }
                }

                val now = System.currentTimeMillis()
                if (!candidate || (now - lastWakeTs) < 2500L) continue
                partialHits = 0

                val ring = gate.ringSamples()
                val normalized = gate.normalizeForOpenVocab(ring)
                openRec.reset()
                openRec.acceptWaveForm(normalized, normalized.size)
                val openSummary = parseRecognitionJson(openRec.finalResult)
                val decision = gate.evaluateStage2(openSummary, ring, lastPrefix, s1Conf)

                when (decision) {
                    is WakeDecision.Confirmed -> {
                        Log.i(TAG, "Wake confirmed: ${decision.reason}")
                        lastWakeTs = now
                        gate.clearRing()
                        stage1.reset()
                        // Release AudioRecord immediately so SpeechRecognizer gets clean mic access!
                        releaseAudioRecord(recorder)
                        recorder = null
                        mainHandler.post { triggerListenSession() }
                    }
                    is WakeDecision.Rejected -> {
                        if (fromFinal) {
                            Log.i(TAG, "Wake rejected: ${decision.reason} rms=${decision.peakRms}")
                            stage1.reset()
                        }
                    }
                }
            }
        } catch (_: InterruptedException) {
            // Normal stop
        } catch (exc: Exception) {
            Log.e(TAG, "Wake loop crashed", exc)
            statusSummary = "Error en bucle de escucha: ${exc.message}"
        } finally {
            recorder?.let { releaseAudioRecord(it) }
            stage1.close()
            openRec.close()
        }
    }

    private fun openAudioRecord(bufSize: Int): AudioRecord? {
        return try {
            val rec = AudioRecord(
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                16000,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                bufSize,
            )
            if (rec.state != AudioRecord.STATE_INITIALIZED) {
                rec.release()
                null
            } else {
                rec.startRecording()
                rec
            }
        } catch (exc: SecurityException) {
            Log.w(TAG, "No RECORD_AUDIO permission", exc)
            null
        } catch (exc: Exception) {
            Log.w(TAG, "AudioRecord open failed", exc)
            null
        }
    }

    private fun releaseAudioRecord(rec: AudioRecord) {
        try {
            if (rec.recordingState == AudioRecord.RECORDSTATE_RECORDING) rec.stop()
        } catch (_: Exception) {
        }
        try {
            rec.release()
        } catch (_: Exception) {
        }
    }

    fun triggerListenSession() {
        if (!hasRecordAudioPermission()) {
            Toast.makeText(this, "Concede el permiso de micrófono en Astro", Toast.LENGTH_SHORT).show()
            return
        }
        if (!activelyCapturing.compareAndSet(false, true)) return

        statusSummary = "Escuchando instrucción..."
        sounds.playWake()
        overlay.showGeminiSheet(prefs.defaultNode)

        // Small 90ms delay so AudioRecord finishes releasing cleanly before SpeechRecognizer binds the mic
        mainHandler.postDelayed({
            capturer.start(
                language = "es-CO",
                onRms = { rms -> overlay.updateWaveform(rms) },
                onPartial = { text -> overlay.updateTranscript(text, isPartial = true) },
                onResult = { text ->
                    overlay.updateTranscript(text, isPartial = false)
                    val cmd = VoiceCommandRouter.route(text) { q -> appLauncher.isInstalledAppMatch(q) }
                    executeCommand(cmd)
                },
                onError = { errMsg ->
                    sounds.playCancel()
                    overlay.showResultAndAutoClose("Astro", errMsg, isSuccess = false, delayMs = 1700L)
                    finishCapture()
                },
            )
        }, 90L)
    }

    private fun cancelActiveCapture() {
        capturer.cancel()
        sounds.playCancel()
        finishCapture()
    }

    private fun finishCapture() {
        lastWakeTs = System.currentTimeMillis()
        activelyCapturing.set(false)
        statusSummary = if (prefs.wakeEnabled) "Escuchando («Astro»)" else "Pausado"
    }

    private fun executeCommand(cmd: VoiceCommand) {
        when (cmd) {
            is VoiceCommand.Cancel -> {
                sounds.playCancel()
                overlay.showResultAndAutoClose("Astro", "Cancelado", isSuccess = false, delayMs = 1200L)
                finishCapture()
            }
            is VoiceCommand.OpenAstroHome -> {
                sounds.playSent()
                overlay.hideGeminiSheet()
                startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                finishCapture()
            }
            is VoiceCommand.OpenApp -> {
                val res = appLauncher.launch(cmd.appQuery, cmd.searchQuery)
                if (res.ok) {
                    sounds.playSent()
                    overlay.showResultAndAutoClose("Abriendo", res.message, isSuccess = true, delayMs = 1400L)
                    speakIfEnabled(res.message)
                } else {
                    sounds.playCancel()
                    overlay.showResultAndAutoClose("Astro", res.message, isSuccess = false, delayMs = 2000L)
                    speakIfEnabled(res.message)
                }
                finishCapture()
            }
            is VoiceCommand.QueryStatus -> {
                val (label, host) = prefs.resolveHost(cmd.node.key)
                overlay.showGeminiSheet(label, header = "Consultando $label...", promptHint = "Leyendo tareas activas...")
                scope.launch {
                    val res = meshClient.fetchStatus(host, prefs.meshToken, label)
                    if (res.ok) {
                        sounds.playSent()
                        val msg = res.spokenStatus.ifBlank { "${res.runningCount} activas en $label" }
                        overlay.showResultAndAutoClose("Estado — ${res.hostName}", msg, isSuccess = true, delayMs = 3400L)
                        speakIfEnabled(msg)
                    } else {
                        sounds.playCancel()
                        overlay.showResultAndAutoClose("Error — $label", res.error, isSuccess = false, delayMs = 2500L)
                        speakIfEnabled("No pude conectar con $label")
                    }
                    finishCapture()
                }
            }
            is VoiceCommand.SendToNode -> {
                val (label, host) = prefs.resolveHost(cmd.node.key)
                overlay.showGeminiSheet(label, header = "Enviando a $label...", promptHint = cmd.prompt)
                scope.launch {
                    val res = meshClient.sendPrompt(host, prefs.meshToken, label, cmd.prompt, cmd.newConversation)
                    if (res.ok) {
                        sounds.playSent()
                        overlay.showResultAndAutoClose("✓ Enviado a ${res.hostName}", cmd.prompt, isSuccess = true, delayMs = 2200L)
                        speakIfEnabled("Enviado a $label")
                    } else {
                        sounds.playCancel()
                        overlay.showResultAndAutoClose("No se pudo enviar ($label)", res.error, isSuccess = false, delayMs = 2600L)
                        speakIfEnabled("No pude enviar a $label")
                    }
                    finishCapture()
                }
            }
        }
    }

    private fun speakIfEnabled(text: String) {
        if (!prefs.ttsEnabled || !ttsReady || text.isBlank()) return
        tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "astro_utterance")
    }

    override fun onDestroy() {
        isRunning = false
        statusSummary = "Detenido"
        stopWakeThread()
        capturer.cancel()
        overlay.setOrbVisible(false)
        overlay.hideGeminiSheet()
        sounds.release()
        tts?.stop()
        tts?.shutdown()
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
