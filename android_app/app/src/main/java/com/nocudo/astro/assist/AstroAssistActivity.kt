package com.nocudo.astro.assist

import android.app.Activity
import android.os.Bundle
import com.nocudo.astro.audio.AstroWakeService

/**
 * Translucent entry point invoked when Android triggers ASSIST / VOICE_COMMAND
 * (e.g., side-button hold or corner swipe if Astro is selected as Digital Assistant).
 */
class AstroAssistActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        AstroWakeService.startService(applicationContext, triggerListen = true)
        finish()
        overridePendingTransition(0, 0)
    }
}
