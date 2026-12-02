package com.nocudo.astro.launcher

import android.app.SearchManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import android.provider.Settings
import com.nocudo.astro.domain.VoiceCommandRouter

data class AppLaunchResult(
    val ok: Boolean,
    val message: String,
)

/**
 * Launches native Android apps directly via PackageManager / Action Intents (YouTube, YouTube Music,
 * WhatsApp, Spotify, Samsung apps, etc.) without touching Antigravity.
 */
class AndroidAppLauncher(private val context: Context) {

    private data class KnownApp(
        val display: String,
        val packages: List<String>,
        val webFallback: String? = null,
    )

    private val knownApps = listOf(
        KnownApp("YouTube Music", listOf("com.google.android.apps.youtube.music"), "https://music.youtube.com"),
        KnownApp("YouTube", listOf("com.google.android.youtube"), "https://www.youtube.com"),
        KnownApp("WhatsApp", listOf("com.whatsapp", "com.whatsapp.w4b"), null),
        KnownApp("Spotify", listOf("com.spotify.music"), "https://open.spotify.com"),
        KnownApp("Discord", listOf("com.discord"), null),
        KnownApp("Netflix", listOf("com.netflix.mediaclient"), null),
        KnownApp("Twitch", listOf("tv.twitch.android.app"), null),
        KnownApp("Chrome", listOf("com.android.chrome"), null),
        KnownApp("Gmail", listOf("com.google.android.gm"), null),
        KnownApp("Google Drive", listOf("com.google.android.apps.docs"), null),
        KnownApp("Calendar", listOf("com.samsung.android.calendar", "com.google.android.calendar"), null),
        KnownApp("Maps", listOf("com.google.android.apps.maps"), null),
        KnownApp("Camara", listOf("com.sec.android.app.camera", "com.android.camera2"), null),
        KnownApp("Galeria", listOf("com.sec.android.gallery3d", "com.google.android.apps.photos"), null),
        KnownApp("Calculadora", listOf("com.sec.android.app.popupcalculator", "com.google.android.calculator"), null),
        KnownApp("Reloj", listOf("com.sec.android.app.clockpackage", "com.google.android.deskclock"), null),
        KnownApp("Termux", listOf("com.termux"), null),
        KnownApp("Tailscale", listOf("com.tailscale.ipn"), null),
        KnownApp("MacroDroid", listOf("com.arlosoft.macrodroid"), null),
        KnownApp("Mis archivos", listOf("com.sec.android.app.myfiles", "com.google.android.apps.nbu.files"), null),
        KnownApp("Instagram", listOf("com.instagram.android"), null),
        KnownApp("TikTok", listOf("com.zhiliaoapp.musically"), null),
        KnownApp("X", listOf("com.twitter.android"), null),
        KnownApp("Telegram", listOf("org.telegram.messenger"), null),
        KnownApp("Facebook", listOf("com.facebook.katana"), null),
        KnownApp("Notas", listOf("com.samsung.android.app.notes", "com.google.android.keep"), null),
        KnownApp("Contactos", listOf("com.samsung.android.app.contacts", "com.android.contacts"), null),
        KnownApp("Telefono", listOf("com.samsung.android.dialer", "com.android.dialer"), null),
        KnownApp("Mensajes", listOf("com.samsung.android.messaging", "com.google.android.apps.messaging"), null),
    )

    private var cachedLabels: Map<String, String>? = null
    private var cacheTs = 0L

    fun isInstalledAppMatch(query: String): Boolean {
        val norm = VoiceCommandRouter.normalize(query)
        if (norm.length < 3) return false
        return findInstalledPackageByLabel(norm) != null
    }

    fun launch(appQuery: String, searchQuery: String = ""): AppLaunchResult {
        val norm = VoiceCommandRouter.normalize(appQuery)
        val pm = context.packageManager

        if (norm == "ajustes" || norm == "configuracion") {
            val i = Intent(Settings.ACTION_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(i)
            return AppLaunchResult(true, "Abriendo Ajustes")
        }

        val known = knownApps.firstOrNull { VoiceCommandRouter.normalize(it.display) == norm }
        val resolvedPkg = known?.packages?.firstOrNull { isPackageLaunchable(pm, it) }
            ?: findInstalledPackageByLabel(norm)
        val display = known?.display ?: appQuery

        if (searchQuery.isNotBlank()) {
            val cleanSearch = searchQuery.trim()
            if (resolvedPkg == "com.google.android.youtube") {
                val searchIntent = Intent(Intent.ACTION_SEARCH).apply {
                    `package` = resolvedPkg
                    putExtra(SearchManager.QUERY, cleanSearch)
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                if (tryStartActivity(searchIntent)) {
                    return AppLaunchResult(true, "Buscando $cleanSearch en YouTube")
                }
            }
            if (resolvedPkg == "com.google.android.apps.youtube.music" || resolvedPkg == "com.spotify.music") {
                val mediaIntent = Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH).apply {
                    `package` = resolvedPkg
                    putExtra(MediaStore.EXTRA_MEDIA_FOCUS, "vnd.android.cursor.item/*")
                    putExtra(SearchManager.QUERY, cleanSearch)
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                if (tryStartActivity(mediaIntent)) {
                    return AppLaunchResult(true, "Buscando $cleanSearch en $display")
                }
            }
            if (known?.webFallback != null) {
                val url = when {
                    known.display == "YouTube Music" ->
                        "https://music.youtube.com/search?q=${Uri.encode(cleanSearch)}"
                    known.display == "YouTube" ->
                        "https://www.youtube.com/results?search_query=${Uri.encode(cleanSearch)}"
                    known.display == "Spotify" ->
                        "https://open.spotify.com/search/${Uri.encode(cleanSearch)}"
                    else -> known.webFallback
                }
                val webIntent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                if (tryStartActivity(webIntent)) {
                    return AppLaunchResult(true, "Abriendo $display: $cleanSearch")
                }
            }
        }

        if (resolvedPkg != null) {
            val launchIntent = pm.getLaunchIntentForPackage(resolvedPkg)?.apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED)
            }
            if (launchIntent != null && tryStartActivity(launchIntent)) {
                return AppLaunchResult(true, "Abriendo $display")
            }
        }

        if (known?.webFallback != null) {
            val webIntent = Intent(Intent.ACTION_VIEW, Uri.parse(known.webFallback))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            if (tryStartActivity(webIntent)) {
                return AppLaunchResult(true, "Abriendo $display")
            }
        }

        return AppLaunchResult(false, "No encontré $appQuery instalada")
    }

    private fun isPackageLaunchable(pm: PackageManager, pkg: String): Boolean =
        pm.getLaunchIntentForPackage(pkg) != null

    private fun tryStartActivity(intent: Intent): Boolean =
        try {
            context.startActivity(intent)
            true
        } catch (_: Exception) {
            false
        }

    private fun findInstalledPackageByLabel(normQuery: String): String? {
        val map = getLauncherMap()
        map[normQuery]?.let { return it }
        return map.entries.firstOrNull { (label, _) ->
            label.contains(normQuery) || (normQuery.length >= 4 && normQuery.contains(label))
        }?.value
    }

    private fun getLauncherMap(): Map<String, String> {
        val now = System.currentTimeMillis()
        cachedLabels?.let { if (now - cacheTs < 60_000L) return it }

        val pm = context.packageManager
        val mainIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val resolves = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.queryIntentActivities(mainIntent, PackageManager.ResolveInfoFlags.of(0L))
        } else {
            @Suppress("DEPRECATION")
            pm.queryIntentActivities(mainIntent, 0)
        }
        val map = LinkedHashMap<String, String>(resolves.size)
        for (ri in resolves) {
            val label = VoiceCommandRouter.normalize(ri.loadLabel(pm).toString())
            val pkg = ri.activityInfo?.packageName ?: continue
            if (label.isNotEmpty() && !map.containsKey(label)) {
                map[label] = pkg
            }
        }
        cachedLabels = map
        cacheTs = now
        return map
    }
}
