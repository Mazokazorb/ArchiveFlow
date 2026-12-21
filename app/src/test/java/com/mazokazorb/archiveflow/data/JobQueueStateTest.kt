package com.mazokazorb.archiveflow.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.Callable
import java.util.concurrent.Executors

class JobQueueStateTest {

    private fun sampleJob(
        jobId: String,
        identifier: String = "item_$jobId",
        status: UploadStatus = UploadStatus.UPLOADING,
        percent: Float = 0f
    ): UploadJob = UploadJob(
        jobId = jobId,
        identifier = identifier,
        title = "Title $jobId",
        direction = TransferDirection.UPLOAD,
        status = status,
        percent = percent
    )

    @Test
    fun twoJobsWithDifferentIdsProduceDistinctActiveKeys() {
        val j1 = sampleJob("job_001")
        val j2 = sampleJob("job_002")

        var active = emptyList<UploadJob>()
        active = JobQueueState.upsertJob(active, j1)
        active = JobQueueState.upsertJob(active, j2)

        val partition = JobQueueState.partitionForMetrics(active, emptyList())
        assertEquals(2, partition.active.size)
        val keys = partition.allLazyKeys()
        assertEquals(listOf("active_job_002", "active_job_001"), keys)
        assertEquals(keys.size, keys.toSet().size)
    }

    @Test
    fun insertingSameJobTwiceDoesNotDuplicateOrCollideKeys() {
        val first = sampleJob("dup_01", percent = 10f)
        val duplicate = sampleJob("dup_01", percent = 55f)

        var active = emptyList<UploadJob>()
        active = JobQueueState.upsertJob(active, first)
        active = JobQueueState.upsertJob(active, duplicate)

        assertEquals(1, active.size)
        assertEquals(55f, active.first().percent)

        val partition = JobQueueState.partitionForMetrics(listOf(first, duplicate), listOf(first))
        assertEquals(1, partition.active.size)
        assertEquals(0, partition.history.size)
        val keys = partition.allLazyKeys()
        assertEquals(listOf("active_dup_01"), keys)
    }

    @Test
    fun simultaneousJobUpdatesPreserveUniquenessAndConsistency() {
        val lock = Any()
        var active = (1..15).map { idx -> sampleJob("ep_$idx") }
        var history = emptyList<UploadJob>()

        val pool = Executors.newFixedThreadPool(8)
        val tasks = (1..15).map { idx ->
            Callable {
                val id = "ep_$idx"
                repeat(20) { step ->
                    synchronized(lock) {
                        active = JobQueueState.updateJob(active, id) { it.copy(percent = step * 5f) }
                    }
                }
                synchronized(lock) {
                    val finished = active.first { it.jobId == id }.copy(
                        status = UploadStatus.COMPLETED,
                        percent = 100f
                    )
                    val next = JobQueueState.moveJobToHistory(active, history, finished)
                    active = next.active
                    history = next.history
                }
            }
        }
        pool.invokeAll(tasks).forEach { it.get() }
        pool.shutdown()

        val partition = JobQueueState.partitionForMetrics(active, history)
        assertEquals(0, partition.active.size)
        assertEquals(15, partition.history.size)
        val keys = partition.allLazyKeys()
        assertEquals(15, keys.size)
        assertEquals(keys.size, keys.toSet().size)
    }

    @Test
    fun movingJobBetweenCategoriesPreventsOverlapAndKeyCollision() {
        val job = sampleJob("move_99", status = UploadStatus.UPLOADING)
        val initial = JobQueueState.partitionForMetrics(listOf(job), emptyList())
        assertEquals(listOf("active_move_99"), initial.allLazyKeys())

        // Active -> History (Pause / Complete)
        val paused = job.copy(status = UploadStatus.PAUSED, resumable = true)
        val afterPause = JobQueueState.moveJobToHistory(initial.active, initial.history, paused)
        assertTrue(afterPause.active.isEmpty())
        assertEquals(1, afterPause.history.size)
        assertEquals(listOf("history_move_99"), afterPause.allLazyKeys())

        // History -> Active (Resume)
        val resumed = paused.copy(status = UploadStatus.PREPARING, phase = "RESUMING")
        val afterResume = JobQueueState.moveJobToActive(afterPause.active, afterPause.history, resumed)
        assertEquals(1, afterResume.active.size)
        assertTrue(afterResume.history.isEmpty())
        assertEquals(listOf("active_move_99"), afterResume.allLazyKeys())
        assertFalse(afterResume.active.any { a -> afterResume.history.any { h -> h.jobId == a.jobId } })
    }

    @Test
    fun lazyColumnRecompositionSnapshotsNeverEmitDuplicateKeys() {
        var active = (1..15).map { sampleJob("batch_$it") }
        var history = listOf(sampleJob("old_1", status = UploadStatus.COMPLETED))

        val snapshots = mutableListOf<JobQueueState.MetricsPartition>()
        snapshots.add(JobQueueState.partitionForMetrics(active, history))

        // Simula atualizações de progresso e transição de vários itens
        active = JobQueueState.updateJob(active, "batch_1") { it.copy(percent = 42f) }
        snapshots.add(JobQueueState.partitionForMetrics(active, history))

        val finished1 = active.first { it.jobId == "batch_1" }.copy(status = UploadStatus.VERIFIED, percent = 100f)
        val moved1 = JobQueueState.moveJobToHistory(active, history, finished1)
        active = moved1.active
        history = moved1.history
        snapshots.add(JobQueueState.partitionForMetrics(active, history))

        // Simula estado transitório inconsistente (mesmo jobId nos dois fluxos)
        snapshots.add(JobQueueState.partitionForMetrics(active + finished1, history))

        snapshots.forEach { snap ->
            val keys = snap.allLazyKeys()
            assertEquals("Duplicate lazy keys detected in snapshot: $keys", keys.size, keys.toSet().size)
        }
    }
}
