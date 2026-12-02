package com.nocudo.astro.domain

/** Target node for remote Antigravity execution or status checks over Tailscale. */
enum class TargetNode(val key: String, val label: String) {
    DEFAULT("default", "Predeterminado"),
    MIGUEL("miguel", "miguel (Laptop)"),
    MIGUEL2("miguel2", "miguel2 (Server)"),
}

/** Parsed voice or typed intent routed either locally on Android or over the Tailscale Mesh API. */
sealed class VoiceCommand {
    data class OpenApp(
        val appQuery: String,
        val searchQuery: String = "",
    ) : VoiceCommand()

    data class SendToNode(
        val node: TargetNode,
        val prompt: String,
        val newConversation: Boolean = true,
    ) : VoiceCommand()

    data class QueryStatus(
        val node: TargetNode,
    ) : VoiceCommand()

    data object OpenAstroHome : VoiceCommand()
    data object Cancel : VoiceCommand()
}
