package br.faixaoculta.app

import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.View
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayInputStream
import java.io.File
import java.io.FileInputStream
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLDecoder
import java.net.URLEncoder
import java.util.Locale

class MainActivity : AppCompatActivity() {

    companion object {
        private const val LOCAL_HOST = "appassets.androidplatform.net"
        private const val FAIXA_ENTRY = "https://$LOCAL_HOST/faixa/index.html"
        private const val LEITOR_ENTRY = "https://$LOCAL_HOST/leitor/index.html"
        private const val LEITOR_REMOTE_PREFIX = "https://fabiomg-pixel.github.io/leitor/"
        // Copia publicada do site: usada quando um arquivo nao esta no pacote offline
        // (capas de edicoes antigas, Melhores do Ano, arquivo, guias de meses anteriores).
        private const val FAIXA_REMOTE_BASE = "https://fabiomg-pixel.github.io/Faixa_Oculta_Antigravity/"
        private const val LEITOR_REMOTE_BASE = "https://fabiomg-pixel.github.io/leitor/"
        private val CAPA_RE = Regex("^capas/[0-9a-f]{32}\\.jpg$")
    }

    private lateinit var store: OfflineStore
    private lateinit var syncManager: SyncManager
    private lateinit var webView: WebView
    private lateinit var statusText: TextView
    private lateinit var btnSwitch: TextView
    private lateinit var progressBar: ProgressBar

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var inLeitor = false
    private var isSyncing = false

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        store = OfflineStore(this)
        syncManager = SyncManager(this, store)

        webView = findViewById(R.id.webview)
        statusText = findViewById(R.id.status_text)
        btnSwitch = findViewById(R.id.btn_switch)
        progressBar = findViewById(R.id.sync_progress)

        findViewById<TextView>(R.id.btn_sync).setOnClickListener { runSync(manual = true) }
        findViewById<TextView>(R.id.btn_settings).setOnClickListener { openSettingsDialog() }
        btnSwitch.setOnClickListener { toggleApp() }

        setupWebView()
        SyncWorker.schedule(this, store.wifiOnly)

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (webView.canGoBack()) {
                    webView.goBack()
                } else if (inLeitor) {
                    openFaixa()
                } else {
                    isEnabled = false
                    onBackPressedDispatcher.onBackPressed()
                }
            }
        })

        updateStatusBar()
        if (store.hasOfflineFaixa()) {
            openFaixa()
            // Sync silencioso em background se houver rede permitida
            if (syncManager.isConnected(requireWifi = store.wifiOnly)) {
                runSync(manual = false)
            }
        } else {
            showEmptyState()
            runSync(manual = true)
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun setupWebView() {
        val s = webView.settings
        s.javaScriptEnabled = true
        s.domStorageEnabled = true
        s.databaseEnabled = true
        s.allowFileAccess = false
        s.allowContentAccess = false
        s.mediaPlaybackRequiresUserGesture = false
        s.cacheMode = WebSettings.LOAD_DEFAULT
        s.mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE

        webView.webViewClient = object : WebViewClient() {

            override fun shouldInterceptRequest(
                view: WebView,
                request: WebResourceRequest
            ): WebResourceResponse? {
                val uri = request.url ?: return null

                // 1. Servir Faixa Oculta e Leitor direto do disco local
                if (uri.host == LOCAL_HOST) {
                    val path = uri.path ?: return null
                    if (path.startsWith("/faixa/")) {
                        val rel = path.removePrefix("/faixa/").ifEmpty { "index.html" }
                        val local = store.localFaixaFile(rel)
                        if (local.isFile) return serveLocalFile(local)
                        // Fora do pacote offline: busca no site publicado (se houver rede).
                        // Capas sao imutaveis (nome = MD5), entao ficam guardadas para uso offline.
                        return serveRemoteFile(FAIXA_REMOTE_BASE, rel, if (CAPA_RE.matches(rel)) local else null)
                    }
                    if (path.startsWith("/leitor/")) {
                        val rel = path.removePrefix("/leitor/").ifEmpty { "index.html" }
                        val local = store.localLeitorFile(rel)
                        if (local.isFile) return serveLocalFile(local)
                        return serveRemoteFile(LEITOR_REMOTE_BASE, rel, null)
                    }
                }

                // 2. Interceptar download de PDFs privados do GitHub e devolver copia local offline
                if (uri.host == "api.github.com") {
                    val segs = uri.pathSegments
                    if (segs.size >= 5 && segs[0] == "repos" && segs[3] == "contents") {
                        val repo = "${segs[1]}/${segs[2]}"
                        val rawPath = segs.subList(4, segs.size)
                            .joinToString("/") { URLDecoder.decode(it, "UTF-8") }
                        val localPdf = store.localPdfFile(repo, rawPath)
                        if (localPdf.isFile && localPdf.length() > 10240L) {
                            return WebResourceResponse(
                                "application/pdf",
                                null,
                                200,
                                "OK",
                                mapOf(
                                    "Access-Control-Allow-Origin" to "*",
                                    "Access-Control-Allow-Headers" to "Authorization, Accept, X-GitHub-Api-Version",
                                    "Cache-Control" to "no-store"
                                ),
                                FileInputStream(localPdf)
                            )
                        }
                    }
                }

                return super.shouldInterceptRequest(view, request)
            }

            override fun shouldOverrideUrlLoading(
                view: WebView,
                request: WebResourceRequest
            ): Boolean {
                val url = request.url.toString()

                // Redireciona links para o app Leitor para a instancia offline local
                if (url.startsWith(LEITOR_REMOTE_PREFIX)) {
                    val localUrl = url.replaceFirst(
                        LEITOR_REMOTE_PREFIX,
                        "https://$LOCAL_HOST/leitor/"
                    )
                    inLeitor = true
                    updateStatusBar()
                    view.loadUrl(localUrl)
                    return true
                }

                if (url.startsWith("https://$LOCAL_HOST/")) {
                    inLeitor = url.contains("/leitor/")
                    updateStatusBar()
                    return false
                }

                // Links externos (YouTube, Spotify, Stremio, reportagens originais) abrem no sistema
                return try {
                    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                    true
                } catch (_: Exception) {
                    Toast.makeText(
                        this@MainActivity,
                        "Não foi possível abrir o link externo",
                        Toast.LENGTH_SHORT
                    ).show()
                    true
                }
            }

            override fun onPageFinished(view: WebView, url: String?) {
                super.onPageFinished(view, url)
                if (url != null && url.startsWith("https://$LOCAL_HOST/")) {
                    inLeitor = url.contains("/leitor/")
                    updateStatusBar()
                    injectGithubTokenIfConfigured(view)
                }
            }
        }
    }

    private fun injectGithubTokenIfConfigured(view: WebView) {
        val tok = store.githubToken
        if (tok.isEmpty()) return
        val escaped = tok.replace("\\", "\\\\").replace("'", "\\'")
        val js = """
            try {
                if (!localStorage.getItem('fo-sync-token')) {
                    localStorage.setItem('fo-sync-token', '$escaped');
                }
            } catch (e) {}
        """.trimIndent()
        view.evaluateJavascript(js, null)
    }

    private fun serveLocalFile(file: File): WebResourceResponse? {
        if (!file.isFile) return null
        val mime = guessMime(file.name)
        val encoding = if (mime.startsWith("text/") || mime == "application/json" ||
            mime == "application/javascript" || mime == "image/svg+xml"
        ) "UTF-8" else null
        return WebResourceResponse(
            mime,
            encoding,
            200,
            "OK",
            mapOf(
                "Access-Control-Allow-Origin" to "*",
                "Cache-Control" to "no-cache"
            ),
            FileInputStream(file)
        )
    }

    /**
     * Busca no site publicado um arquivo que nao veio no pacote offline.
     * Sem rede ou com erro, devolve 404 (a pagina mostra o marcador da capa, como no site).
     * Se [cacheTo] for dado, grava uma copia local para as proximas aberturas.
     */
    private fun serveRemoteFile(base: String, rel: String, cacheTo: File?): WebResourceResponse {
        val headers = mapOf("Access-Control-Allow-Origin" to "*", "Cache-Control" to "no-cache")
        val notFound = WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", headers, ByteArrayInputStream(ByteArray(0)))
        if (rel.split('/').any { it == ".." || it.isEmpty() }) return notFound
        val url = base + rel.split('/').joinToString("/") { URLEncoder.encode(it, "UTF-8").replace("+", "%20") }
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(url).openConnection() as HttpURLConnection).apply {
                connectTimeout = 10000
                readTimeout = 20000
                instanceFollowRedirects = true
                setRequestProperty("User-Agent", "FaixaOcultaAndroid/1.0")
            }
            if (conn.responseCode !in 200..299) return notFound
            val bytes = conn.inputStream.use { it.readBytes() }
            if (cacheTo != null && bytes.isNotEmpty()) {
                try {
                    cacheTo.parentFile?.mkdirs()
                    val tmp = File(cacheTo.parentFile, "${cacheTo.name}.tmp")
                    tmp.writeBytes(bytes)
                    if (!tmp.renameTo(cacheTo)) { tmp.copyTo(cacheTo, overwrite = true); tmp.delete() }
                } catch (_: Exception) { }
            }
            val mime = guessMime(rel.substringAfterLast('/'))
            val encoding = if (mime.startsWith("text/") || mime == "application/json" ||
                mime == "application/javascript" || mime == "image/svg+xml") "UTF-8" else null
            WebResourceResponse(mime, encoding, 200, "OK", headers, ByteArrayInputStream(bytes))
        } catch (_: Exception) {
            notFound
        } finally {
            conn?.disconnect()
        }
    }

    private fun guessMime(name: String): String {
        return when (name.substringAfterLast('.', "").lowercase(Locale.ROOT)) {
            "html", "htm" -> "text/html"
            "js", "mjs" -> "application/javascript"
            "css" -> "text/css"
            "json" -> "application/json"
            "svg" -> "image/svg+xml"
            "png" -> "image/png"
            "jpg", "jpeg" -> "image/jpeg"
            "webp" -> "image/webp"
            "mp3" -> "audio/mpeg"
            "pdf" -> "application/pdf"
            "woff2" -> "font/woff2"
            else -> "application/octet-stream"
        }
    }

    private fun openFaixa() {
        inLeitor = false
        updateStatusBar()
        webView.loadUrl(FAIXA_ENTRY)
    }

    private fun openLeitor() {
        if (!store.hasOfflineLeitor()) {
            Toast.makeText(this, "Leitor ainda não baixado. Toque em Sincronizar.", Toast.LENGTH_SHORT).show()
            return
        }
        inLeitor = true
        updateStatusBar()
        webView.loadUrl(LEITOR_ENTRY)
    }

    private fun toggleApp() {
        if (inLeitor) openFaixa() else openLeitor()
    }

    private fun updateStatusBar() {
        btnSwitch.text = if (inLeitor) getString(R.string.btn_back_faixa) else getString(R.string.btn_open_leitor)
        val prefix = if (inLeitor) "Leitor" else "Faixa Oculta"
        statusText.text = "$prefix · ${store.lastSyncLabel}"
    }

    private fun showEmptyState() {
        val html = """
            <!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
            <meta name="viewport" content="width=device-width,initial-scale=1">
            <style>
              body{background:#F3EEE4;color:#161412;font-family:Georgia,serif;display:flex;
                   align-items:center;justify-content:center;min-height:90vh;margin:0;padding:24px;text-align:center;}
              h1{font-size:22px;margin:0 0 8px;}
              p{color:#6F685D;font-size:14px;line-height:1.5;max-width:340px;}
            </style></head><body><div>
              <h1>Faixa Oculta</h1>
              <p>Baixando a edição do dia, os áudios, o app Leitor e os PDFs para uso offline…</p>
            </div></body></html>
        """.trimIndent()
        webView.loadDataWithBaseURL(null, html, "text/html", "UTF-8", null)
    }

    private fun runSync(manual: Boolean) {
        if (isSyncing) return
        isSyncing = true
        progressBar.visibility = View.VISIBLE
        progressBar.progress = 2
        if (manual) statusText.text = "Sincronizando…"

        scope.launch {
            val result = withContext(Dispatchers.IO) {
                syncManager.sync(manual = manual) { pct, label ->
                    scope.launch {
                        progressBar.progress = pct
                        if (manual) statusText.text = label
                    }
                }
            }
            isSyncing = false
            progressBar.visibility = View.GONE
            updateStatusBar()
            if (manual || result.downloadedFiles > 0 || result.downloadedPdfs > 0) {
                Toast.makeText(this@MainActivity, result.message, Toast.LENGTH_LONG).show()
            }
            if (result.success && (result.downloadedFiles > 0 || !inLeitor && webView.url?.startsWith("https://$LOCAL_HOST/") != true)) {
                if (!inLeitor && store.hasOfflineFaixa()) openFaixa()
            }
        }
    }

    private fun openSettingsDialog() {
        val pad = (20 * resources.displayMetrics.density).toInt()
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad / 2, pad, pad / 2)
        }

        val info = TextView(this).apply {
            val mb = store.totalCacheBytes() / (1024.0 * 1024.0)
            text = String.format(Locale("pt", "BR"), "Último sync: %s\nEspaço offline: %.1f MB\nRetenção: 3 dias (boletins/áudio/jornais) + semana e cultura vigentes.", store.lastSyncLabel, mb)
            textSize = 13f
            setPadding(0, 0, 0, pad / 2)
        }
        layout.addView(info)

        val tokenLabel = TextView(this).apply {
            text = "Token GitHub (fo-sync-token) para baixar PDFs privados:"
            textSize = 12f
        }
        layout.addView(tokenLabel)

        val tokenInput = EditText(this).apply {
            hint = "github_pat_..."
            setText(store.githubToken)
            isSingleLine = true
        }
        layout.addView(tokenInput)

        val cbWifi = CheckBox(this).apply {
            text = "Sincronizar automaticamente só no Wi-Fi"
            isChecked = store.wifiOnly
        }
        val cbAudio = CheckBox(this).apply {
            text = "Baixar boletins em áudio (MP3)"
            isChecked = store.includeAudio
        }
        val cbPdfs = CheckBox(this).apply {
            text = "Baixar Jornais e Revistas em PDF (para o Leitor)"
            isChecked = store.includePdfs
        }
        layout.addView(cbWifi)
        layout.addView(cbAudio)
        layout.addView(cbPdfs)

        AlertDialog.Builder(this)
            .setTitle("Opções Offline")
            .setView(layout)
            .setPositiveButton("Salvar") { _, _ ->
                store.githubToken = tokenInput.text.toString()
                store.wifiOnly = cbWifi.isChecked
                store.includeAudio = cbAudio.isChecked
                store.includePdfs = cbPdfs.isChecked
                SyncWorker.schedule(this, store.wifiOnly)
                Toast.makeText(this, "Preferências salvas", Toast.LENGTH_SHORT).show()
            }
            .setNeutralButton("Limpar cache") { _, _ ->
                store.clearAllCache()
                updateStatusBar()
                showEmptyState()
                Toast.makeText(this, "Cache offline apagado", Toast.LENGTH_SHORT).show()
            }
            .setNegativeButton("Fechar", null)
            .show()
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }
}
