package br.faixaoculta.app

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import java.io.File

class OfflineStore(private val context: Context) {

    val faixaDir: File = File(context.filesDir, "web/faixa").apply { mkdirs() }
    val leitorDir: File = File(context.filesDir, "web/leitor").apply { mkdirs() }
    val pdfsDir: File = File(context.filesDir, "pdfs").apply { mkdirs() }
    val syncStateFile: File = File(context.filesDir, "sync_state.json")

    private val prefs: SharedPreferences = createPrefs(context)

    private fun createPrefs(ctx: Context): SharedPreferences {
        return try {
            val masterKey = MasterKey.Builder(ctx)
                .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
                .build()
            EncryptedSharedPreferences.create(
                ctx,
                "faixa_oculta_secure_prefs",
                masterKey,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
            )
        } catch (_: Exception) {
            ctx.getSharedPreferences("faixa_oculta_prefs", Context.MODE_PRIVATE)
        }
    }

    var githubToken: String
        get() = prefs.getString("gh_token", "") ?: ""
        set(value) = prefs.edit().putString("gh_token", value.trim()).apply()

    var wifiOnly: Boolean
        get() = prefs.getBoolean("wifi_only", true)
        set(value) = prefs.edit().putBoolean("wifi_only", value).apply()

    var includeAudio: Boolean
        get() = prefs.getBoolean("include_audio", true)
        set(value) = prefs.edit().putBoolean("include_audio", value).apply()

    var includePdfs: Boolean
        get() = prefs.getBoolean("include_pdfs", true)
        set(value) = prefs.edit().putBoolean("include_pdfs", value).apply()

    var lastSyncLabel: String
        get() = prefs.getString("last_sync_label", "Ainda não sincronizado") ?: "Ainda não sincronizado"
        set(value) = prefs.edit().putString("last_sync_label", value).apply()

    var lastDataVersion: String
        get() = prefs.getString("last_data_version", "") ?: ""
        set(value) = prefs.edit().putString("last_data_version", value).apply()

    fun hasOfflineFaixa(): Boolean = File(faixaDir, "index.html").isFile

    fun hasOfflineLeitor(): Boolean = File(leitorDir, "index.html").isFile

    fun localFaixaFile(relPath: String): File {
        val clean = relPath.trimStart('/')
        return File(faixaDir, clean)
    }

    fun localLeitorFile(relPath: String): File {
        val clean = relPath.trimStart('/')
        return File(leitorDir, clean)
    }

    fun localPdfFile(repo: String, path: String): File {
        val safeRepo = repo.replace(Regex("[^a-zA-Z0-9._/-]"), "_")
        val cleanPath = path.trimStart('/')
        return File(pdfsDir, "$safeRepo/$cleanPath")
    }

    fun totalCacheBytes(): Long = folderSize(faixaDir) + folderSize(leitorDir) + folderSize(pdfsDir)

    private fun folderSize(dir: File): Long {
        if (!dir.exists()) return 0L
        var sum = 0L
        dir.walkTopDown().forEach { f ->
            if (f.isFile) sum += f.length()
        }
        return sum
    }

    fun clearAllCache() {
        faixaDir.deleteRecursively()
        leitorDir.deleteRecursively()
        pdfsDir.deleteRecursively()
        syncStateFile.delete()
        faixaDir.mkdirs()
        leitorDir.mkdirs()
        pdfsDir.mkdirs()
        lastSyncLabel = "Cache limpo"
        lastDataVersion = ""
    }
}
