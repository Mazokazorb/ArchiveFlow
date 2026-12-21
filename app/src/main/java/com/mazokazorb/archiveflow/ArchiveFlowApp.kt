package com.mazokazorb.archiveflow

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.os.Build
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File

class ArchiveFlowApp : Application() {

    companion object {
        const val UPLOAD_CHANNEL_ID = "archiveflow_uploads"
        const val COMPLETION_CHANNEL_ID = "archiveflow_completions"
    }

    override fun onCreate() {
        super.onCreate()
        installCrashRecorder()
        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }
        createNotificationChannel()
    }

    private fun installCrashRecorder() {
        val defaultHandler = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            runCatching {
                val crashFile = File(filesDir, "last_crash.txt")
                crashFile.writeText(
                    "Thread: ${thread.name}\n${throwable.stackTraceToString().take(8000)}"
                )
            }
            defaultHandler?.uncaughtException(thread, throwable)
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                UPLOAD_CHANNEL_ID,
                "Transferências do ArchiveFlow",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Acompanhamento em segundo plano de envios e downloads do Internet Archive"
            }
            val completionChannel = NotificationChannel(
                COMPLETION_CHANNEL_ID,
                "Conclusões de Transferência",
                NotificationManager.IMPORTANCE_DEFAULT
            ).apply {
                description = "Avisos quando um upload ou download for concluído"
            }
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(channel)
            manager.createNotificationChannel(completionChannel)
        }
    }
}
