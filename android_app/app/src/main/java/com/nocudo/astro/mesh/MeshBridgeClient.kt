package com.nocudo.astro.mesh

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL

data class MeshStatusResult(
    val ok: Boolean,
    val hostName: String,
    val runningCount: Int = 0,
    val attentionCount: Int = 0,
    val spokenStatus: String = "",
    val error: String = "",
)

data class MeshPromptResult(
    val ok: Boolean,
    val hostName: String,
    val message: String,
    val error: String = "",
)

/** Authenticated HTTP JSON client talking to miguel & miguel2 over Tailscale (:5765). */
class MeshBridgeClient {

    suspend fun fetchStatus(hostPort: String, token: String, label: String): MeshStatusResult =
        withContext(Dispatchers.IO) {
            if (token.isBlank()) {
                return@withContext MeshStatusResult(false, label, error = "Falta token de malla en Astro")
            }
            var conn: HttpURLConnection? = null
            try {
                conn = (URL("http://${hostPort.trim()}/api/status").openConnection() as HttpURLConnection).apply {
                    requestMethod = "GET"
                    connectTimeout = 2500
                    readTimeout = 4500
                    setRequestProperty("X-Astro-Token", token)
                }
                val code = conn.responseCode
                val body = (if (code in 200..299) conn.inputStream else conn.errorStream)
                    ?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }.orEmpty()
                if (code !in 200..299) {
                    return@withContext MeshStatusResult(false, label, error = "HTTP $code")
                }
                val json = JSONObject(body)
                val summary = json.optJSONObject("summary") ?: JSONObject()
                MeshStatusResult(
                    ok = true,
                    hostName = json.optString("host", label),
                    runningCount = summary.optInt("running_count", 0),
                    attentionCount = summary.optInt("attention_count", 0),
                    spokenStatus = json.optString("spoken_status", ""),
                )
            } catch (exc: Exception) {
                MeshStatusResult(false, label, error = exc.message ?: "Sin conexión con $label")
            } finally {
                conn?.disconnect()
            }
        }

    suspend fun sendPrompt(
        hostPort: String,
        token: String,
        label: String,
        prompt: String,
        newConversation: Boolean = true,
    ): MeshPromptResult = withContext(Dispatchers.IO) {
        if (token.isBlank()) {
            return@withContext MeshPromptResult(false, label, "", "Falta configurar el token de malla")
        }
        var conn: HttpURLConnection? = null
        try {
            val payload = JSONObject().apply {
                put("prompt", prompt)
                put("new_conversation", newConversation)
                put("auto_send", true)
            }.toString()

            conn = (URL("http://${hostPort.trim()}/api/prompt").openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                doOutput = true
                connectTimeout = 2500
                readTimeout = 8000
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
                setRequestProperty("X-Astro-Token", token)
            }
            OutputStreamWriter(conn.outputStream, Charsets.UTF_8).use { it.write(payload) }
            val code = conn.responseCode
            val body = (if (code in 200..299) conn.inputStream else conn.errorStream)
                ?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }.orEmpty()
            val json = runCatching { JSONObject(body) }.getOrNull() ?: JSONObject()
            if (code in 200..299 && json.optBoolean("ok", false)) {
                val msg = json.optString("message", "Enviado a $label")
                MeshPromptResult(true, json.optString("host", label), msg)
            } else {
                val err = json.optString("error", "Error HTTP $code")
                MeshPromptResult(false, label, "", err)
            }
        } catch (exc: Exception) {
            MeshPromptResult(false, label, "", "No pude conectar con $label: ${exc.message}")
        } finally {
            conn?.disconnect()
        }
    }
}
