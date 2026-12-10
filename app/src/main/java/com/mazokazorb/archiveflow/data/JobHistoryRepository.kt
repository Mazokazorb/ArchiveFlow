package com.mazokazorb.archiveflow.data

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

class JobHistoryRepository(context: Context) {

    private val prefs = context.getSharedPreferences("archiveflow_history", Context.MODE_PRIVATE)

    fun loadHistory(): List<UploadJob> {
        val raw = prefs.getString("jobs_json", "[]") ?: "[]"
        val arr = JSONArray(raw)
        val result = mutableListOf<UploadJob>()
        for (i in 0 until arr.length()) {
            val obj = arr.getJSONObject(i)
            val logsArr = obj.optJSONArray("logs") ?: JSONArray()
            val logs = (0 until logsArr.length()).map { logsArr.getString(it) }
            result.add(
                UploadJob(
                    jobId = obj.getString("jobId"),
                    identifier = obj.getString("identifier"),
                    title = obj.optString("title", obj.getString("identifier")),
                    direction = runCatching { TransferDirection.valueOf(obj.optString("direction", "UPLOAD")) }
                        .getOrDefault(TransferDirection.UPLOAD),
                    status = runCatching { UploadStatus.valueOf(obj.getString("status")) }
                        .getOrDefault(UploadStatus.FAILED),
                    bytesSent = obj.optLong("bytesSent", 0L),
                    totalBytes = obj.optLong("totalBytes", 0L),
                    percent = obj.optDouble("percent", 0.0).toFloat(),
                    totalFiles = obj.optInt("totalFiles", 0),
                    fileIndex = obj.optInt("fileIndex", 0),
                    lastMessage = obj.optString("lastMessage", ""),
                    logs = logs,
                    createdAtMillis = obj.optLong("createdAtMillis", System.currentTimeMillis())
                )
            )
        }
        return result.sortedByDescending { it.createdAtMillis }
    }

    fun saveJob(job: UploadJob) {
        val current = loadHistory().filterNot { it.jobId == job.jobId }.toMutableList()
        current.add(0, job)
        persistJobs(current.take(50))
    }

    fun deleteJob(jobId: String) {
        val remaining = loadHistory().filterNot { it.jobId == jobId }
        persistJobs(remaining)
    }

    fun clearHistory() {
        prefs.edit().putString("jobs_json", "[]").apply()
    }

    private fun persistJobs(jobs: List<UploadJob>) {
        val arr = JSONArray()
        jobs.forEach { item ->
            arr.put(JSONObject().apply {
                put("jobId", item.jobId)
                put("identifier", item.identifier)
                put("title", item.title)
                put("direction", item.direction.name)
                put("status", item.status.name)
                put("bytesSent", item.bytesSent)
                put("totalBytes", item.totalBytes)
                put("percent", item.percent.toDouble())
                put("totalFiles", item.totalFiles)
                put("fileIndex", item.fileIndex)
                put("lastMessage", item.lastMessage)
                put("logs", JSONArray(item.logs.takeLast(120)))
                put("createdAtMillis", item.createdAtMillis)
            })
        }
        prefs.edit().putString("jobs_json", arr.toString()).apply()
    }
}
