package br.faixaoculta.app

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

data class SyncResult(
    val success: Boolean,
    val message: String,
    val downloadedFiles: Int = 0,
    val downloadedPdfs: Int = 0,
    val skippedPdfsNoToken: Int = 0
)

class SyncManager(private val context: Context, private val store: OfflineStore) {

    companion object {
        const val MANIFEST_URL =
            "https://fabiomg-pixel.github.io/Faixa_Oculta_Antigravity/data/offline_manifest.json"
        const val DEFAULT_FAIXA_BASE =
            "https://fabiomg-pixel.github.io/Faixa_Oculta_Antigravity/"
        const val DEFAULT_LEITOR_BASE =
            "https://fabiomg-pixel.github.io/leitor/"
    }

    fun isConnected(requireWifi: Boolean): Boolean {
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val net = cm.activeNetwork ?: return false
        val caps = cm.getNetworkCapabilities(net) ?: return false
        if (!caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) return false
        return if (requireWifi) {
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) ||
                caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)
        } else true
    }

    fun sync(
        manual: Boolean = false,
        onProgress: (percent: Int, label: String) -> Unit = { _, _ -> }
    ): SyncResult {
        if (!isConnected(requireWifi = !manual && store.wifiOnly)) {
            val msg = if (!manual && store.wifiOnly) "Aguardando Wi-Fi" else "Sem conexão"
            return SyncResult(false, msg)
        }

        return try {
            onProgress(2, "Verificando edição...")
            val manifestText = fetchText("$MANIFEST_URL?t=${System.currentTimeMillis()}")
            val manifest = JSONObject(manifestText)

            val baseUrl = manifest.optString("base_url", DEFAULT_FAIXA_BASE).ensureSlash()
            val leitorBase = manifest.optString("leitor_base_url", DEFAULT_LEITOR_BASE).ensureSlash()
            val dataVersion = manifest.optString("versao_dados", "")

            val localState = loadState()
            val nextState = JSONObject()
            val keepFaixaPaths = HashSet<String>()
            val keepPdfFiles = HashSet<String>()

            // 1. Faixa Oculta arquivos
            val arquivos = manifest.optJSONArray("arquivos") ?: JSONArray()
            val toDownload = mutableListOf<JSONObject>()
            for (i in 0 until arquivos.length()) {
                val item = arquivos.getJSONObject(i)
                val cat = item.optString("categoria", "")
                if (cat == "audio" && !store.includeAudio) continue
                val relPath = item.optString("path", "")
                if (relPath.isEmpty()) continue
                keepFaixaPaths.add(relPath)

                val sha1 = item.optString("sha1", "")
                val dest = store.localFaixaFile(relPath)
                if (dest.isFile && localState.optString(relPath, "") == sha1 && sha1.isNotEmpty()) {
                    nextState.put(relPath, sha1)
                } else {
                    toDownload.add(item)
                }
            }

            // 2. Leitor app estatico (index.html + vendor/pdf*.js)
            val leitorArquivos = manifest.optJSONArray("leitor_arquivos") ?: JSONArray()
            val leitorList = mutableListOf<String>()
            for (i in 0 until leitorArquivos.length()) {
                val rel = leitorArquivos.optString(i, "").trimStart('/')
                if (rel.isNotEmpty()) leitorList.add(rel)
            }

            // 3. PDFs privados (Jornais dos ultimos 3 dias + Revistas vigentes)
            val pdfs = manifest.optJSONArray("pdfs_privados") ?: JSONArray()
            val pdfsToDownload = mutableListOf<JSONObject>()
            var skippedNoToken = 0
            val token = store.githubToken
            if (store.includePdfs) {
                for (i in 0 until pdfs.length()) {
                    val p = pdfs.getJSONObject(i)
                    val repo = p.optString("repo", "fabiomg-pixel/faixa-oculta-estado")
                    val path = p.optString("path", "")
                    if (path.isEmpty()) continue
                    val dest = store.localPdfFile(repo, path)
                    keepPdfFiles.add(dest.canonicalPath)
                    if (!dest.isFile || dest.length() < 10240L) {
                        if (token.isNotEmpty()) {
                            pdfsToDownload.add(p)
                        } else {
                            skippedNoToken++
                        }
                    }
                }
            }

            val totalSteps = (toDownload.size + leitorList.size + pdfsToDownload.size).coerceAtLeast(1)
            var done = 0
            var downloadedFiles = 0
            var downloadedPdfs = 0

            // Baixar arquivos do Faixa Oculta
            for (item in toDownload) {
                val relPath = item.getString("path")
                val sha1 = item.optString("sha1", "")
                val url = baseUrl + encodePath(relPath)
                val dest = store.localFaixaFile(relPath)
                onProgress(
                    5 + (done * 80 / totalSteps),
                    "Baixando ${relPath.substringAfterLast('/')} (${done + 1}/$totalSteps)"
                )
                downloadToFile(url, dest)
                if (sha1.isNotEmpty()) nextState.put(relPath, sha1)
                downloadedFiles++
                done++
            }

            // Baixar arquivos do Leitor (sempre atualiza se manual ou ausente)
            for (rel in leitorList) {
                val dest = store.localLeitorFile(rel)
                if (!dest.isFile || manual) {
                    onProgress(
                        5 + (done * 80 / totalSteps),
                        "Atualizando Leitor: ${rel.substringAfterLast('/')}"
                    )
                    try {
                        downloadToFile(leitorBase + encodePath(rel), dest)
                        downloadedFiles++
                    } catch (_: Exception) {
                        // Se ja houver copia local, mantem
                        if (!dest.isFile) throw Exception("Falha ao baixar Leitor: $rel")
                    }
                }
                done++
            }

            // Baixar PDFs privados
            for (p in pdfsToDownload) {
                val repo = p.optString("repo", "fabiomg-pixel/faixa-oculta-estado")
                val ref = p.optString("ref", "pdfs")
                val path = p.getString("path")
                val titulo = p.optString("titulo", path.substringAfterLast('/'))
                val apiUrl =
                    "https://api.github.com/repos/$repo/contents/${encodePath(path)}?ref=${URLEncoder.encode(ref, "UTF-8")}"
                val dest = store.localPdfFile(repo, path)
                onProgress(5 + (done * 80 / totalSteps), "PDF: $titulo")
                try {
                    downloadToFile(
                        apiUrl,
                        dest,
                        headers = mapOf(
                            "Authorization" to "Bearer $token",
                            "Accept" to "application/vnd.github.raw",
                            "X-GitHub-Api-Version" to "2022-11-28"
                        ),
                        validatePdf = true
                    )
                    downloadedPdfs++
                } catch (_: Exception) {
                    // Continua com os demais PDFs sem abortar o boletim inteiro
                }
                done++
            }

            // Salvar estado e limpar arquivos fora da janela de retencao
            store.syncStateFile.writeText(nextState.toString())
            pruneExpiredFaixaFiles(keepFaixaPaths)
            if (store.includePdfs && keepPdfFiles.isNotEmpty()) {
                pruneExpiredPdfs(keepPdfFiles)
            }

            val stamp = SimpleDateFormat("dd/MM HH:mm", Locale("pt", "BR")).format(Date())
            store.lastDataVersion = dataVersion
            store.lastSyncLabel = if (dataVersion.isNotEmpty()) "$dataVersion · $stamp" else stamp

            onProgress(100, "Pronto")
            val summary = buildString {
                append("Atualizado ($stamp): ")
                append("$downloadedFiles arq.")
                if (downloadedPdfs > 0) append(", $downloadedPdfs PDF(s)")
                if (skippedNoToken > 0) append(" · configure o token p/ $skippedNoToken PDF(s)")
            }
            SyncResult(true, summary, downloadedFiles, downloadedPdfs, skippedNoToken)
        } catch (e: Exception) {
            SyncResult(false, "Erro no sync: ${e.message ?: "falha de rede"}")
        }
    }

    private fun pruneExpiredFaixaFiles(keepRelPaths: Set<String>) {
        val base = store.faixaDir.canonicalFile
        base.walkTopDown().forEach { f ->
            if (!f.isFile) return@forEach
            val rel = f.canonicalFile.relativeTo(base).path.replace(File.separatorChar, '/')
            if (rel !in keepRelPaths) {
                f.delete()
            }
        }
    }

    private fun pruneExpiredPdfs(keepCanonicalPaths: Set<String>) {
        store.pdfsDir.walkTopDown().forEach { f ->
            if (f.isFile && f.canonicalPath !in keepCanonicalPaths) {
                f.delete()
            }
        }
    }

    private fun loadState(): JSONObject {
        return try {
            if (store.syncStateFile.isFile) JSONObject(store.syncStateFile.readText())
            else JSONObject()
        } catch (_: Exception) {
            JSONObject()
        }
    }

    private fun fetchText(urlStr: String): String {
        val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
            connectTimeout = 15000
            readTimeout = 30000
            setRequestProperty("User-Agent", "FaixaOcultaAndroid/1.0")
            useCaches = false
        }
        try {
            val code = conn.responseCode
            if (code !in 200..299) throw Exception("HTTP $code em offline_manifest.json")
            return conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } finally {
            conn.disconnect()
        }
    }

    private fun downloadToFile(
        urlStr: String,
        dest: File,
        headers: Map<String, String> = emptyMap(),
        validatePdf: Boolean = false
    ) {
        dest.parentFile?.mkdirs()
        val tmp = File(dest.parentFile, "${dest.name}.tmp")
        val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
            connectTimeout = 20000
            readTimeout = 60000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "FaixaOcultaAndroid/1.0")
            headers.forEach { (k, v) -> setRequestProperty(k, v) }
            useCaches = false
        }
        try {
            val code = conn.responseCode
            if (code !in 200..299) throw Exception("HTTP $code")
            conn.inputStream.use { input ->
                FileOutputStream(tmp).use { output ->
                    val buf = ByteArray(16384)
                    var read: Int
                    while (input.read(buf).also { read = it } != -1) {
                        output.write(buf, 0, read)
                    }
                    output.flush()
                }
            }
            if (validatePdf) {
                val head = ByteArray(4)
                tmp.inputStream().use { it.read(head) }
                if (String(head, Charsets.US_ASCII) != "%PDF") {
                    tmp.delete()
                    throw Exception("Arquivo recebido não é um PDF válido")
                }
            }
            if (dest.exists()) dest.delete()
            if (!tmp.renameTo(dest)) {
                tmp.copyTo(dest, overwrite = true)
                tmp.delete()
            }
        } catch (e: Exception) {
            tmp.delete()
            throw e
        } finally {
            conn.disconnect()
        }
    }

    private fun encodePath(path: String): String {
        return path.trimStart('/')
            .split("/")
            .joinToString("/") { seg -> URLEncoder.encode(seg, "UTF-8").replace("+", "%20") }
    }

    private fun String.ensureSlash(): String = if (endsWith("/")) this else "$this/"
}
