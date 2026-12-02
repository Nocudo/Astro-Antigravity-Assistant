package com.nocudo.astro.audio

import android.content.Context
import android.util.Log
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.vosk.Model
import java.io.File
import java.io.IOException

/** Extracts the bundled offline Spanish Vosk model from APK assets once and opens it cleanly. */
object VoskModelManager {
    private const val TAG = "AstroVoskModel"
    private const val ASSET_MODEL_DIR = "vosk-model-small-es-0.42"
    private const val READY_MARKER = ".ready"

    suspend fun loadOrExtractModel(context: Context): Model = withContext(Dispatchers.IO) {
        val appCtx = context.applicationContext
        val targetDir = File(appCtx.filesDir, ASSET_MODEL_DIR)
        val marker = File(targetDir, READY_MARKER)
        if (!marker.exists() || !File(targetDir, "am").exists()) {
            val tmpDir = File(appCtx.filesDir, ".tmp_$ASSET_MODEL_DIR")
            if (tmpDir.exists()) tmpDir.deleteRecursively()
            if (targetDir.exists()) targetDir.deleteRecursively()
            copyAssetDir(appCtx, ASSET_MODEL_DIR, tmpDir)
            if (!tmpDir.renameTo(targetDir)) {
                tmpDir.copyRecursively(targetDir, overwrite = true)
                tmpDir.deleteRecursively()
            }
            marker.writeText("1")
            Log.i(TAG, "Extracted Vosk model to ${targetDir.absolutePath}")
        }
        Model(targetDir.absolutePath)
    }

    private fun copyAssetDir(context: Context, assetPath: String, destDir: File) {
        val am = context.assets
        val entries = am.list(assetPath) ?: throw IOException("Missing asset path: $assetPath")
        if (entries.isEmpty()) {
            destDir.parentFile?.mkdirs()
            am.open(assetPath).use { input ->
                destDir.outputStream().use { output ->
                    input.copyTo(output, bufferSize = 32768)
                }
            }
            return
        }
        if (!destDir.exists() && !destDir.mkdirs()) {
            throw IOException("Cannot create dir ${destDir.absolutePath}")
        }
        for (child in entries) {
            copyAssetDir(context, "$assetPath/$child", File(destDir, child))
        }
    }
}
