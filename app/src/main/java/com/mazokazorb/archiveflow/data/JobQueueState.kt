package com.mazokazorb.archiveflow.data

/**
 * Gerenciador puro de estado e chaves para filas de transferência (ativos vs. histórico).
 *
 * Garante unicidade por [UploadJob.jobId], previne sobreposição entre categorias
 * e gera chaves estáveis com namespace explícito para listas Compose lazy.
 */
object JobQueueState {

    data class MetricsPartition(
        val active: List<UploadJob>,
        val history: List<UploadJob>
    ) {
        fun allLazyKeys(): List<String> =
            active.map { activeKey(it.jobId) } + history.map { historyKey(it.jobId) }
    }

    fun activeKey(jobId: String): String = "active_${jobId.ifBlank { "unknown" }}"

    fun historyKey(jobId: String): String = "history_${jobId.ifBlank { "unknown" }}"

    fun isTerminalOrPaused(status: UploadStatus): Boolean =
        status == UploadStatus.COMPLETED ||
            status == UploadStatus.VERIFIED ||
            status == UploadStatus.FAILED ||
            status == UploadStatus.CANCELLED ||
            status == UploadStatus.PAUSED ||
            status == UploadStatus.RECOVERY_REQUIRED

    fun upsertJob(
        jobs: List<UploadJob>,
        job: UploadJob,
        prepend: Boolean = true
    ): List<UploadJob> {
        val clean = jobs.filterNot { it.jobId == job.jobId }.distinctBy { it.jobId }
        return if (prepend) listOf(job) + clean else clean + job
    }

    fun updateJob(
        jobs: List<UploadJob>,
        jobId: String,
        transform: (UploadJob) -> UploadJob
    ): List<UploadJob> =
        jobs.distinctBy { it.jobId }
            .map { if (it.jobId == jobId) transform(it) else it }

    fun moveJobToHistory(
        activeJobs: List<UploadJob>,
        historyJobs: List<UploadJob>,
        finishedJob: UploadJob
    ): MetricsPartition {
        val nextActive = activeJobs.filterNot { it.jobId == finishedJob.jobId }.distinctBy { it.jobId }
        val nextHistory = upsertJob(historyJobs, finishedJob, prepend = true)
            .filterNot { h -> nextActive.any { it.jobId == h.jobId } }
        return MetricsPartition(active = nextActive, history = nextHistory)
    }

    fun moveJobToActive(
        activeJobs: List<UploadJob>,
        historyJobs: List<UploadJob>,
        resumedJob: UploadJob
    ): MetricsPartition {
        val nextActive = upsertJob(activeJobs, resumedJob, prepend = true)
        val nextHistory = historyJobs.filterNot { it.jobId == resumedJob.jobId }.distinctBy { it.jobId }
        return MetricsPartition(active = nextActive, history = nextHistory)
    }

    fun partitionForMetrics(
        activeJobs: List<UploadJob>,
        historyJobs: List<UploadJob>
    ): MetricsPartition {
        val dedupedActive = activeJobs
            .filter { it.jobId.isNotBlank() }
            .distinctBy { it.jobId }
        val activeIds = dedupedActive.mapTo(HashSet()) { it.jobId }
        val visibleHistory = historyJobs
            .filter { it.jobId.isNotBlank() && it.jobId !in activeIds }
            .distinctBy { it.jobId }
        return MetricsPartition(active = dedupedActive, history = visibleHistory)
    }
}
