package com.nocudo.astro.ui

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.widget.Button
import android.widget.EditText
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.SwitchCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.nocudo.astro.R
import com.nocudo.astro.audio.AstroWakeService
import com.nocudo.astro.data.AstroPrefs
import com.nocudo.astro.domain.VoiceCommand
import com.nocudo.astro.domain.VoiceCommandRouter
import com.nocudo.astro.launcher.AndroidAppLauncher
import com.nocudo.astro.mesh.MeshBridgeClient
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** Control hub for permissions, Tailscale PC connection (miguel/miguel2), and Astro voice settings. */
class MainActivity : AppCompatActivity() {

    private lateinit var prefs: AstroPrefs
    private lateinit var appLauncher: AndroidAppLauncher
    private val meshClient = MeshBridgeClient()

    private lateinit var tvServiceState: TextView
    private lateinit var tvPermStatus: TextView
    private lateinit var tvMeshStatus: TextView
    private lateinit var swWakeEnabled: SwitchCompat
    private lateinit var swOrbEnabled: SwitchCompat
    private lateinit var swTtsEnabled: SwitchCompat
    private lateinit var swStrictPrefix: SwitchCompat
    private lateinit var rgDefaultNode: RadioGroup
    private lateinit var rbMiguel: RadioButton
    private lateinit var rbMiguel2: RadioButton
    private lateinit var etQuickPrompt: EditText
    private lateinit var etMiguelHost: EditText
    private lateinit var etMiguel2Host: EditText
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
    }

    private fun bindViews() {
        tvServiceState = findViewById(R.id.tvServiceState)
        tvPermStatus = findViewById(R.id.tvPermStatus)
        tvMeshStatus = findViewById(R.id.tvMeshStatus)
        swWakeEnabled = findViewById(R.id.swWakeEnabled)
        swOrbEnabled = findViewById(R.id.swOrbEnabled)
        swTtsEnabled = findViewById(R.id.swTtsEnabled)
        swStrictPrefix = findViewById(R.id.swStrictPrefix)
        rgDefaultNode = findViewById(R.id.rgDefaultNode)
        rbMiguel = findViewById(R.id.rbMiguel)
        rbMiguel2 = findViewById(R.id.rbMiguel2)
        etQuickPrompt = findViewById(R.id.etQuickPrompt)
        etMiguelHost = findViewById(R.id.etMiguelHost)
        etMiguel2Host = findViewById(R.id.etMiguel2Host)
        etMeshToken = findViewById(R.id.etMeshToken)
    }

    private fun loadPrefsIntoViews() {
        swWakeEnabled.isChecked = prefs.wakeEnabled
        swOrbEnabled.isChecked = prefs.floatingOrbEnabled
        swTtsEnabled.isChecked = prefs.ttsEnabled
        swStrictPrefix.isChecked = prefs.requirePrefix
        if (prefs.defaultNode == "miguel2") rbMiguel2.isChecked = true else rbMiguel.isChecked = true
        etMiguelHost.setText(prefs.miguelHost)
        etMiguel2Host.setText(prefs.miguel2Host)
        etMeshToken.setText(prefs.meshToken)
    }

    private fun wireActions() {
        findViewById<Button>(R.id.btnTriggerNow).setOnClickListener {
            if (!hasMicPermission() || !Settings.canDrawOverlays(this)) {
                grantMissingPermissions()
                return@setOnClickListener
            }
            AstroWakeService.startService(this, triggerListen = true)
        }

        findViewById<Button>(R.id.btnGrantPerms).setOnClickListener { grantMissingPermissions() }

        findViewById<Button>(R.id.btnSetDefaultAssist).setOnClickListener {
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

        rgDefaultNode.setOnCheckedChangeListener { _, checkedId ->
            prefs.defaultNode = if (checkedId == R.id.rbMiguel2) "miguel2" else "miguel"
        }

        findViewById<TextView>(R.id.btnRefreshStatus).setOnClickListener { refreshMeshStatus() }

        findViewById<Button>(R.id.btnSaveMesh).setOnClickListener {
            prefs.miguelHost = etMiguelHost.text.toString().ifBlank { AstroPrefs.DEFAULT_MIGUEL_HOST }
            prefs.miguel2Host = etMiguel2Host.text.toString().ifBlank { AstroPrefs.DEFAULT_MIGUEL2_HOST }
            prefs.meshToken = etMeshToken.text.toString().trim()
            Toast.makeText(this, "Conexión guardada", Toast.LENGTH_SHORT).show()
            refreshMeshStatus()
        }

        findViewById<Button>(R.id.btnSendQuick).setOnClickListener { sendQuickTextPrompt() }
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
            is VoiceCommand.QueryStatus -> {
                refreshMeshStatus()
            }
            is VoiceCommand.SendToNode -> {
                val (label, host) = prefs.resolveHost(cmd.node.key)
                etQuickPrompt.isEnabled = false
                lifecycleScope.launch {
                    val res = meshClient.sendPrompt(host, prefs.meshToken, label, cmd.prompt, cmd.newConversation)
                    etQuickPrompt.isEnabled = true
                    if (res.ok) {
                        etQuickPrompt.setText("")
                        Toast.makeText(this@MainActivity, "✓ Enviado a ${res.hostName}", Toast.LENGTH_SHORT).show()
                    } else {
                        Toast.makeText(this@MainActivity, res.error, Toast.LENGTH_LONG).show()
                    }
                }
            }
            else -> etQuickPrompt.setText("")
        }
    }

    private fun refreshMeshStatus() {
        if (prefs.meshToken.isBlank()) {
            tvMeshStatus.text = "Ingresa el token de malla abajo para ver miguel y miguel2."
            return
        }
        tvMeshStatus.text = "Consultando miguel y miguel2..."
        lifecycleScope.launch {
            val s1 = meshClient.fetchStatus(prefs.miguelHost, prefs.meshToken, "miguel")
            val s2 = meshClient.fetchStatus(prefs.miguel2Host, prefs.meshToken, "miguel2")
            val line1 = if (s1.ok) {
                "• miguel: ${s1.runningCount} activas, ${s1.attentionCount} atención"
            } else {
                "• miguel: desconectado (${s1.error})"
            }
            val line2 = if (s2.ok) {
                "• miguel2: ${s2.runningCount} activas, ${s2.attentionCount} atención"
            } else {
                "• miguel2: desconectado (${s2.error})"
            }
            tvMeshStatus.text = "$line1\n$line2"
        }
    }

    private fun hasMicPermission(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun isBatteryUnrestricted(): Boolean {
        val pm = getSystemService(PowerManager::class.java) ?: return true
        return pm.isIgnoringBatteryOptimizations(packageName)
    }

    private fun updatePermissionsBanner() {
        val mic = if (hasMicPermission()) "✓" else "✗"
        val overlayOk = if (Settings.canDrawOverlays(this)) "✓" else "✗"
        val notifOk = if (Build.VERSION.SDK_INT < 33 ||
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        ) "✓" else "✗"
        val batOk = if (isBatteryUnrestricted()) "✓" else "✗"

        tvPermStatus.text =
            "Micrófono: $mic   ·   Superposición (Gemini overlay): $overlayOk\n" +
                "Notificaciones: $notifOk   ·   Batería sin límite: $batOk"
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
        Toast.makeText(this, "Todos los permisos concedidos ✓", Toast.LENGTH_SHORT).show()
    }

    private fun requestOverlayPermission() {
        Toast.makeText(this, "Activa «Mostrar sobre otras apps» para Astro", Toast.LENGTH_LONG).show()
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
