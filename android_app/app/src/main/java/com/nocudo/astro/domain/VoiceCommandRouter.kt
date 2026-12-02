package com.nocudo.astro.domain

import java.text.Normalizer

/**
 * Pure Kotlin Spanish/English command router for Astro Android.
 * Distinguishes standalone Android app launches from Antigravity prompts without external Android dependencies.
 */
object VoiceCommandRouter {

    private val WAKE_PREFIX_REGEX =
        Regex("""^(?:(?:oye|hey|hola|ok|okay)\s+)?astro[\s,.:;!?¡¿-]*""", RegexOption.IGNORE_CASE)

    private val AI_TASK_HINT_REGEX = Regex(
        """\b(?:resume|resumen|analiza|explica|corrige|arregla|programa|crea|escribe|archivo|codigo|script|servidor|proyecto|bug|error|descarga|traduce|compara|refactoriza|compila)\b""",
        RegexOption.IGNORE_CASE,
    )

    private val GENERIC_MUSIC_REGEX =
        Regex("""^(?:la\s+|una?\s+|algo\s+de\s+)?musica(?:\s+por\s+favor)?$""", RegexOption.IGNORE_CASE)

    private val CANCEL_PHRASES = setOf(
        "cancelar", "cancela", "olvidalo", "nada", "detente", "para", "no importa", "dejalo",
        "no", "no no", "si", "eh", "ah", "uh", "mmm", "ok", "ya", "aja", "hmm", "mas",
    )

    private val STATUS_PHRASES = setOf(
        "estado", "como vas", "como va", "que estas haciendo", "que haces",
        "que hay activo", "que esta activo", "resumen", "que tareas hay",
        "dime el estado", "dame el estado", "cual es el estado",
    )

    private val OPEN_ASTRO_PHRASES = setOf(
        "abrir astro", "abre astro", "abre configuracion de astro", "abre la configuracion",
    )

    private val IN_APP_PLAY_REGEX = Regex(
        """^(?:pon|pone|ponme|reproduce|busca|buscar|escucha|escuchar)\s+(.+?)\s+en\s+(.+)$""",
        RegexOption.IGNORE_CASE,
    )

    private val OPEN_AND_PLAY_REGEX = Regex(
        """^(?:abre|abrir|abreme|inicia|lanza|ejecuta)\s+(.+?)\s+y\s+(?:pon|pone|reproduce|busca)\s+(.+)$""",
        RegexOption.IGNORE_CASE,
    )

    private val GENERIC_MUSIC_CMD_REGEX = Regex(
        """^(?:pon|pone|ponme|reproduce|escucha)\s+(?:la\s+|algo\s+de\s+)?musica(?:\s+por\s+favor)?$""",
        RegexOption.IGNORE_CASE,
    )

    private val DIRECT_APP_REGEX = Regex(
        """^(?:abre|abrir|abreme|lanza|inicia|ejecuta|pon|pone|ponme)\s+(?:la\s+app\s+(?:de\s+)?|la\s+aplicacion\s+(?:de\s+)?|el\s+|la\s+)?(.+?)(?:\s+por\s+favor)?$""",
        RegexOption.IGNORE_CASE,
    )

    private val S24_HINT_REGEX = Regex(
        """\b(?:en|para)\s+(?:el\s+)?(?:s\s*24|ese\s*24|s24\s*plus|s24\+)\b""",
        RegexOption.IGNORE_CASE,
    )

    private val A54_HINT_REGEX = Regex(
        """\b(?:en|para)\s+(?:el\s+)?(?:a\s*54|a54)\b""",
        RegexOption.IGNORE_CASE,
    )

    private val LOCAL_HINT_REGEX = Regex(
        """\b(?:en|para)\s+(?:este\s+(?:celular|telefono|dispositivo)|el\s+(?:celular|telefono)|local|agy(?:\s+local)?)\b""",
        RegexOption.IGNORE_CASE,
    )

    private val MIGUEL2_HINT_REGEX = Regex(
        """\b(?:en|para)\s+(?:el\s+)?(?:miguel\s*2|miguel\s+dos|servidor|server)\b""",
        RegexOption.IGNORE_CASE,
    )

    private val MIGUEL_HINT_REGEX = Regex(
        """\b(?:en|para)\s+(?:la\s+)?(?:miguel|laptop|portatil)\b""",
        RegexOption.IGNORE_CASE,
    )

    private val CURRENT_CHAT_REGEX = Regex(
        """^(?:en\s+este\s+chat|en\s+esta\s+conversacion|en\s+el\s+chat\s+actual|aqui|continua)[\s,.:;-]+(.+)$""",
        RegexOption.IGNORE_CASE,
    )

    private val NEW_CHAT_REGEX = Regex(
        """^(?:nuevo\s+chat|nueva\s+conversacion|abrir\s+nuevo\s+chat|crea\s+(?:un\s+nuevo\s+chat|una\s+nueva\s+conversacion)|inicia\s+un\s+nuevo\s+chat)[\s,.:;-]*(.*)$""",
        RegexOption.IGNORE_CASE,
    )

    private val APP_ALIASES: Map<String, String> = mapOf(
        "youtube music" to "YouTube Music",
        "yt music" to "YouTube Music",
        "yutu music" to "YouTube Music",
        "yutub music" to "YouTube Music",
        "youtube musica" to "YouTube Music",
        "yutu musica" to "YouTube Music",
        "musica" to "YouTube Music",
        "musica de youtube" to "YouTube Music",
        "musica youtube" to "YouTube Music",
        "youtube" to "YouTube",
        "yt" to "YouTube",
        "yutub" to "YouTube",
        "yutu" to "YouTube",
        "yu tub" to "YouTube",
        "you tube" to "YouTube",
        "yu tube" to "YouTube",
        "yutube" to "YouTube",
        "whatsapp" to "WhatsApp",
        "whats app" to "WhatsApp",
        "wasap" to "WhatsApp",
        "wasa" to "WhatsApp",
        "guasap" to "WhatsApp",
        "guasa" to "WhatsApp",
        "wat sap" to "WhatsApp",
        "guat sap" to "WhatsApp",
        "spotify" to "Spotify",
        "espotifai" to "Spotify",
        "spotifai" to "Spotify",
        "espotifi" to "Spotify",
        "espotify" to "Spotify",
        "discord" to "Discord",
        "discor" to "Discord",
        "diskor" to "Discord",
        "netflix" to "Netflix",
        "neflix" to "Netflix",
        "net flix" to "Netflix",
        "twitch" to "Twitch",
        "tuich" to "Twitch",
        "twich" to "Twitch",
        "chrome" to "Chrome",
        "crom" to "Chrome",
        "crome" to "Chrome",
        "google chrome" to "Chrome",
        "gugol crom" to "Chrome",
        "navegador" to "Chrome",
        "gmail" to "Gmail",
        "yimail" to "Gmail",
        "yimeil" to "Gmail",
        "g mail" to "Gmail",
        "correo" to "Gmail",
        "drive" to "Google Drive",
        "draiv" to "Google Drive",
        "google drive" to "Google Drive",
        "calendario" to "Calendar",
        "google calendar" to "Calendar",
        "maps" to "Maps",
        "mapas" to "Maps",
        "google maps" to "Maps",
        "gugol maps" to "Maps",
        "camara" to "Camara",
        "galeria" to "Galeria",
        "calculadora" to "Calculadora",
        "reloj" to "Reloj",
        "ajustes" to "Ajustes",
        "configuracion" to "Ajustes",
        "termux" to "Termux",
        "termus" to "Termux",
        "termu" to "Termux",
        "tailscale" to "Tailscale",
        "tail scale" to "Tailscale",
        "taileskeil" to "Tailscale",
        "macrodroid" to "MacroDroid",
        "telefono" to "Telefono",
        "mensajes" to "Mensajes",
        "mis archivos" to "Mis archivos",
        "archivos" to "Mis archivos",
        "instagram" to "Instagram",
        "instagran" to "Instagram",
        "insta" to "Instagram",
        "tiktok" to "TikTok",
        "tik tok" to "TikTok",
        "tic toc" to "TikTok",
        "tictoc" to "TikTok",
        "x" to "X",
        "twitter" to "X",
        "tuiter" to "X",
        "equis" to "X",
        "telegram" to "Telegram",
        "telegran" to "Telegram",
        "facebook" to "Facebook",
        "feisbuk" to "Facebook",
        "feis" to "Facebook",
        "notas" to "Notas",
        "samsung notes" to "Notas",
        "keep" to "Notas",
        "contactos" to "Contactos",
    )

    fun normalize(text: String): String {
        val decomposed = Normalizer.normalize(text.trim().lowercase(), Normalizer.Form.NFD)
        val noMarks = buildString(decomposed.length) {
            for (ch in decomposed) {
                if (Character.getType(ch) != Character.NON_SPACING_MARK.toInt()) {
                    append(ch)
                }
            }
        }
        return noMarks.replace(Regex("""[¿?¡!.,;:()\"']+"""), " ").replace(Regex("""\s+"""), " ").trim()
    }

    fun stripWakeWord(rawText: String): String {
        var cleaned = rawText.trim()
        repeat(2) {
            cleaned = cleaned.replaceFirst(WAKE_PREFIX_REGEX, "").trim()
        }
        return cleaned
    }

    fun resolveKnownAppAlias(appQuery: String): String? {
        val norm = normalize(appQuery)
        if (norm.isEmpty()) return null
        return APP_ALIASES[norm]
    }

    fun route(
        rawText: String,
        installedAppMatcher: ((String) -> Boolean)? = null,
    ): VoiceCommand {
        val stripped = stripWakeWord(rawText)
        val norm = normalize(stripped)
        if (norm.length < 2 || norm in CANCEL_PHRASES ||
            norm.startsWith("cancelar ") || norm.startsWith("olvidalo ") || norm.startsWith("no importa ")
        ) {
            return VoiceCommand.Cancel
        }

        if (norm in OPEN_ASTRO_PHRASES) {
            return VoiceCommand.OpenAstroHome
        }

        val (targetNode, textWithoutNode) = extractTargetNode(stripped, norm)
        val normBody = normalize(textWithoutNode)

        if (normBody in STATUS_PHRASES ||
            listOf("como vas", "que estas haciendo", "que hay activo", "dime el estado", "que tareas hay")
                .any { it in normBody }
        ) {
            return VoiceCommand.QueryStatus(targetNode)
        }

        // Only launch standalone Android apps when NOT explicitly targeting a remote PC and NOT an AI task
        if (targetNode == TargetNode.DEFAULT) {
            matchOpenApp(textWithoutNode.ifBlank { stripped }, installedAppMatcher)?.let { return it }
        }

        val newChatMatch = NEW_CHAT_REGEX.matchEntire(normBody)
        if (newChatMatch != null) {
            val rem = newChatMatch.groupValues[1].trim()
            val promptOut = rem.ifBlank { textWithoutNode }
            return VoiceCommand.SendToNode(targetNode, promptOut, newConversation = true)
        }

        val currentChatMatch = CURRENT_CHAT_REGEX.matchEntire(normBody)
        if (currentChatMatch != null) {
            val rem = currentChatMatch.groupValues[1].trim()
            return VoiceCommand.SendToNode(targetNode, rem, newConversation = false)
        }

        val finalPrompt = textWithoutNode.trim().ifBlank { stripped }
        return VoiceCommand.SendToNode(targetNode, finalPrompt, newConversation = true)
    }

    private fun extractTargetNode(original: String, norm: String): Pair<TargetNode, String> {
        val rules = listOf(
            S24_HINT_REGEX to TargetNode.S24,
            A54_HINT_REGEX to TargetNode.A54,
            LOCAL_HINT_REGEX to TargetNode.LOCAL,
            MIGUEL2_HINT_REGEX to TargetNode.MIGUEL2,
            MIGUEL_HINT_REGEX to TargetNode.MIGUEL,
        )
        for ((regex, node) in rules) {
            if (regex.containsMatchIn(norm)) {
                val cleaned = original.replace(regex, " ").replace(Regex("""\s+"""), " ").trim()
                return node to cleaned
            }
        }
        return TargetNode.DEFAULT to original.trim()
    }

    private fun matchOpenApp(
        stripped: String,
        installedAppMatcher: ((String) -> Boolean)?,
    ): VoiceCommand.OpenApp? {
        val clean = stripped.trim().trimEnd('.', '!', '?')
        val normClean = normalize(clean)
        if (normClean.isEmpty() || AI_TASK_HINT_REGEX.containsMatchIn(normClean)) {
            return null
        }

        var appRaw = ""
        var searchRaw = ""

        val inApp = IN_APP_PLAY_REGEX.matchEntire(normClean)
        if (inApp != null) {
            searchRaw = extractOriginalAfterVerb(clean, inApp.groupValues[1], isInApp = true)
            appRaw = inApp.groupValues[2].replace(Regex("""^(?:el|la|los|las)\s+"""), "").trim()
            if (GENERIC_MUSIC_REGEX.matches(normalize(searchRaw))) searchRaw = ""
        } else {
            val openPlay = OPEN_AND_PLAY_REGEX.matchEntire(normClean)
            if (openPlay != null) {
                appRaw = openPlay.groupValues[1].replace(Regex("""^(?:el|la)\s+"""), "").trim()
                searchRaw = extractOriginalAfterVerb(clean, openPlay.groupValues[2], isInApp = false)
                if (GENERIC_MUSIC_REGEX.matches(normalize(searchRaw))) searchRaw = ""
            } else if (GENERIC_MUSIC_CMD_REGEX.matches(normClean)) {
                appRaw = "youtube music"
            } else {
                val direct = DIRECT_APP_REGEX.matchEntire(normClean)
                if (direct != null) {
                    appRaw = direct.groupValues[1].trim()
                }
            }
        }

        if (appRaw.isBlank()) return null

        val knownDisplay = resolveKnownAppAlias(appRaw)
        if (knownDisplay != null) {
            return VoiceCommand.OpenApp(appQuery = knownDisplay, searchQuery = searchRaw)
        }
        if (normalize(appRaw).length >= 3 && installedAppMatcher != null && installedAppMatcher(appRaw)) {
            return VoiceCommand.OpenApp(appQuery = appRaw, searchQuery = searchRaw)
        }
        return null
    }

    private fun extractOriginalAfterVerb(clean: String, fallbackNorm: String, isInApp: Boolean): String {
        val pattern = if (isInApp) {
            Regex("""^(?:pon|pone|ponme|reproduce|busca|buscar|escucha|escuchar)\s+(.+?)\s+en\s+.+$""", RegexOption.IGNORE_CASE)
        } else {
            Regex("""^(?:abre|abrir|abreme|inicia|lanza|ejecuta)\s+.+?\s+y\s+(?:pon|pone|reproduce|busca)\s+(.+)$""", RegexOption.IGNORE_CASE)
        }
        return pattern.matchEntire(clean)?.groupValues?.get(1)?.trim() ?: fallbackNorm
    }
}
