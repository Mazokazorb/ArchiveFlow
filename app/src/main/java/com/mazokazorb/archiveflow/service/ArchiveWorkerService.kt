package com.mazokazorb.archiveflow.service

import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.os.IBinder
import android.os.PowerManager
import android.provider.MediaStore
import androidx.core.app.NotificationCompat
import com.mazokazorb.archiveflow.ArchiveFlowApp
import com.mazokazorb.archiveflow.MainActivity
import com.mazokazorb.archiveflow.data.ArchiveRemoteFile
import com.mazokazorb.archiveflow.data.JobHistoryRepository
import com.mazokazorb.archiveflow.data.JobQueueState
import com.mazokazorb.archiveflow.data.TransferDirection
import com.mazokazorb.archiveflow.data.UploadJob
import com.mazokazorb.archiveflow.data.UploadMetadata
import com.mazokazorb.archiveflow.data.UploadStatus
import com.mazokazorb.archiveflow.data.formatBytes
import com.mazokazorb.archiveflow.data.formatSpeed
import com.mazokazorb.archiveflow.python.IaEngine
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

class ArchiveWorkerService : Service() {

    companion object {
        private const val ACTION_START_UPLOAD = "com.mazokazorb.archiveflow.START_UPLOAD"
        private const val ACTION_RESUME_UPLOAD = "com.mazokazorb.archiveflow.RESUME_UPLOAD"
        private const val ACTION_START_DOWNLOAD = "com.mazokazorb.archiveflow.START_DOWNLOAD"
        private const val ACTION_CANCEL_JOB = "com.mazokazorb.archiveflow.CANCEL_JOB"
        private const val ACTION_PAUSE_JOB = "com.mazokazorb.archiveflow.PAUSE_JOB"
        private const val EXTRA_JOB_ID = "extra_job_id"
        private const val EXTRA_FILES_URIS = "extra_files_uris"
        private const val EXTRA_FILES_NAMES = "extra_files_names"
        private const val EXTRA_DOWNLOAD_FILES_JSON = "extra_download_files_json"
        private const val EXTRA_SKIP_EXISTING = "extra_skip_existing"
        private const val EXTRA_METADATA_JSON = "extra_metadata_json"
        private const val EXTRA_QUEUE_DERIVE = "extra_queue_derive"
        private const val EXTRA_IDENTIFIER = "extra_identifier"
        private const val EXTRA_TITLE = "extra_title"
        private const val NOTIFICATION_ID = 4041

        private val _activeJobs = MutableStateFlow<List<UploadJob>>(emptyList())
        val activeJobs: StateFlow<List<UploadJob>> = _activeJobs.asStateFlow()

        private val _historyJobs = MutableStateFlow<List<UploadJob>>(emptyList())
        val historyJobs: StateFlow<List<UploadJob>> = _historyJobs.asStateFlow()

        fun refreshHistory(context: Context) {
            val activeIds = _activeJobs.value.mapTo(HashSet()) { it.jobId }
            _historyJobs.value = JobHistoryRepository(context).loadHistory().filterNot { it.jobId in activeIds }
        }

        fun deleteHistoryJob(context: Context, jobId: String) {
            val repo = JobHistoryRepository(context)
            repo.deleteJob(jobId)
            File(context.filesDir, "upload_staging/$jobId").deleteRecursively()
            File(context.filesDir, "upload_states/$jobId.json").delete()
            _historyJobs.value = repo.loadHistory()
        }

        fun clearHistory(context: Context) {
            JobHistoryRepository(context).clearHistory()
            File(context.filesDir, "upload_staging").deleteRecursively()
            File(context.filesDir, "upload_states").deleteRecursively()
            _historyJobs.value = emptyList()
        }

        fun enqueueResumeUpload(context: Context, jobId: String) {
            val intent = Intent(context, ArchiveWorkerService::class.java).apply {
                action = ACTION_RESUME_UPLOAD
                putExtra(EXTRA_JOB_ID, jobId)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun enqueueUpload(
            context: Context,
            uris: List<Uri>,
            names: List<String>,
            metadata: UploadMetadata
        ) {
            val jobId = UUID.randomUUID().toString().take(8)
            val metaObj = if (metadata.isExistingItem) {
                JSONObject()
            } else {
                JSONObject().apply {
                    put("title", metadata.title.ifBlank { metadata.identifier })
                    if (metadata.description.isNotBlank()) put("description", metadata.description)
                    put("mediatype", metadata.mediatype)
                    if (metadata.collection.isNotBlank()) put("collection", metadata.collection)
                    if (metadata.subjects.isNotBlank()) {
                        val tags = metadata.subjects.split(",").map { it.trim() }.filter { it.isNotBlank() }
                        put("subject", JSONArray(tags))
                    }
                    if (metadata.creator.isNotBlank()) put("creator", metadata.creator)
                    if (metadata.licenseUrl.isNotBlank()) put("licenseurl", metadata.licenseUrl)
                }
            }

            val intent = Intent(context, ArchiveWorkerService::class.java).apply {
                action = ACTION_START_UPLOAD
                putExtra(EXTRA_JOB_ID, jobId)
                putExtra(EXTRA_IDENTIFIER, metadata.identifier)
                putExtra(EXTRA_TITLE, metadata.title.ifBlank { metadata.identifier })
                putStringArrayListExtra(EXTRA_FILES_URIS, ArrayList(uris.map { it.toString() }))
                putStringArrayListExtra(EXTRA_FILES_NAMES, ArrayList(names))
                putExtra(EXTRA_METADATA_JSON, metaObj.toString())
                putExtra(EXTRA_QUEUE_DERIVE, metadata.queueDerive)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun enqueueDownload(
            context: Context,
            identifier: String,
            title: String,
            files: List<ArchiveRemoteFile>,
            skipExisting: Boolean = true
        ) {
            val jobId = UUID.randomUUID().toString().take(8)
            val arr = JSONArray()
            files.forEach { f ->
                arr.put(JSONObject().apply {
                    put("name", f.name)
                    put("size", f.sizeBytes)
                })
            }
            val intent = Intent(context, ArchiveWorkerService::class.java).apply {
                action = ACTION_START_DOWNLOAD
                putExtra(EXTRA_JOB_ID, jobId)
                putExtra(EXTRA_IDENTIFIER, identifier)
                putExtra(EXTRA_TITLE, title.ifBlank { identifier })
                putExtra(EXTRA_DOWNLOAD_FILES_JSON, arr.toString())
                putExtra(EXTRA_SKIP_EXISTING, skipExisting)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun cancelJob(context: Context, jobId: String) {
            val intent = Intent(context, ArchiveWorkerService::class.java).apply {
                action = ACTION_CANCEL_JOB
                putExtra(EXTRA_JOB_ID, jobId)
            }
            context.startService(intent)
        }

        fun pauseJob(context: Context, jobId: String) {
            val intent = Intent(context, ArchiveWorkerService::class.java).apply {
                action = ACTION_PAUSE_JOB
                putExtra(EXTRA_JOB_ID, jobId)
            }
            context.startService(intent)
        }
    }

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private lateinit var iaEngine: IaEngine
    private lateinit var historyRepo: JobHistoryRepository
    private var wakeLock: PowerManager.WakeLock? = null
    private val stateLock = Any()

    override fun onCreate() {
        super.onCreate()
        iaEngine = IaEngine(this)
        historyRepo = JobHistoryRepository(this)
        val activeIds = _activeJobs.value.mapTo(HashSet()) { it.jobId }
        _historyJobs.value = historyRepo.loadHistory().filterNot { it.jobId in activeIds }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START_UPLOAD -> handleStartUpload(intent)
            ACTION_RESUME_UPLOAD -> handleResumeUpload(intent)
            ACTION_START_DOWNLOAD -> handleStartDownload(intent)
            ACTION_CANCEL_JOB -> {
                val jobId = intent.getStringExtra(EXTRA_JOB_ID) ?: return START_NOT_STICKY
                iaEngine.cancelJob(jobId)
            }
            ACTION_PAUSE_JOB -> {
                val jobId = intent.getStringExtra(EXTRA_JOB_ID) ?: return START_NOT_STICKY
                iaEngine.pauseJob(jobId)
            }
        }
        return START_NOT_STICKY
    }

    private fun handleStartUpload(intent: Intent) {
        val jobId = intent.getStringExtra(EXTRA_JOB_ID) ?: return
        val identifier = intent.getStringExtra(EXTRA_IDENTIFIER) ?: return
        val title = intent.getStringExtra(EXTRA_TITLE) ?: identifier
        val uriStrings = intent.getStringArrayListExtra(EXTRA_FILES_URIS) ?: arrayListOf()
        val names = intent.getStringArrayListExtra(EXTRA_FILES_NAMES) ?: arrayListOf()
        val metadataJson = intent.getStringExtra(EXTRA_METADATA_JSON) ?: "{}"
        val queueDerive = intent.getBooleanExtra(EXTRA_QUEUE_DERIVE, true)

        acquireWakeLock()
        startForegroundNotification("Preparando upload: $identifier", 0, true, false)

        val initialJob = UploadJob(
            jobId = jobId,
            identifier = identifier,
            title = title,
            direction = TransferDirection.UPLOAD,
            status = UploadStatus.PREPARING,
            totalFiles = uriStrings.size,
            lastMessage = "Preparando arquivos locais..."
        )
        _activeJobs.update { JobQueueState.upsertJob(it, initialJob, prepend = true) }

        serviceScope.launch {
            val stagingDir = File(filesDir, "upload_staging/$jobId").apply { mkdirs() }
            try {
                val filesArr = JSONArray()
                uriStrings.forEachIndexed { idx, uriStr ->
                    val uri = Uri.parse(uriStr)
                    val remoteName = (names.getOrNull(idx) ?: "arquivo_$idx").trim().trimStart('/')
                    val safeLocalName = remoteName.replace("/", "_")
                    val destFile = File(stagingDir, safeLocalName)
                    updateJob(jobId) { job ->
                        job.copy(
                            fileIndex = idx + 1,
                            currentFile = remoteName,
                            lastMessage = "Preparando arquivo ${idx + 1}/${uriStrings.size}: $remoteName"
                        )
                    }
                    contentResolver.openInputStream(uri)?.use { input ->
                        destFile.outputStream().use { output ->
                            input.copyTo(output, bufferSize = 64 * 1024)
                        }
                    } ?: throw IllegalStateException("Não foi possível abrir o arquivo: $remoteName")
                    filesArr.put(JSONObject().apply {
                        put("path", destFile.absolutePath)
                        put("name", remoteName)
                    })
                }

                iaEngine.uploadItemBlocking(
                    jobId = jobId,
                    identifier = identifier,
                    filesJson = filesArr.toString(),
                    metadataJson = metadataJson,
                    queueDerive = queueDerive,
                    listener = object : IaEngine.ProgressListener {
                        override fun onProgress(jsonPayload: String) {
                            processProgressEvent(jsonPayload, isDownload = false)
                        }
                    }
                )
            } catch (e: Throwable) {
                updateJob(jobId) { job ->
                    job.copy(
                        status = UploadStatus.FAILED,
                        lastMessage = "Erro ao preparar arquivos: ${e.message}",
                        logs = job.logs + "[${timestamp()}] Erro Kotlin: ${e.stackTraceToString()}"
                    )
                }
            } finally {
                val finalStatus = _activeJobs.value.firstOrNull { it.jobId == jobId }?.status
                if (finalStatus == UploadStatus.COMPLETED) {
                    stagingDir.deleteRecursively()
                    File(filesDir, "upload_states/$jobId.json").delete()
                }
                finalizeFinishedJobs()
            }
        }
    }

    private fun handleResumeUpload(intent: Intent) {
        val jobId = intent.getStringExtra(EXTRA_JOB_ID) ?: return
        if (_activeJobs.value.any { it.jobId == jobId }) return

        val prevJob = historyRepo.loadHistory().firstOrNull { it.jobId == jobId }
        val identifier = prevJob?.identifier ?: jobId
        val title = prevJob?.title ?: identifier

        acquireWakeLock()
        startForegroundNotification("Retomando upload: $identifier", 0, true, false)

        val resumedJob = (prevJob ?: UploadJob(
            jobId = jobId,
            identifier = identifier,
            title = title,
            direction = TransferDirection.UPLOAD,
            resumable = true
        )).copy(
            status = UploadStatus.PREPARING,
            phase = "RESUMING",
            speedBps = 0L,
            etaSeconds = -1,
            resumable = true,
            lastMessage = "Retomando transferência a partir do estado salvo...",
            logs = (prevJob?.logs ?: emptyList()) + "[${timestamp()}] Retomando upload a partir do estado salvo..."
        )
        synchronized(stateLock) {
            val partition = JobQueueState.moveJobToActive(_activeJobs.value, _historyJobs.value, resumedJob)
            _activeJobs.value = partition.active
            _historyJobs.value = partition.history
        }

        serviceScope.launch {
            val stagingDir = File(filesDir, "upload_staging/$jobId")
            try {
                iaEngine.resumeUploadBlocking(
                    jobId = jobId,
                    listener = object : IaEngine.ProgressListener {
                        override fun onProgress(jsonPayload: String) {
                            processProgressEvent(jsonPayload, isDownload = false)
                        }
                    }
                )
            } catch (e: Throwable) {
                updateJob(jobId) { job ->
                    job.copy(
                        status = UploadStatus.FAILED,
                        lastMessage = "Erro ao retomar upload: ${e.message}",
                        logs = job.logs + "[${timestamp()}] Erro Kotlin (resume): ${e.stackTraceToString()}"
                    )
                }
            } finally {
                val finalStatus = _activeJobs.value.firstOrNull { it.jobId == jobId }?.status
                if (finalStatus == UploadStatus.COMPLETED) {
                    stagingDir.deleteRecursively()
                    File(filesDir, "upload_states/$jobId.json").delete()
                }
                finalizeFinishedJobs()
            }
        }
    }

    private fun handleStartDownload(intent: Intent) {
        val jobId = intent.getStringExtra(EXTRA_JOB_ID) ?: return
        val identifier = intent.getStringExtra(EXTRA_IDENTIFIER) ?: return
        val title = intent.getStringExtra(EXTRA_TITLE) ?: identifier
        val filesJson = intent.getStringExtra(EXTRA_DOWNLOAD_FILES_JSON) ?: "[]"
        val skipExisting = intent.getBooleanExtra(EXTRA_SKIP_EXISTING, true)
        val filesArr = JSONArray(filesJson)

        acquireWakeLock()
        startForegroundNotification("Preparando download: $identifier", 0, true, true)

        val initialJob = UploadJob(
            jobId = jobId,
            identifier = identifier,
            title = title,
            direction = TransferDirection.DOWNLOAD,
            status = UploadStatus.PREPARING,
            totalFiles = filesArr.length(),
            lastMessage = "Iniciando download..."
        )
        _activeJobs.update { JobQueueState.upsertJob(it, initialJob, prepend = true) }

        serviceScope.launch {
            val stagingDir = File(cacheDir, "download_staging/$jobId").apply { mkdirs() }
            try {
                val filteredArr = JSONArray()
                val skippedLogs = mutableListOf<String>()
                for (i in 0 until filesArr.length()) {
                    val obj = filesArr.getJSONObject(i)
                    val rName = obj.getString("name")
                    val rSize = obj.optLong("size", 0L)
                    if (skipExisting && isAlreadyDownloaded(identifier, rName, rSize)) {
                        skippedLogs.add("[${timestamp()}] Pulando $rName (já existe com mesmo tamanho)")
                    } else {
                        filteredArr.put(obj)
                    }
                }
                if (skippedLogs.isNotEmpty()) {
                    updateJob(jobId) { it.copy(logs = it.logs + skippedLogs, lastMessage = skippedLogs.last()) }
                }
                if (filteredArr.length() == 0) {
                    updateJob(jobId) {
                        it.copy(
                            status = UploadStatus.COMPLETED,
                            percent = 100f,
                            lastMessage = "Todos os arquivos já estavam salvos em Downloads/ArchiveFlow/$identifier",
                            logs = it.logs + "[${timestamp()}] Todos os arquivos selecionados já existiam localmente."
                        )
                    }
                } else {
                    iaEngine.downloadItemFilesBlocking(
                        jobId = jobId,
                        identifier = identifier,
                        filesJson = filteredArr.toString(),
                        stagingDir = stagingDir.absolutePath,
                    listener = object : IaEngine.DownloadListener {
                        override fun onProgress(jsonPayload: String) {
                            processProgressEvent(jsonPayload, isDownload = true)
                        }

                        override fun onFileDownloaded(localPath: String, remoteName: String) {
                            saveFileToPublicDownloads(File(localPath), identifier, remoteName)
                            File(localPath).delete()
                        }
                    }
                    )
                }
            } catch (e: Throwable) {
                updateJob(jobId) { job ->
                    job.copy(
                        status = UploadStatus.FAILED,
                        lastMessage = "Erro no download: ${e.message}",
                        logs = job.logs + "[${timestamp()}] Erro Kotlin: ${e.stackTraceToString()}"
                    )
                }
            } finally {
                stagingDir.deleteRecursively()
                finalizeFinishedJobs()
            }
        }
    }

    private fun isAlreadyDownloaded(identifier: String, remoteName: String, expectedSize: Long): Boolean {
        val fileNameOnly = remoteName.substringAfterLast("/")
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val cleanRelativeDir = if (remoteName.contains("/")) {
                val sub = remoteName.substringBeforeLast("/")
                "${Environment.DIRECTORY_DOWNLOADS}/ArchiveFlow/$identifier/$sub/"
            } else {
                "${Environment.DIRECTORY_DOWNLOADS}/ArchiveFlow/$identifier/"
            }
            val projection = arrayOf(MediaStore.Downloads._ID, MediaStore.Downloads.SIZE)
            val selection = "${MediaStore.Downloads.DISPLAY_NAME} = ? AND ${MediaStore.Downloads.RELATIVE_PATH} = ?"
            val args = arrayOf(fileNameOnly, cleanRelativeDir)
            contentResolver.query(MediaStore.Downloads.EXTERNAL_CONTENT_URI, projection, selection, args, null)?.use { c ->
                if (c.moveToFirst()) {
                    val size = c.getLong(c.getColumnIndexOrThrow(MediaStore.Downloads.SIZE))
                    expectedSize <= 0L || size == expectedSize
                } else {
                    false
                }
            } ?: false
        } else {
            val base = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: filesDir
            val dest = File(base, "ArchiveFlow/$identifier/$fileNameOnly")
            dest.exists() && (expectedSize <= 0L || dest.length() == expectedSize)
        }
    }

    private fun saveFileToPublicDownloads(sourceFile: File, identifier: String, remoteName: String) {
        if (!sourceFile.exists()) return
        val cleanRelativeDir = if (remoteName.contains("/")) {
            val sub = remoteName.substringBeforeLast("/")
            "${Environment.DIRECTORY_DOWNLOADS}/ArchiveFlow/$identifier/$sub"
        } else {
            "${Environment.DIRECTORY_DOWNLOADS}/ArchiveFlow/$identifier"
        }
        val fileNameOnly = remoteName.substringAfterLast("/")

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val values = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, fileNameOnly)
                put(MediaStore.Downloads.RELATIVE_PATH, cleanRelativeDir)
                put(MediaStore.Downloads.IS_PENDING, 1)
            }
            val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            if (uri != null) {
                contentResolver.openOutputStream(uri)?.use { out ->
                    sourceFile.inputStream().use { input ->
                        input.copyTo(out, bufferSize = 64 * 1024)
                    }
                }
                values.clear()
                values.put(MediaStore.Downloads.IS_PENDING, 0)
                contentResolver.update(uri, values, null, null)
            }
        } else {
            val base = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: filesDir
            val destDir = File(base, "ArchiveFlow/$identifier").apply { mkdirs() }
            val dest = File(destDir, fileNameOnly)
            sourceFile.copyTo(dest, overwrite = true)
        }
    }

    private fun processProgressEvent(jsonPayload: String, isDownload: Boolean) {
        val obj = JSONObject(jsonPayload)
        val jobId = obj.getString("job_id")
        val status = runCatching { UploadStatus.valueOf(obj.getString("status")) }
            .getOrDefault(if (isDownload) UploadStatus.DOWNLOADING else UploadStatus.UPLOADING)
        val phase = obj.optString("phase", "")
        val bytesSent = obj.optLong("bytes_sent", 0L)
        val confirmedBytes = obj.optLong("confirmed_bytes", 0L)
        val totalBytes = obj.optLong("total_bytes", 0L)
        val rawPct = obj.optDouble("percent", 0.0).toFloat()
        val percent = if (rawPct.isNaN() || rawPct.isInfinite()) 0f else rawPct.coerceIn(0f, 100f)
        val speedBps = obj.optLong("speed_bps", 0L)
        val eta = obj.optInt("eta_seconds", -1)
        val cooldownSeconds = obj.optInt("cooldown_seconds", 0)
        val currentFile = obj.optString("current_file", "")
        val fileIndex = obj.optInt("file_index", 0)
        val totalFiles = obj.optInt("total_files", 0)
        val resumable = obj.optBoolean("resumable", false)
        val message = obj.optString("message", "")

        updateJob(jobId) { existing ->
            val newLogs = if (message.isNotBlank() && existing.logs.lastOrNull()?.endsWith(message.lines().first()) != true) {
                val ts = timestamp()
                val splitLines = message.lines().mapIndexed { i, line ->
                    if (i == 0) "[$ts] $line" else "  $line"
                }
                (existing.logs + splitLines).takeLast(120)
            } else {
                existing.logs
            }
            existing.copy(
                status = status,
                phase = phase,
                bytesSent = bytesSent,
                confirmedBytes = confirmedBytes,
                totalBytes = totalBytes,
                percent = percent,
                speedBps = speedBps,
                etaSeconds = eta,
                cooldownSeconds = cooldownSeconds,
                currentFile = currentFile,
                fileIndex = fileIndex,
                totalFiles = totalFiles,
                resumable = resumable || existing.resumable,
                lastMessage = message.lines().firstOrNull() ?: message,
                logs = newLogs
            )
        }

        if (status in setOf(UploadStatus.UPLOADING, UploadStatus.PENDING, UploadStatus.UPLOADED, UploadStatus.PARTS_COMPLETED, UploadStatus.FINALIZING, UploadStatus.FINALIZED, UploadStatus.DOWNLOADING, UploadStatus.VERIFYING, UploadStatus.PENDING_VERIFICATION, UploadStatus.RETRYING_VERIFICATION, UploadStatus.COOLDOWN)) {
            val verb = when {
                isDownload -> "Baixando"
                status == UploadStatus.COOLDOWN -> "Aguardando servidor (${cooldownSeconds}s)"
                status == UploadStatus.UPLOADED || status == UploadStatus.PARTS_COMPLETED -> "Partes enviadas"
                status == UploadStatus.FINALIZED -> "Multipart finalizado"
                status == UploadStatus.FINALIZING -> "Consolidando"
                status == UploadStatus.VERIFYING || status == UploadStatus.PENDING_VERIFICATION || status == UploadStatus.RETRYING_VERIFICATION -> "Confirmando"
                else -> "Enviando"
            }
            val contentText = "$currentFile • ${formatBytes(bytesSent)}/${formatBytes(totalBytes)} (${formatSpeed(speedBps)})"
            updateNotification("$verb ${obj.optString("identifier")}", contentText, percent.toInt(), status in setOf(UploadStatus.FINALIZING, UploadStatus.FINALIZED, UploadStatus.VERIFYING, UploadStatus.PENDING_VERIFICATION, UploadStatus.RETRYING_VERIFICATION, UploadStatus.COOLDOWN), isDownload)
        }
    }

    private fun updateJob(jobId: String, transform: (UploadJob) -> UploadJob) {
        _activeJobs.update { list ->
            JobQueueState.updateJob(list, jobId, transform)
        }
    }

    private fun finalizeFinishedJobs() {
        val finishedToNotify: List<UploadJob>
        val shouldStopService: Boolean
        synchronized(stateLock) {
            val finished = _activeJobs.value.filter { JobQueueState.isTerminalOrPaused(it.status) }
            finished.forEach { job ->
                historyRepo.saveJob(job)
            }
            val finishedIds = finished.mapTo(HashSet()) { it.jobId }
            _activeJobs.update { list ->
                list.filterNot { it.jobId in finishedIds }.distinctBy { it.jobId }
            }
            val stillActiveIds = _activeJobs.value.mapTo(HashSet()) { it.jobId }
            _historyJobs.value = historyRepo.loadHistory().filterNot { it.jobId in stillActiveIds }
            finishedToNotify = finished.filter {
                it.status == UploadStatus.COMPLETED ||
                    it.status == UploadStatus.VERIFIED ||
                    it.status == UploadStatus.FAILED
            }
            shouldStopService = _activeJobs.value.isEmpty()
        }

        finishedToNotify.forEach { postCompletionNotification(it) }

        if (shouldStopService) {
            releaseWakeLock()
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
        }
    }

    private fun startForegroundNotification(text: String, progress: Int, indeterminate: Boolean, isDownload: Boolean) {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE
        )
        val icon = if (isDownload) android.R.drawable.stat_sys_download else android.R.drawable.stat_sys_upload
        val notification = NotificationCompat.Builder(this, ArchiveFlowApp.UPLOAD_CHANNEL_ID)
            .setContentTitle("ArchiveFlow em segundo plano")
            .setContentText(text)
            .setSmallIcon(icon)
            .setContentIntent(openIntent)
            .setOngoing(true)
            .setProgress(100, progress, indeterminate)
            .build()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun updateNotification(title: String, text: String, progress: Int, indeterminate: Boolean, isDownload: Boolean) {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE
        )
        val icon = if (isDownload) android.R.drawable.stat_sys_download else android.R.drawable.stat_sys_upload
        val notification = NotificationCompat.Builder(this, ArchiveFlowApp.UPLOAD_CHANNEL_ID)
            .setContentTitle(title)
            .setContentText(text)
            .setSmallIcon(icon)
            .setContentIntent(openIntent)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setProgress(100, progress.coerceIn(0, 100), indeterminate)
            .build()

        val manager = getSystemService(NotificationManager::class.java)
        manager.notify(NOTIFICATION_ID, notification)
    }

    private fun postCompletionNotification(job: UploadJob) {
        val openIntent = PendingIntent.getActivity(
            this,
            job.jobId.hashCode(),
            Intent(this, MainActivity::class.java).apply {
                putExtra("extra_open_tab", 2)
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val isDownload = job.direction == TransferDirection.DOWNLOAD
        val title = when {
            job.status == UploadStatus.FAILED -> "Falha na transferência: ${job.identifier}"
            isDownload -> "Download concluído: ${job.identifier}"
            else -> "Upload concluído: ${job.identifier}"
        }
        val text = when {
            job.status == UploadStatus.FAILED -> job.lastMessage
            isDownload -> "Salvo em Downloads/ArchiveFlow/${job.identifier}"
            else -> "Publicado em archive.org/details/${job.identifier}"
        }
        val notification = NotificationCompat.Builder(this, ArchiveFlowApp.COMPLETION_CHANNEL_ID)
            .setContentTitle(title)
            .setContentText(text)
            .setSmallIcon(if (isDownload) android.R.drawable.stat_sys_download_done else android.R.drawable.stat_sys_upload_done)
            .setContentIntent(openIntent)
            .setAutoCancel(true)
            .build()
        val manager = getSystemService(NotificationManager::class.java)
        manager.notify(4100 + (job.jobId.hashCode() and 0x0FFF), notification)
    }

    private fun acquireWakeLock() {
        if (wakeLock?.isHeld == true) return
        val pm = getSystemService(POWER_SERVICE) as PowerManager
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "ArchiveFlow::UploadWakeLock").apply {
            acquire(4 * 60 * 60 * 1000L)
        }
    }

    private fun releaseWakeLock() {
        if (wakeLock?.isHeld == true) {
            wakeLock?.release()
        }
        wakeLock = null
    }

    private fun timestamp(): String = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())

    override fun onDestroy() {
        releaseWakeLock()
        serviceScope.cancel()
        super.onDestroy()
    }
}
