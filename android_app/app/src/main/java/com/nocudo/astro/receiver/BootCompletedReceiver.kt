package com.nocudo.astro.receiver

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.nocudo.astro.audio.AstroWakeService
import com.nocudo.astro.data.AstroPrefs

/** Automatically resumes hands-free "Astro" listening after phone reboot or app update. */
class BootCompletedReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action ?: return
        if (action == Intent.ACTION_BOOT_COMPLETED || action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            val prefs = AstroPrefs(context)
            if (prefs.wakeEnabled) {
                AstroWakeService.startService(context.applicationContext, triggerListen = false)
            }
        }
    }
}
