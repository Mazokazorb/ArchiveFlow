package com.mazokazorb.archiveflow.ui.screens

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.mazokazorb.archiveflow.data.*

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MetricsScreen(
    activeJobs: List<UploadJob>,
    historyJobs: List<UploadJob>,
    onCancelJob: (String) -> Unit
) {
    val context = LocalContext.current
    var inspectedJob by remember { mutableStateOf<UploadJob?>(null) }

    val completedCount = historyJobs.count { it.status == UploadStatus.COMPLETED }
    val totalUploadedBytes = historyJobs
        .filter { it.status == UploadStatus.COMPLETED }
        .sumOf { it.totalBytes } + activeJobs.sumOf { it.bytesSent }
    val currentSpeedBps = activeJobs.sumOf { it.speedBps }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
        contentPadding = PaddingValues(vertical = 12.dp)
    ) {
        item {
            Text(
                text = "Atividade e Métricas",
                style = MaterialTheme.typography.headlineSmall,
                fontWeight = FontWeight.Bold
            )
        }

        item {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth()) {
                    MetricKpiCard(
                        title = "Em andamento",
                        value = "${activeJobs.size}",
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
                        title = "Volume enviado",
                        value = formatBytes(totalUploadedBytes),
                        icon = Icons.Rounded.Storage,
                        modifier = Modifier.weight(1f)
                    )
                }
            }
        }

        if (activeJobs.isNotEmpty()) {
            item {
                Text(
                    text = "Uploads ativos",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.padding(top = 6.dp)
                )
            }
            items(activeJobs, key = { it.jobId }) { job ->
                ActiveUploadCard(
                    job = job,
                    onCancel = { onCancelJob(job.jobId) },
                    onInspect = { inspectedJob = job }
                )
            }
        }

        item {
            Text(
                text = "Histórico recente",
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(top = 6.dp)
            )
        }

        if (historyJobs.isEmpty() && activeJobs.isEmpty()) {
            item {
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
                        Text("Nenhum upload registrado ainda", fontWeight = FontWeight.Medium)
                        Text(
                            "Inicie um envio na aba Upload para acompanhar velocidade, progresso e detalhes aqui.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant
                        )
                    }
                }
            }
        } else {
            items(historyJobs, key = { it.jobId }) { job ->
                HistoryUploadCard(
                    job = job,
                    onOpenUrl = {
                        val url = "https://archive.org/details/${job.identifier}"
                        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                    },
                    onInspect = { inspectedJob = job }
                )
            }
        }
    }

    inspectedJob?.let { job ->
        ModalBottomSheet(onDismissRequest = { inspectedJob = null }) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 20.dp, vertical = 12.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)
            ) {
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
                HorizontalDivider()
                if (job.logs.isEmpty()) {
                    Text("Sem eventos registrados.", style = MaterialTheme.typography.bodySmall)
                } else {
                    job.logs.takeLast(12).forEach { line ->
                        Text(
                            text = line,
                            style = MaterialTheme.typography.bodySmall
                        )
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
private fun ActiveUploadCard(
    job: UploadJob,
    onCancel: () -> Unit,
    onInspect: () -> Unit
) {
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
                        text = job.title,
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
                progress = { (job.percent / 100f).coerceIn(0f, 1f) },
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

            if (job.currentFile.isNotBlank()) {
                Text(
                    text = "Enviando: ${job.currentFile}",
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
private fun HistoryUploadCard(
    job: UploadJob,
    onOpenUrl: () -> Unit,
    onInspect: () -> Unit
) {
    val (statusLabel, statusColor) = when (job.status) {
        UploadStatus.COMPLETED -> "Concluído" to MaterialTheme.colorScheme.primary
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
                        text = job.title,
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

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End
            ) {
                TextButton(onClick = onInspect) {
                    Text("Detalhes")
                }
                if (job.status == UploadStatus.COMPLETED) {
                    TextButton(onClick = onOpenUrl) {
                        Icon(Icons.Rounded.OpenInNew, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(modifier = Modifier.width(4.dp))
                        Text("Abrir no Archive.org")
                    }
                }
            }
        }
    }
}
