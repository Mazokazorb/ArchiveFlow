package com.mazokazorb.archiveflow.ui.screens

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.mazokazorb.archiveflow.data.*
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MetricsScreen(
    activeJobs: List<UploadJob>,
    historyJobs: List<UploadJob>,
    onCancelJob: (String) -> Unit,
    onPauseJob: (String) -> Unit,
    onResumeJob: (String) -> Unit,
    onDeleteHistoryJob: (String) -> Unit,
    onClearHistory: () -> Unit
) {
    val context = LocalContext.current
    val clipboard = LocalClipboardManager.current
    val snackbarHostState = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    var inspectedJob by remember { mutableStateOf<UploadJob?>(null) }
    var showClearConfirm by remember { mutableStateOf(false) }
    val crashFile = remember { java.io.File(context.filesDir, "last_crash.txt") }
    var crashText by remember { mutableStateOf(if (crashFile.exists()) runCatching { crashFile.readText() }.getOrDefault("") else "") }

    fun copyJobLogs(job: UploadJob) {
        val kind = if (job.direction == TransferDirection.DOWNLOAD) "Download" else "Upload"
        val header = "ArchiveFlow $kind Log | Item: ${job.identifier} | Status: ${job.status} | Arquivos: ${job.fileIndex}/${job.totalFiles} (${formatBytes(job.bytesSent)}/${formatBytes(job.totalBytes)})"
        val body = if (job.logs.isEmpty()) job.lastMessage else job.logs.joinToString("\n")
        clipboard.setText(AnnotatedString("$header\n\n$body"))
        scope.launch {
            snackbarHostState.showSnackbar("Logs copiados para a área de transferência!")
        }
    }

    val partition = remember(activeJobs, historyJobs) {
        JobQueueState.partitionForMetrics(activeJobs, historyJobs)
    }
    val dedupedActive = partition.active
    val visibleHistory = partition.history

    val completedCount = visibleHistory.count { (it.status == UploadStatus.COMPLETED || it.status == UploadStatus.VERIFIED) }
    val totalTransferredBytes = visibleHistory
        .filter { (it.status == UploadStatus.COMPLETED || it.status == UploadStatus.VERIFIED) }
        .sumOf { it.totalBytes } + dedupedActive.sumOf { it.bytesSent }
    val currentSpeedBps = dedupedActive.sumOf { it.speedBps }

    Scaffold(
        snackbarHost = { SnackbarHost(snackbarHostState) },
        containerColor = MaterialTheme.colorScheme.background
    ) { innerPadding ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding)
                .padding(horizontal = 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
            contentPadding = PaddingValues(vertical = 12.dp)
        ) {
            item(key = "metrics_header") {
                Text(
                    text = "Atividade e Métricas",
                    style = MaterialTheme.typography.headlineSmall,
                    fontWeight = FontWeight.Bold
                )
            }

            if (crashText.isNotBlank()) {
                item(key = "last_crash_banner") {
                    Surface(
                        shape = RoundedCornerShape(16.dp),
                        color = MaterialTheme.colorScheme.errorContainer,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(
                                text = "Último erro inesperado registrado:",
                                style = MaterialTheme.typography.labelLarge,
                                color = MaterialTheme.colorScheme.onErrorContainer,
                                fontWeight = FontWeight.Bold
                            )
                            Text(
                                text = crashText.take(400),
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onErrorContainer,
                                maxLines = 4,
                                overflow = TextOverflow.Ellipsis
                            )
                            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                                TextButton(onClick = {
                                    clipboard.setText(AnnotatedString(crashText))
                                    scope.launch { snackbarHostState.showSnackbar("Erro copiado!") }
                                }) {
                                    Text("Copiar erro")
                                }
                                TextButton(onClick = {
                                    runCatching { crashFile.delete() }
                                    crashText = ""
                                }) {
                                    Text("Dispensar")
                                }
                            }
                        }
                    }
                }
            }

            item(key = "metrics_kpi_grid") {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth()) {
                        MetricKpiCard(
                            title = "Em andamento",
                            value = "${dedupedActive.size}",
                            icon = Icons.Rounded.Sync,
                            modifier = Modifier.weight(1f)
                        )
                        MetricKpiCard(
                            title = "Concluídos",
                            value = "$completedCount",
                            icon = Icons.Rounded.CheckCircle,
                            modifier = Modifier.weight(1f)
                        )
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth()) {
                        MetricKpiCard(
                            title = "Velocidade atual",
                            value = formatSpeed(currentSpeedBps),
                            icon = Icons.Rounded.Speed,
                            modifier = Modifier.weight(1f)
                        )
                        MetricKpiCard(
                            title = "Volume transferido",
                            value = formatBytes(totalTransferredBytes),
                            icon = Icons.Rounded.Storage,
                            modifier = Modifier.weight(1f)
                        )
                    }
                }
            }

            if (dedupedActive.isNotEmpty()) {
                item(key = "active_section_header") {
                    Text(
                        text = "Transferências ativas",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.padding(top = 6.dp)
                    )
                }
                items(dedupedActive, key = { JobQueueState.activeKey(it.jobId) }) { job ->
                    ActiveTransferCard(
                        job = job,
                        onPause = { onPauseJob(job.jobId) },
                        onCancel = { onCancelJob(job.jobId) },
                        onInspect = { inspectedJob = job }
                    )
                }
            }

            item(key = "history_section_header") {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 6.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "Histórico recente",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold
                    )
                    if (visibleHistory.isNotEmpty()) {
                        TextButton(
                            onClick = { showClearConfirm = true },
                            colors = ButtonDefaults.textButtonColors(contentColor = MaterialTheme.colorScheme.error)
                        ) {
                            Icon(Icons.Rounded.DeleteSweep, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(modifier = Modifier.width(4.dp))
                            Text("Limpar tudo")
                        }
                    }
                }
            }

            if (visibleHistory.isEmpty() && dedupedActive.isEmpty()) {
                item(key = "metrics_empty_state") {
                    Card(
                        shape = RoundedCornerShape(20.dp),
                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(28.dp),
                            horizontalAlignment = Alignment.CenterHorizontally
                        ) {
                            Icon(
                                Icons.Rounded.CloudDone,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.size(40.dp)
                            )
                            Spacer(modifier = Modifier.height(8.dp))
                            Text("Nenhuma transferência registrada", fontWeight = FontWeight.Medium)
                            Text(
                                "Inicie um upload ou download para acompanhar velocidade, progresso e logs aqui.",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant
                            )
                        }
                    }
                }
            } else {
                items(visibleHistory, key = { JobQueueState.historyKey(it.jobId) }) { job ->
                    HistoryTransferCard(
                        job = job,
                        onOpenUrl = {
                            val url = "https://archive.org/details/${job.identifier}"
                            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                        },
                        onResume = { onResumeJob(job.jobId) },
                        onCopyLogs = { copyJobLogs(job) },
                        onInspect = { inspectedJob = job },
                        onDelete = { onDeleteHistoryJob(job.jobId) }
                    )
                }
            }
        }
    }

    if (showClearConfirm) {
        AlertDialog(
            onDismissRequest = { showClearConfirm = false },
            icon = { Icon(Icons.Rounded.DeleteSweep, contentDescription = null, tint = MaterialTheme.colorScheme.error) },
            title = { Text("Limpar todo o histórico?") },
            text = { Text("Isso removerá todos os registros concluídos, cancelados e com falha desta lista.") },
            confirmButton = {
                Button(
                    onClick = {
                        onClearHistory()
                        showClearConfirm = false
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error)
                ) {
                    Text("Limpar")
                }
            },
            dismissButton = {
                TextButton(onClick = { showClearConfirm = false }) {
                    Text("Cancelar")
                }
            }
        )
    }

    inspectedJob?.let { job ->
        ModalBottomSheet(onDismissRequest = { inspectedJob = null }) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 20.dp, vertical = 12.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = "Detalhes da Execução",
                            style = MaterialTheme.typography.titleLarge,
                            fontWeight = FontWeight.Bold
                        )
                        Text(
                            text = "Item: ${job.identifier}",
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                    FilledTonalButton(
                        onClick = { copyJobLogs(job) },
                        shape = RoundedCornerShape(12.dp)
                    ) {
                        Icon(Icons.Rounded.ContentCopy, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(6.dp))
                        Text("Copiar logs")
                    }
                }
                HorizontalDivider()
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 380.dp)
                        .verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    if (job.logs.isEmpty()) {
                        Text("Sem eventos registrados.", style = MaterialTheme.typography.bodySmall)
                    } else {
                        SelectionContainer {
                            Text(
                                text = job.logs.joinToString("\n"),
                                style = MaterialTheme.typography.bodySmall
                            )
                        }
                    }
                }
                Spacer(modifier = Modifier.height(16.dp))
            }
        }
    }
}

@Composable
private fun MetricKpiCard(
    title: String,
    value: String,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    modifier: Modifier = Modifier
) {
    Card(
        shape = RoundedCornerShape(18.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        modifier = modifier
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    icon,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.size(18.dp)
                )
                Spacer(modifier = Modifier.width(6.dp))
                Text(
                    text = title,
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
            Spacer(modifier = Modifier.height(6.dp))
            Text(
                text = value,
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold
            )
        }
    }
}

@Composable
private fun ActiveTransferCard(
    job: UploadJob,
    onPause: () -> Unit,
    onCancel: () -> Unit,
    onInspect: () -> Unit
) {
    val isDownload = job.direction == TransferDirection.DOWNLOAD
    Card(
        shape = RoundedCornerShape(20.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "${if (isDownload) "Download" else "Upload"} • ${job.title}",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    Text(
                        text = "${job.identifier} • Arquivo ${job.fileIndex}/${job.totalFiles}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                AssistChip(
                    onClick = onInspect,
                    label = { Text("${job.percent.toInt()}%") }
                )
            }

            LinearProgressIndicator(
                progress = { (if (job.percent.isNaN() || job.percent.isInfinite()) 0f else job.percent / 100f).coerceIn(0f, 1f) },
                modifier = Modifier
                    .fillMaxWidth()
                    .height(8.dp)
            )

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = "${formatBytes(job.bytesSent)} / ${formatBytes(job.totalBytes)}",
                    style = MaterialTheme.typography.bodySmall
                )
                Text(
                    text = "${formatSpeed(job.speedBps)} • ETA ${formatEta(job.etaSeconds)}",
                    style = MaterialTheme.typography.bodySmall,
                    fontWeight = FontWeight.Medium,
                    color = MaterialTheme.colorScheme.primary
                )
            }

            if (!isDownload) {
                val stageText = when (job.status) {
                    UploadStatus.PREPARING -> "Etapa local (MD5 / preparação)"
                    UploadStatus.COOLDOWN -> "Congestionamento 503 — aguardando ${job.cooldownSeconds}s"
                    UploadStatus.UPLOADED, UploadStatus.PARTS_COMPLETED -> "Partes enviadas — iniciando consolidação"
                    UploadStatus.FINALIZED -> "Multipart finalizado — aguardando verificação"
                    UploadStatus.FINALIZING -> "Consolidando partes no servidor"
                    UploadStatus.VERIFYING -> "Confirmando integridade no servidor"
                    UploadStatus.PENDING_VERIFICATION, UploadStatus.RETRYING_VERIFICATION -> "Aguardando propagação (verificando)"
                    UploadStatus.RECOVERY_REQUIRED -> "Recuperação necessária (partes preservadas)"
                    else -> "Transmitindo partes"
                }
                Text(
                    text = "$stageText • Confirmado no servidor: ${formatBytes(job.confirmedBytes)} / ${formatBytes(job.totalBytes)}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
            if (job.currentFile.isNotBlank()) {
                val actionLabel = when {
                    isDownload -> "Baixando"
                    job.status == UploadStatus.UPLOADED || job.status == UploadStatus.PARTS_COMPLETED -> "Partes OK"
                    job.status == UploadStatus.FINALIZED -> "Finalizado"
                    job.status == UploadStatus.FINALIZING -> "Consolidando"
                    job.status == UploadStatus.VERIFYING || job.status == UploadStatus.PENDING_VERIFICATION || job.status == UploadStatus.RETRYING_VERIFICATION -> "Verificando"
                    job.status == UploadStatus.RECOVERY_REQUIRED -> "Recuperar"
                    job.status == UploadStatus.PREPARING -> "Preparando"
                    else -> "Enviando"
                }
                Text(
                    text = "$actionLabel: ${job.currentFile}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End
            ) {
                TextButton(onClick = onInspect) {
                    Text("Detalhes")
                }
                if (!isDownload) {
                    TextButton(onClick = onPause) {
                        Text("Pausar")
                    }
                }
                TextButton(
                    onClick = onCancel,
                    colors = ButtonDefaults.textButtonColors(contentColor = MaterialTheme.colorScheme.error)
                ) {
                    Text("Cancelar")
                }
            }
        }
    }
}

@Composable
private fun HistoryTransferCard(
    job: UploadJob,
    onOpenUrl: () -> Unit,
    onResume: () -> Unit,
    onCopyLogs: () -> Unit,
    onInspect: () -> Unit,
    onDelete: () -> Unit
) {
    val isDownload = job.direction == TransferDirection.DOWNLOAD
    val (statusLabel, statusColor) = when (job.status) {
        UploadStatus.COMPLETED, UploadStatus.VERIFIED -> "Verificado" to MaterialTheme.colorScheme.primary
        UploadStatus.PAUSED -> "Pausado" to MaterialTheme.colorScheme.secondary
        UploadStatus.RECOVERY_REQUIRED -> "Recuperar" to MaterialTheme.colorScheme.tertiary
        UploadStatus.CANCELLED -> "Cancelado" to MaterialTheme.colorScheme.onSurfaceVariant
        else -> "Falhou" to MaterialTheme.colorScheme.error
    }

    Card(
        shape = RoundedCornerShape(18.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        modifier = Modifier.fillMaxWidth()
    ) {
        Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "${if (isDownload) "Download" else "Upload"} • ${job.title}",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    Text(
                        text = "${job.identifier} • ${formatBytes(job.totalBytes)}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
                Text(
                    text = statusLabel,
                    style = MaterialTheme.typography.labelMedium,
                    color = statusColor,
                    fontWeight = FontWeight.SemiBold
                )
            }

            if ((job.status == UploadStatus.FAILED || job.status == UploadStatus.RECOVERY_REQUIRED) && job.lastMessage.isNotBlank()) {
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = MaterialTheme.colorScheme.errorContainer,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        text = job.lastMessage,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onErrorContainer,
                        maxLines = 3,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.padding(10.dp)
                    )
                }
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End
            ) {
                TextButton(onClick = onCopyLogs) {
                    Icon(Icons.Rounded.ContentCopy, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(modifier = Modifier.width(4.dp))
                    Text("Copiar logs")
                }
                TextButton(onClick = onInspect) {
                    Text("Detalhes")
                }
                if (job.direction == TransferDirection.UPLOAD && job.resumable && (job.status == UploadStatus.FAILED || job.status == UploadStatus.CANCELLED || job.status == UploadStatus.PAUSED || job.status == UploadStatus.RECOVERY_REQUIRED || job.status == UploadStatus.PENDING_VERIFICATION)) {
                    FilledTonalButton(
                        onClick = onResume,
                        shape = RoundedCornerShape(10.dp)
                    ) {
                        Icon(Icons.Rounded.PlayArrow, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(4.dp))
                        Text("Retomar")
                    }
                }
                if (job.status == UploadStatus.COMPLETED || job.status == UploadStatus.VERIFIED) {
                    TextButton(onClick = onOpenUrl) {
                        Icon(Icons.Rounded.OpenInNew, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(4.dp))
                        Text("Abrir")
                    }
                }
                IconButton(onClick = onDelete) {
                    Icon(
                        Icons.Rounded.DeleteOutline,
                        contentDescription = "Excluir registro",
                        tint = MaterialTheme.colorScheme.error
                    )
                }
            }
        }
    }
}
