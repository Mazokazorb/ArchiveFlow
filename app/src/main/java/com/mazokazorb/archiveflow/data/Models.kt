package com.mazokazorb.archiveflow.data

import android.net.Uri

enum class AppThemeMode {
    DARK,
    LIGHT,
    OLED
}

enum class TransferDirection {
    UPLOAD,
    DOWNLOAD
}

enum class UploadStatus {
    QUEUED,
    PENDING,
    PREPARING,
    UPLOADING,
    UPLOADED,
    PARTS_COMPLETED,
    FINALIZING,
    FINALIZED,
    COOLDOWN,
    PAUSED,
    VERIFYING,
    PENDING_VERIFICATION,
    RETRYING_VERIFICATION,
    RECOVERY_REQUIRED,
    DOWNLOADING,
    VERIFIED,
    COMPLETED,
    FAILED,
    CANCELLED
}

data class AccountState(
    val authenticated: Boolean = false,
    val email: String = "",
    val accessKeyPreview: String = ""
)

data class PickedFile(
    val uri: Uri,
    val displayName: String,
    val sizeBytes: Long,
    val remoteName: String = displayName
)

data class ArchiveRemoteFile(
    val name: String,
    val sizeBytes: Long,
    val format: String,
    val source: String
)

data class ArchiveItemFilesResult(
    val identifier: String,
    val title: String,
    val files: List<ArchiveRemoteFile>
)

data class ArchiveUserList(
    val listId: String,
    val name: String,
    val count: Int
)

data class EditableItemMetadata(
    val identifier: String,
    val title: String = "",
    val description: String = "",
    val collection: String = "",
    val subjects: String = "",
    val creator: String = "",
    val licenseUrl: String = ""
)

data class MetadataPreset(
    val id: String,
    val name: String,
    val mediatype: String = "opensource",
    val collection: String = "opensource",
    val subjects: String = "",
    val creator: String = "",
    val licenseUrl: String = "",
    val queueDerive: Boolean = true
)

data class UploadMetadata(
    val identifier: String,
    val isExistingItem: Boolean = false,
    val title: String = "",
    val description: String = "",
    val mediatype: String = "opensource",
    val collection: String = "opensource",
    val subjects: String = "",
    val creator: String = "",
    val licenseUrl: String = "",
    val queueDerive: Boolean = true
)

data class UploadJob(
    val jobId: String,
    val identifier: String,
    val title: String,
    val direction: TransferDirection = TransferDirection.UPLOAD,
    val status: UploadStatus = UploadStatus.QUEUED,
    val phase: String = "",
    val bytesSent: Long = 0L,
    val confirmedBytes: Long = 0L,
    val totalBytes: Long = 0L,
    val percent: Float = 0f,
    val speedBps: Long = 0L,
    val etaSeconds: Int = -1,
    val cooldownSeconds: Int = 0,
    val currentFile: String = "",
    val fileIndex: Int = 0,
    val totalFiles: Int = 0,
    val resumable: Boolean = false,
    val lastMessage: String = "",
    val logs: List<String> = emptyList(),
    val createdAtMillis: Long = System.currentTimeMillis()
)

data class ArchiveItemSummary(
    val identifier: String,
    val title: String,
    val mediatype: String,
    val downloads: Int,
    val itemSizeBytes: Long,
    val publicDate: String
)

fun formatBytes(bytes: Long): String {
    if (bytes <= 0L) return "0 B"
    val units = arrayOf("B", "KB", "MB", "GB", "TB")
    var value = bytes.toDouble()
    var idx = 0
    while (value >= 1024.0 && idx < units.lastIndex) {
        value /= 1024.0
        idx++
    }
    return if (idx <= 1) "${value.toInt()} ${units[idx]}" else String.format("%.2f %s", value, units[idx])
}

fun formatSpeed(bps: Long): String {
    if (bps <= 0L) return "0 KB/s"
    return "${formatBytes(bps)}/s"
}

fun formatEta(seconds: Int): String {
    if (seconds < 0) return "Calculando..."
    val h = seconds / 3600
    val m = (seconds % 3600) / 60
    val s = seconds % 60
    return when {
        h > 0 -> "${h}h ${m}m"
        m > 0 -> "${m}m ${s}s"
        else -> "${s}s"
    }
}
