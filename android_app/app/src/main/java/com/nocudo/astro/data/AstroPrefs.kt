package com.nocudo.astro.data

import android.content.Context
import android.content.SharedPreferences
import com.nocudo.astro.BuildConfig

/** Persistent user preferences for Astro Android across the 4-node Tailscale mesh. */
class AstroPrefs(context: Context) {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    companion object {
        private const val PREFS_NAME = "astro_prefs"
        const val DEFAULT_MIGUEL_HOST = "100.101.96.94:5765"
        const val DEFAULT_MIGUEL2_HOST = "100.115.156.34:5765"
        const val DEFAULT_S24_HOST = "100.120.194.17:5765"
        const val DEFAULT_A54_HOST = "100.75.160.61:5765"
        const val DEFAULT_LOCAL_HOST = "127.0.0.1:5765"

        val ORDERED_NODES = listOf("miguel", "miguel2", "s24", "a54", "local")
    }

    var wakeEnabled: Boolean
        get() = prefs.getBoolean("wake_enabled", true)
        set(value) = prefs.edit().putBoolean("wake_enabled", value).apply()

    var requirePrefix: Boolean
        get() = prefs.getBoolean("require_prefix", false)
        set(value) = prefs.edit().putBoolean("require_prefix", value).apply()

    var floatingOrbEnabled: Boolean
        get() = prefs.getBoolean("floating_orb_enabled", false)
        set(value) = prefs.edit().putBoolean("floating_orb_enabled", value).apply()

    var ttsEnabled: Boolean
        get() = prefs.getBoolean("tts_enabled", true)
        set(value) = prefs.edit().putBoolean("tts_enabled", value).apply()

    var offlineVoice: Boolean
        get() = prefs.getBoolean("offline_voice", true)
        set(value) = prefs.edit().putBoolean("offline_voice", value).apply()

    var lockScreenEnabled: Boolean
        get() = prefs.getBoolean("lock_screen_enabled", true)
        set(value) = prefs.edit().putBoolean("lock_screen_enabled", value).apply()

    var defaultNode: String
        get() = prefs.getString("default_node", "miguel") ?: "miguel"
        set(value) = prefs.edit().putString("default_node", value).apply()

    var miguelHost: String
        get() = prefs.getString("miguel_host", DEFAULT_MIGUEL_HOST) ?: DEFAULT_MIGUEL_HOST
        set(value) = prefs.edit().putString("miguel_host", value.trim()).apply()

    var miguel2Host: String
        get() = prefs.getString("miguel2_host", DEFAULT_MIGUEL2_HOST) ?: DEFAULT_MIGUEL2_HOST
        set(value) = prefs.edit().putString("miguel2_host", value.trim()).apply()

    var s24Host: String
        get() = prefs.getString("s24_host", DEFAULT_S24_HOST) ?: DEFAULT_S24_HOST
        set(value) = prefs.edit().putString("s24_host", value.trim()).apply()

    var a54Host: String
        get() = prefs.getString("a54_host", DEFAULT_A54_HOST) ?: DEFAULT_A54_HOST
        set(value) = prefs.edit().putString("a54_host", value.trim()).apply()

    var meshToken: String
        get() = prefs.getString("mesh_token", "")?.takeIf { it.isNotBlank() } ?: BuildConfig.DEFAULT_MESH_TOKEN
        set(value) = prefs.edit().putString("mesh_token", value.trim()).apply()

    val hasPreconfiguredToken: Boolean
        get() = BuildConfig.DEFAULT_MESH_TOKEN.isNotBlank()

    fun resolveHost(nodeKey: String): Pair<String, String> {
        val targetKey = if (nodeKey == "default" || nodeKey.isBlank()) defaultNode else nodeKey
        return when (targetKey) {
            "miguel2" -> "miguel2" to miguel2Host.ifBlank { DEFAULT_MIGUEL2_HOST }
            "s24" -> "s24" to s24Host.ifBlank { DEFAULT_S24_HOST }
            "a54" -> "a54" to a54Host.ifBlank { DEFAULT_A54_HOST }
            "local" -> "local" to DEFAULT_LOCAL_HOST
            else -> "miguel" to miguelHost.ifBlank { DEFAULT_MIGUEL_HOST }
        }
    }
}
