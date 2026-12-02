package com.nocudo.astro.ui

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.view.LayoutInflater
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.SwitchCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.google.android.material.button.MaterialButton
import com.nocudo.astro.R
import com.nocudo.astro.audio.AstroWakeService
import com.nocudo.astro.data.AstroPrefs
import com.nocudo.astro.domain.VoiceCommand
import com.nocudo.astro.domain.VoiceCommandRouter
import com.nocudo.astro.launcher.AndroidAppLauncher
import com.nocudo.astro.mesh.MeshBridgeClient
import com.nocudo.astro.mesh.MeshStatusResult
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** Minimalist control hub for Astro voice activation, lock-screen, offline capture, and 4-node history. */
class MainActivity : AppCompatActivity() {

    private lateinit var prefs: AstroPrefs
    private lateinit var appLauncher: AndroidAppLauncher
    private val meshClient = MeshBridgeClient()

    private lateinit var tvServiceState: TextView
    private lateinit var tvPermStatus: TextView
    private lateinit var tvMeshStatus: TextView
    private lateinit var tvHistoryHeader: TextView
    private lateinit var tvHistoryCount: TextView
    private lateinit var tvHistoryEmpty: TextView
    private lateinit var tvTokenHint: TextView
    private lateinit var cardPerms: LinearLayout
    private lateinit var llConversationsList: LinearLayout
    private lateinit var llSettingsPanel: LinearLayout

    private lateinit var swWakeEnabled: SwitchCompat
    private lateinit var swOrbEnabled: SwitchCompat
    private lateinit var swTtsEnabled: SwitchCompat
    private lateinit var swStrictPrefix: SwitchCompat
    private lateinit var swOfflineVoice: SwitchCompat
    private lateinit var swLockScreen: SwitchCompat

    private lateinit var nodeChips: Map<String, TextView>
    private var liveStatuses: Map<String, MeshStatusResult> = emptyMap()

    private lateinit var etQuickPrompt: EditText
    private lateinit var etMiguelHost: EditText
    private lateinit var etMiguel2Host: EditText
    private lateinit var etS24Host: EditText
    private lateinit var etA54Host: EditText
    private lateinit var etMeshToken: EditText

    private val permLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) { _ ->
        updatePermissionsBanner()
        if (prefs.wakeEnabled) AstroWakeService.startService(this)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        prefs = AstroPrefs(this)
        appLauncher = AndroidAppLauncher(this)
        applyLaunchProvisioning(intent)

        bindViews()
        loadPrefsIntoViews()
        wireActions()
        updatePermissionsBanner()
        renderConversationsForSelectedNode()

        if (prefs.wakeEnabled && hasMicPermission()) {
            AstroWakeService.startService(this)
        }
        refreshMeshStatus()
        startServiceStatePoller()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        applyLaunchProvisioning(intent)
        loadPrefsIntoViews()
    }

    override fun onResume() {
        super.onResume()
        updatePermissionsBanner()
        tvServiceState.text = AstroWakeService.statusSummary
    }

    private fun applyLaunchProvisioning(intent: Intent?) {
        intent ?: return
        intent.getStringExtra("mesh_token")?.takeIf { it.isNotBlank() }?.let { prefs.meshToken = it }
        intent.getStringExtra("miguel_host")?.takeIf { it.isNotBlank() }?.let { prefs.miguelHost = it }
        intent.getStringExtra("miguel2_host")?.takeIf { it.isNotBlank() }?.let { prefs.miguel2Host = it }
        intent.getStringExtra("s24_host")?.takeIf { it.isNotBlank() }?.let { prefs.s24Host = it }
        intent.getStringExtra("a54_host")?.takeIf { it.isNotBlank() }?.let { prefs.a54Host = it }
    }

    private fun bindViews() {
        tvServiceState = findViewById(R.id.tvServiceState)
        tvPermStatus = findViewById(R.id.tvPermStatus)
        tvMeshStatus = findViewById(R.id.tvMeshStatus)
        tvHistoryHeader = findViewById(R.id.tvHistoryHeader)
        tvHistoryCount = findViewById(R.id.tvHistoryCount)
        tvHistoryEmpty = findViewById(R.id.tvHistoryEmpty)
        tvTokenHint = findViewById(R.id.tvTokenHint)
        cardPerms = findViewById(R.id.cardPerms)
        llConversationsList = findViewById(R.id.llConversationsList)
        llSettingsPanel = findViewById(R.id.llSettingsPanel)

        swWakeEnabled = findViewById(R.id.swWakeEnabled)
        swOrbEnabled = findViewById(R.id.swOrbEnabled)
        swTtsEnabled = findViewById(R.id.swTtsEnabled)
        swStrictPrefix = findViewById(R.id.swStrictPrefix)
        swOfflineVoice = findViewById(R.id.swOfflineVoice)
        swLockScreen = findViewById(R.id.swLockScreen)

        nodeChips = linkedMapOf(
            "miguel" to findViewById(R.id.chipNodeMiguel),
            "miguel2" to findViewById(R.id.chipNodeMiguel2),
            "s24" to findViewById(R.id.chipNodeS24),
            "a54" to findViewById(R.id.chipNodeA54),
            "local" to findViewById(R.id.chipNodeLocal),
        )

        etQuickPrompt = findViewById(R.id.etQuickPrompt)
        etMiguelHost = findViewById(R.id.etMiguelHost)
        etMiguel2Host = findViewById(R.id.etMiguel2Host)
        etS24Host = findViewById(R.id.etS24Host)
        etA54Host = findViewById(R.id.etA54Host)
        etMeshToken = findViewById(R.id.etMeshToken)
    }

    private fun loadPrefsIntoViews() {
        swWakeEnabled.isChecked = prefs.wakeEnabled
        swOrbEnabled.isChecked = prefs.floatingOrbEnabled
        swTtsEnabled.isChecked = prefs.ttsEnabled
        swStrictPrefix.isChecked = prefs.requirePrefix
        swOfflineVoice.isChecked = prefs.offlineVoice
        swLockScreen.isChecked = prefs.lockScreenEnabled

        etMiguelHost.setText(prefs.miguelHost)
        etMiguel2Host.setText(prefs.miguel2Host)
        etS24Host.setText(prefs.s24Host)
        etA54Host.setText(prefs.a54Host)

        if (prefs.hasPreconfiguredToken) {
            etMeshToken.setText("")
            etMeshToken.hint = "Token preconfigurado"
            tvTokenHint.text = "✓ Token incluido"
            tvTokenHint.visibility = View.VISIBLE
        } else {
            etMeshToken.setText(prefs.meshToken)
            etMeshToken.hint = "Token"
            tvTokenHint.visibility = View.GONE
        }

        updateNodeChipsUi()
    }

    private fun wireActions() {
        findViewById<MaterialButton>(R.id.btnTriggerNow).setOnClickListener {
            if (!hasMicPermission() || !Settings.canDrawOverlays(this)) {
                grantMissingPermissions()
                return@setOnClickListener
            }
            AstroWakeService.startService(this, triggerListen = true)
        }

        findViewById<MaterialButton>(R.id.btnToggleSettings).setOnClickListener {
            llSettingsPanel.visibility =
                if (llSettingsPanel.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        }

        findViewById<MaterialButton>(R.id.btnGrantPerms).setOnClickListener { grantMissingPermissions() }

        findViewById<MaterialButton>(R.id.btnSetDefaultAssist).setOnClickListener {
            try {
                startActivity(Intent(Settings.ACTION_VOICE_INPUT_SETTINGS))
            } catch (_: Exception) {
                startActivity(Intent(Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS))
            }
        }

        swWakeEnabled.setOnCheckedChangeListener { _, checked ->
            prefs.wakeEnabled = checked
            if (checked) {
                if (hasMicPermission()) AstroWakeService.startService(this) else grantMissingPermissions()
            } else {
                startService(Intent(this, AstroWakeService::class.java).setAction(AstroWakeService.ACTION_REFRESH_CONFIG))
            }
        }

        swOrbEnabled.setOnCheckedChangeListener { _, checked ->
            if (checked && !Settings.canDrawOverlays(this)) {
                swOrbEnabled.isChecked = false
                requestOverlayPermission()
                return@setOnCheckedChangeListener
            }
            prefs.floatingOrbEnabled = checked
            refreshRunningServiceConfig()
        }

        swTtsEnabled.setOnCheckedChangeListener { _, checked ->
            prefs.ttsEnabled = checked
        }

        swStrictPrefix.setOnCheckedChangeListener { _, checked ->
            prefs.requirePrefix = checked
            refreshRunningServiceConfig()
        }

        swOfflineVoice.setOnCheckedChangeListener { _, checked ->
            prefs.offlineVoice = checked
        }

        swLockScreen.setOnCheckedChangeListener { _, checked ->
            prefs.lockScreenEnabled = checked
            refreshRunningServiceConfig()
        }

        nodeChips.forEach { (key, view) ->
            view.setOnClickListener {
                prefs.defaultNode = key
                updateNodeChipsUi()
                renderConversationsForSelectedNode()
            }
        }

        findViewById<TextView>(R.id.btnRefreshStatus).setOnClickListener { refreshMeshStatus() }

        findViewById<MaterialButton>(R.id.btnSaveMesh).setOnClickListener {
            prefs.miguelHost = etMiguelHost.text.toString().ifBlank { AstroPrefs.DEFAULT_MIGUEL_HOST }
            prefs.miguel2Host = etMiguel2Host.text.toString().ifBlank { AstroPrefs.DEFAULT_MIGUEL2_HOST }
            prefs.s24Host = etS24Host.text.toString().ifBlank { AstroPrefs.DEFAULT_S24_HOST }
            prefs.a54Host = etA54Host.text.toString().ifBlank { AstroPrefs.DEFAULT_A54_HOST }
            val typedToken = etMeshToken.text.toString().trim()
            if (typedToken.isNotEmpty() || !prefs.hasPreconfiguredToken) {
                prefs.meshToken = typedToken
            }
            Toast.makeText(this, "Guardado", Toast.LENGTH_SHORT).show()
            llSettingsPanel.visibility = View.GONE
            refreshMeshStatus()
        }

        findViewById<MaterialButton>(R.id.btnSendQuick).setOnClickListener { sendQuickTextPrompt() }
        etQuickPrompt.setOnEditorActionListener { _, actionId, _ ->
            if (actionId == EditorInfo.IME_ACTION_SEND || actionId == EditorInfo.IME_ACTION_DONE) {
                sendQuickTextPrompt()
                true
            } else {
                false
            }
        }
    }

    private fun updateNodeChipsUi() {
        val selected = prefs.defaultNode
        nodeChips.forEach { (key, chip) ->
            val isSelected = key == selected
            val status = liveStatuses[key]
            val dot = when {
                status == null -> ""
                status.ok -> "● "
                else -> "○ "
            }
            chip.text = "$dot$key"
            chip.setBackgroundResource(if (isSelected) R.drawable.bg_pill_selected else R.drawable.bg_chip)
            chip.setTextColor(if (isSelected) Color.WHITE else 0xFFE2E8F0.toInt())
            chip.setTypeface(null, if (isSelected) Typeface.BOLD else Typeface.NORMAL)
        }
    }

    private fun renderConversationsForSelectedNode() {
        val selected = prefs.defaultNode
        tvHistoryHeader.text = "Historial · $selected"
        llConversationsList.removeAllViews()

        val status = liveStatuses[selected]
        if (status == null) {
            tvHistoryCount.text = ""
            tvHistoryEmpty.text = if (prefs.meshToken.isBlank()) "Falta token" else "Cargando..."
            tvHistoryEmpty.visibility = View.VISIBLE
            return
        }
        if (!status.ok) {
            tvHistoryCount.text = ""
            tvHistoryEmpty.text = "Sin conexión"
            tvHistoryEmpty.visibility = View.VISIBLE
            return
        }

        val items = status.conversations.take(10)
        tvHistoryCount.text = "${status.conversations.size}"
        if (items.isEmpty()) {
            tvHistoryEmpty.text = "Sin conversaciones"
            tvHistoryEmpty.visibility = View.VISIBLE
            return
        }

        tvHistoryEmpty.visibility = View.GONE
        val inflater = LayoutInflater.from(this)
        val density = resources.displayMetrics.density
        items.forEachIndexed { idx, conv ->
            val row = inflater.inflate(R.layout.item_conversation_row, llConversationsList, false)
            val tvDot = row.findViewById<TextView>(R.id.tvConvDot)
            val tvTitle = row.findViewById<TextView>(R.id.tvConvTitle)
            val tvMeta = row.findViewById<TextView>(R.id.tvConvMeta)

            tvDot.setTextColor(
                when {
                    conv.isRunning -> 0xFF38BDF8.toInt()
                    conv.waitingForUser -> 0xFFFBBF24.toInt()
                    else -> 0xFF64748B.toInt()
                },
            )
            tvTitle.text = conv.title
            tvTitle.setTypeface(null, if (conv.isRunning) Typeface.BOLD else Typeface.NORMAL)
            tvMeta.text = listOf(conv.projectName, conv.statusBadge)
                .filter { it.isNotBlank() }
                .joinToString(" · ")
                .ifBlank { selected }

            llConversationsList.addView(row)
            if (idx < items.lastIndex) {
                val divider = View(this).apply {
                    layoutParams = LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT,
                        maxOf(1, (1f * density).toInt()),
                    )
                    setBackgroundColor(0xFF1E293B.toInt())
                }
                llConversationsList.addView(divider)
            }
        }
    }

    private fun refreshRunningServiceConfig() {
        if (AstroWakeService.isRunning) {
            startService(Intent(this, AstroWakeService::class.java).setAction(AstroWakeService.ACTION_REFRESH_CONFIG))
        }
    }

    private fun sendQuickTextPrompt() {
        val raw = etQuickPrompt.text.toString().trim()
        if (raw.isEmpty()) return

        when (val cmd = VoiceCommandRouter.route(raw) { q -> appLauncher.isInstalledAppMatch(q) }) {
            is VoiceCommand.OpenApp -> {
                val res = appLauncher.launch(cmd.appQuery, cmd.searchQuery)
                Toast.makeText(this, res.message, Toast.LENGTH_SHORT).show()
                if (res.ok) etQuickPrompt.setText("")
            }
            is VoiceCommand.QueryStatus -> refreshMeshStatus()
            is VoiceCommand.SendToNode -> {
                val (label, host) = prefs.resolveHost(cmd.node.key)
                etQuickPrompt.isEnabled = false
                lifecycleScope.launch {
                    val res = meshClient.sendPrompt(host, prefs.meshToken, label, cmd.prompt, cmd.newConversation)
                    etQuickPrompt.isEnabled = true
                    if (res.ok) {
                        etQuickPrompt.setText("")
                        Toast.makeText(this@MainActivity, "✓ ${res.hostName}", Toast.LENGTH_SHORT).show()
                        refreshMeshStatus()
                    } else {
                        Toast.makeText(this@MainActivity, res.error, Toast.LENGTH_LONG).show()
                    }
                }
            }
            else -> etQuickPrompt.setText("")
        }
    }

    private fun refreshMeshStatus() {
        val token = prefs.meshToken
        if (token.isBlank()) {
            tvMeshStatus.text = "Falta token (⚙)"
            renderConversationsForSelectedNode()
            return
        }
        tvMeshStatus.text = "Actualizando..."
        lifecycleScope.launch {
            val results = coroutineScope {
                val m1 = async { meshClient.fetchStatus(prefs.miguelHost, token, "miguel") }
                val m2 = async { meshClient.fetchStatus(prefs.miguel2Host, token, "miguel2") }
                val s24 = async { meshClient.fetchStatus(prefs.s24Host, token, "s24") }
                val a54 = async { meshClient.fetchStatus(prefs.a54Host, token, "a54") }
                val local = async { meshClient.fetchStatus(AstroPrefs.DEFAULT_LOCAL_HOST, token, "local") }
                linkedMapOf(
                    "miguel" to m1.await(),
                    "miguel2" to m2.await(),
                    "s24" to s24.await(),
                    "a54" to a54.await(),
                    "local" to local.await(),
                )
            }
            liveStatuses = results
            updateNodeChipsUi()
            renderConversationsForSelectedNode()
            val summaryKeys = listOf("miguel", "miguel2", "s24", "a54")
            tvMeshStatus.text = summaryKeys.joinToString(" · ") { k ->
                val res = results[k]
                if (res?.ok == true) "$k:${res.runningCount}" else "$k:off"
            }
        }
    }

    private fun hasMicPermission(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun isBatteryUnrestricted(): Boolean {
        val pm = getSystemService(PowerManager::class.java) ?: return true
        return pm.isIgnoringBatteryOptimizations(packageName)
    }

    private fun updatePermissionsBanner() {
        val missing = mutableListOf<String>()
        if (!hasMicPermission()) missing.add("Mic")
        if (!Settings.canDrawOverlays(this)) missing.add("Overlay")
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            missing.add("Notif")
        }
        if (!isBatteryUnrestricted()) missing.add("Batería")

        if (missing.isEmpty()) {
            cardPerms.visibility = View.GONE
        } else {
            cardPerms.visibility = View.VISIBLE
            tvPermStatus.text = "Faltan: ${missing.joinToString(" · ")}"
        }
    }

    @SuppressLint("BatteryLife")
    private fun grantMissingPermissions() {
        val runtime = mutableListOf<String>()
        if (!hasMicPermission()) runtime.add(Manifest.permission.RECORD_AUDIO)
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            runtime.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        if (runtime.isNotEmpty()) {
            permLauncher.launch(runtime.toTypedArray())
            return
        }
        if (!Settings.canDrawOverlays(this)) {
            requestOverlayPermission()
            return
        }
        if (!isBatteryUnrestricted()) {
            try {
                startActivity(
                    Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")),
                )
            } catch (_: Exception) {
                startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            }
            return
        }
        Toast.makeText(this, "Listo ✓", Toast.LENGTH_SHORT).show()
    }

    private fun requestOverlayPermission() {
        Toast.makeText(this, "Activa superposición para Astro", Toast.LENGTH_LONG).show()
        startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
    }

    private fun startServiceStatePoller() {
        lifecycleScope.launch {
            while (true) {
                tvServiceState.text = AstroWakeService.statusSummary
                delay(1200L)
            }
        }
    }
}
