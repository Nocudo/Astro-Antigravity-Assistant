package com.nocudo.astro.mesh

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URL

data class MeshConversation(
    val id: String,
    val title: String,
    val projectName: String,
    val statusBadge: String,
    val isRunning: Boolean,
    val waitingForUser: Boolean,
)

data class MeshStatusResult(
    val ok: Boolean,
    val hostName: String,
    val runningCount: Int = 0,
    val attentionCount: Int = 0,
    val spokenStatus: String = "",
    val conversations: List<MeshConversation> = emptyList(),
    val error: String = "",
)

data class MeshPromptResult(
    val ok: Boolean,
    val hostName: String,
    val message: String,
    val error: String = "",
)

/** Authenticated HTTP JSON client talking to miguel, miguel2, s24, a54, and local over Tailscale (:5765). */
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
                val convList = mutableListOf<MeshConversation>()
                val arr = json.optJSONArray("conversations")
                if (arr != null) {
                    for (i in 0 until arr.length()) {
                        val item = arr.optJSONObject(i) ?: continue
                        val cid = item.optString("id", "").trim()
                        val title = item.optString("title", "").trim()
                            .ifBlank { item.optString("prompt", "").trim() }
                            .ifBlank { cid.take(12) }
                        if (title.isBlank()) continue
                        convList.add(
                            MeshConversation(
                                id = cid,
                                title = title,
                                projectName = item.optString("project_name", "").trim(),
                                statusBadge = item.optString("status_badge", "").trim(),
                                isRunning = item.optBoolean("is_running", false),
                                waitingForUser = item.optBoolean("waiting_for_user", false),
                            ),
                        )
                    }
                }
                MeshStatusResult(
                    ok = true,
                    hostName = json.optString("host", label),
                    runningCount = summary.optInt("running_count", 0),
                    attentionCount = summary.optInt("attention_count", 0),
                    spokenStatus = json.optString("spoken_status", ""),
                    conversations = convList,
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
