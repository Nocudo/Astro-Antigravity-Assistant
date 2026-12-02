package com.nocudo.astro.data

import android.content.Context
import android.content.SharedPreferences

/** Persistent user preferences for Astro Android. */
class AstroPrefs(context: Context) {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    companion object {
        private const val PREFS_NAME = "astro_prefs"
        const val DEFAULT_MIGUEL_HOST = "100.101.96.94:5765"
        const val DEFAULT_MIGUEL2_HOST = "100.115.156.34:5765"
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

    var defaultNode: String
        get() = prefs.getString("default_node", "miguel") ?: "miguel"
        set(value) = prefs.edit().putString("default_node", value).apply()

    var miguelHost: String
        get() = prefs.getString("miguel_host", DEFAULT_MIGUEL_HOST) ?: DEFAULT_MIGUEL_HOST
        set(value) = prefs.edit().putString("miguel_host", value.trim()).apply()

    var miguel2Host: String
        get() = prefs.getString("miguel2_host", DEFAULT_MIGUEL2_HOST) ?: DEFAULT_MIGUEL2_HOST
        set(value) = prefs.edit().putString("miguel2_host", value.trim()).apply()

    var meshToken: String
        get() = prefs.getString("mesh_token", "") ?: ""
        set(value) = prefs.edit().putString("mesh_token", value.trim()).apply()

    fun resolveHost(nodeKey: String): Pair<String, String> {
        val targetKey = if (nodeKey == "default" || nodeKey.isBlank()) defaultNode else nodeKey
        return if (targetKey == "miguel2") {
            "miguel2" to miguel2Host.ifBlank { DEFAULT_MIGUEL2_HOST }
        } else {
            "miguel" to miguelHost.ifBlank { DEFAULT_MIGUEL_HOST }
        }
    }
}
